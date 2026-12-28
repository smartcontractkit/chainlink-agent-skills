# Agent A/B Test Protocol

This runbook compares answers generated **with** a skill against answers from
the same model **without** it, using local subagents instead of API-key-backed
promptfoo runs. It works in Cursor, Codex, Gemini CLI, Claude Code, and similar
hosts that can delegate work to subagents.

Use it to answer: "For these prompts, did the skill make the answers better?"

The judge is **blind**. A script randomly assigns the two answers to Response
A and Response B, removes obvious hints about where each answer came from,
and keeps the A/B key in a sealed file until judging is done. Neither the
judge nor the coordinating agent decides which answer goes in which slot.

## Quick Start

Ask the agent:

```text
Run an agent A/B test for chainlink-vrf-skill
Run an agent A/B test for all skills, both orders
Run an agent A/B test for chainlink-cre-skill using mixed-chainlink
Run an agent A/B test for chainlink-ccip-skill, smoke tier
Run an agent A/B test for chainlink-cre-skill using mixed-chainlink, then propose improvements
```

Requirements: Python 3.10 or later. PyYAML is used if installed, but not required.

## How It Works

| Role | Sees | Does |
|---|---|---|
| Script `evals/shared/agent_ab_test.py` | Everything | Collects prompts, writes generator tasks, assigns A/B, scrubs hints, validates verdicts, unblinds, scores |
| Baseline generator | Its task file only | Answers without reading the skill |
| Skill generator | Its task file and `<skill>/` | Reads `SKILL.md`, follows it, answers |
| Judge | Judge packets only | Picks A, B, or tie; scores both answers; lists strengths and weaknesses |
| Aggregator | Unblinded results and generations | Recommends skill changes and a retest subset |

## Host Adapter

| Host | Generators | Judge |
|---|---|---|
| Claude Code | `Agent` subagents | A separate subagent; use a different model from the generators if available |
| Cursor | General-purpose subagents | A separate subagent, preferably a different model |
| Codex | Spawned worker agents, or parallel local tasks | A separate worker agent or fresh session |
| Gemini CLI | Parallel agent sessions, or sequential fresh sessions | A fresh session with no generation context |
| Other | Any isolated worker that can read a file and write a file | Same |

Keep contexts separate. Generators never see the other condition or the
judge's instructions. Judges never see the generations, the key, or the skill.

## Case Sources

| Source | When | Script flags |
|---|---|---|
| Skillbench prompts (default) | Per-skill comparison on the same prompts Skillbench runs; covers every skill | `--skill <id>` (repeatable) or `--all` |
| Named A/B scenario set | Curated scenarios, such as `mixed-chainlink` | `--skill <id> --scenarios <name>` (reads `evals/<skill>/ab-scenarios/<name>/*.txt`) |
| Promptfoo cases | "smoke tier", "full suite", or a category filter | `--skill <id> --case-file <path>` for each case |

For promptfoo cases, run the preflight first and stop on an empty selection
before any workers start:

```bash
node evals/lib/preflight.cjs --skill <skill> --tier smoke --json
```

Use `--tier full` and any category/workflow/case filters as requested. Then
select cases with the rules in `evals/run-agent-eval.md`, and pass each selected
`vars.case_file` (resolved under `evals/<skill>/`) as `--case-file`. Record
`metadata.category`, `vars.workflow`, and the applicable rubric files for each
case.

Other options:

| Option | Flag | Default |
|---|---|---|
| Case subset | `--cases 1,3,5` or `--limit N` (per skill, in source order) | all |
| Judge each case in both A/B orders | `--both-orders` | off |
| Generators may use web search/fetch | `--allow-web` | off |
| Seed | `--seed N` | random, saved in `run.json` |

Run directory: `evals/runs/<skill>/<run-tag>/` for one skill, or
`evals/runs/all-skills/<run-tag>/` for several. If no tag is given, use
`YYYYMMDD-HHMM-ab`. `evals/runs/` is gitignored; do not commit it unless asked.

Use `--both-orders` for results you plan to share. It doubles the judging cost,
but it cancels the judge's position bias and flags verdicts that change when
the order is swapped.

## Cost

There are two generator subagents per case, plus one judge per batch of four
packets. Each case produces one packet, or two with `--both-orders`. All 63
Skillbench prompts need about 126 generator runs and 16 judge runs, or 32
with `--both-orders`. Start with one skill.

## Steps

Run commands from the repo root. `S=evals/shared/agent_ab_test.py`, `R=<run dir>`.

### 1. Prepare

```bash
python3 $S prepare --run-dir $R --skill chainlink-vrf-skill [--both-orders] [--allow-web]
```

The script writes `cases.json`, `run.json`, and one task file per case and
condition under `$R/tasks/`. `$R/tasks/index.json` lists them by condition.

### 2. Generate

For each task file, start a fresh subagent with only this prompt:

```text
Read <task file path> and follow it exactly. Write your answer to the output file it names. Reply "done" when finished.
```

- Use the same model for both conditions and one subagent per task.
- Run up to 8 in parallel.
- Do not tell a generator about the comparison.
- If the host auto-loads skills from this repo (for example from
  `.claude/skills/` or `.cursor/skills/`), turn that off for baseline runs,
  or the baseline is contaminated.

`python3 $S status --run-dir $R` lists missing generations. Re-run those.

### 3. Run deterministic guards

For promptfoo-derived cases, run `evals/check-response.cjs` on both the
baseline and the skill response, as specified in Step 6 of
`evals/run-agent-eval.md`:

```bash
node evals/check-response.cjs --skill <skill> --tier smoke --case cases/<category>/<name>.txt < response.json
```

Use the same case vars and any trusted harness action evidence. Include
deterministic failures in each arm's result; an LLM grade cannot override them.
Named scenario sets and Skillbench prompts have no configured assertions:
record guards as not run rather than claiming parity for those sets.

### 4. Blind

```bash
python3 $S blind --run-dir $R
```

The script:

- assigns the conditions to Response A and Response B with the run's seed;
- scrubs provenance hints (`SKILL.md`, `references/*.md`, skill ids, phrases
  like "the skill") and counts how many it replaced;
- appends `evals/<skill>/rubrics/ab-judge-notes.md` to each packet when that
  file exists;
- writes packets under `$R/judge/` and groups them into `$R/judge/batches.json`,
  never putting both orders of one case in the same batch;
- seals the key in `$R/sealed/assignments.json`.

Re-running `blind` on an already-blinded run needs `--force`. That draws a new
seed, rewrites `run.json`, and deletes `$R/verdicts/`, because verdicts written
against the old key would be scored against the new one.

From here until unblinding, do not open `$R/sealed/` and do not read the
generations.

### 5. Judge

For each batch in `$R/judge/batches.json`, start a fresh subagent:

```text
You are judging anonymous responses. For each packet file below, read it, follow its instructions, and write the JSON verdict to the path it names. Read only these packet files. Do not open any other file in the run directory. Reply "done" when finished.

<packet paths from one batch>
```

Run up to 4 judges in parallel.

### 6. Unblind

```bash
python3 $S unblind --run-dir $R
```

The script validates every verdict. If any are missing or malformed, it lists
them and exits. Re-judge just those packets, or pass `--allow-partial`. It then
writes:

- `summary.md`: per-skill results, score change by criterion, bias checks, a
  per-case table, and "where the skill helped / hurt" lists. Labels in the
  judge's text are rewritten to `[with-skill]` and `[baseline]`.
- `summary.tsv`: columns `case, winner, confidence, baseline_total, with_skill_total, delta, order_consistent, reason`.
- `summary.json`: everything above, machine-readable.

Winner values are `skill`, `baseline`, and `tie`. With both orders, a case
counts as a win only when both verdicts agree; if they disagree, it is a tie.

### 7. Aggregate

Start an aggregator subagent, or do this step yourself. Have it read
`summary.json` and, where a finding needs context, the generations. It fills
in the `## Recommended skill changes` section of `summary.md`:

- the patterns where the skill helped, and where it hurt or pushed itself onto
  prompts it didn't fit;
- concrete edits to `SKILL.md` or a reference file, grouped by expected
  impact;
- a suggested retest subset of case ids.

Labels are no longer hidden at this step, so it doesn't need to be blind.

## Reading the Results

- **Score** = skill wins / cases. This is the A/B metric `evals/improve-skill.md` records.
- **Win rate** counts a tie as half a win. 50% means no measurable effect.
- **Sign test p** is a two-sided exact binomial test on wins vs. losses, with
  ties excluded. Eight cases can only detect large effects, so read p above
  about 0.1 as "not established", not as "no effect".
- **Criterion deltas** show where the skill helps (usually correctness and
  `chainlink_specificity`) or hurts (often `proportionality`).
- **Bias checks**:
  - A first-position win share far from 50%, or low order consistency, means
    the judge is favouring a slot.
  - A large gap in mean word count means the verdict may be rewarding length.
  - Lopsided redaction counts mean the with-skill answers carried provenance
    hints. The scrub removes the obvious ones, but writing style can still
    give a condition away.

## Improvement Mode

If the user asks the agent to propose or implement improvements:

1. Start from `summary.md` (including the aggregator's recommendations) and `summary.json`.
2. Pick one focused skill change at a time.
3. Modify only files under `<skill>/`.
4. Re-run the smallest relevant A/B subset first (`--cases`), with a new seed.
5. Keep the change only if:
   - skill wins increase, or
   - score deltas improve without introducing new baseline wins, or
   - equal scores are achieved with simpler instructions.
6. Then run the broader case set.

Do not modify prompts, rubrics, or judge notes to make the score better. They
are the measuring stick.

## Reporting Back

End with a concise report:

```text
A/B run complete for chainlink-vrf-skill (Skillbench prompts, 8 cases, both orders).

Skill wins: 5
Baseline wins: 1
Ties: 2
Score: 0.625  Win rate: 75%  Mean delta: +2.4
Bias checks: OK
Most important pattern: the skill fixes coordinator and key-hash values the baseline gets wrong.
Artifacts: evals/runs/chainlink-vrf-skill/<run-tag>/summary.md
Recommended next change: tighten callbackGasLimit sizing guidance.
```

For several skills, give one line per skill with its score, record, and delta.
Do not paste generated responses unless the user asks for them.

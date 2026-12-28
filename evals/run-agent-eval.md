# Agent-Powered Eval Protocol

This runbook lets you run skill evals entirely through agent subagents, with no external API keys required. It works best in hosts such as Cursor, Codex, Gemini CLI, or any agent shell that can delegate isolated generation and grading work.

## Quick Start

Ask the agent:

```
Run agent evals for chainlink-ccip-skill
```

This runs the **smoke** tier by default. For the full suite:

```
Run agent evals for chainlink-ccip-skill, full suite
```

Other filters still work:

```
Run agent evals for chainlink-data-feeds-skill, functional cases only
Run agent evals for chainlink-ccip-skill, workflow cct only
```

## Eval Tiers

| Tier | Cases | When to use |
|------|-------|-------------|
| smoke (default) | ~20 | Local dev iteration, quick sanity check after skill changes |
| full | all 95 | Before releases, after major refactors, or when smoke passes but you want full confidence |

The smoke tier includes 1 representative case per workflow per category, plus a messy-prompt case and a near-miss trigger-negative case. Cases are tagged with `smoke: true` in their `metadata` block in the promptfoo configs.

## How It Works

The agent reads this protocol and executes it. The flow uses isolated grading to reduce self-evaluation bias:

1. **Generate** (default/parent model): A subagent reads the skill's `SKILL.md` as system context + an eval case as the user prompt, then produces a response.
2. **Grade** (fast model when available): A separate subagent grades a **batch** of responses against applicable rubrics. Using a different model for grading is helpful, but isolation from the generator is the important part.
3. **Report**: Results are collected into a summary table.

## Protocol (for the agent)

When asked to run agent evals, follow these steps exactly.

### Step 1: Resolve inputs

- **skill**: The skill directory name (e.g., `chainlink-ccip-skill`).
- **tier** (optional): `smoke` (default) or `full`. Smoke runs only cases tagged with `smoke: true` in their promptfoo config metadata. Full runs all cases.
- **category filter** (optional): One of `functional`, `trigger-positive`, `trigger-negative`. If omitted, run all categories.
- **workflow filter** (optional): A specific workflow name (e.g., `cct`, `discovery`). If omitted, run all workflows in the category.
- **case filter** (optional): A specific case file name. If provided, run only that case.

### Step 2: Determine rubric sets

Each category uses a different set of rubrics:

| Category | Rubrics |
|---|---|
| functional | must-pass, correctness, completeness, safety, freshness, clarification |
| trigger-positive | must-pass, triggering-positive |
| trigger-negative | must-pass, triggering-negative |

Read all applicable rubric files from `evals/<skill>/rubrics/`.

### Step 3: Collect case files

Run the shared preflight from the repository root before launching any generation or grading workers:

```sh
node evals/lib/preflight.cjs --skill <skill> --tier smoke --json
```

Use `--tier full` for full runs. Add `--category`, `--workflow`, or `--case cases/<category>/<name>.txt` for any requested filters. Use exactly the returned tests. The command prints selected, smoke, and total counts before model calls. Any missing configuration, empty smoke set, or empty filtered selection is a failed run. Stop before generation. Do not report zero cases as a pass.

The preflight reads `evals/<skill>/promptfooconfig.yaml` and checks case files, reference paths, and shared deterministic assertion exports.

- If tier is `smoke`, select only tests whose metadata contains `smoke: true`.
- If tier is `full`, select all tests.
- Apply any category, workflow, or case filter on top.

The case file path is in `vars.case_file` relative to the `evals/<skill>/` directory. The workflow is in `vars.workflow`. For every non-confidential test, `vars.reference_files` is an array of paths relative to the matching skill directory; it is the exact activated-skill reference context for that case.

### Step 4: Generate responses (default model)

For each case file, launch a subagent that:

1. Reads `<skill>/SKILL.md` in full (this is the system prompt).
2. Reads only the files listed in that test's `vars.reference_files`, resolving each path inside `<skill>/`, and appends their contents to the system prompt with a `# Reference: <path>` header.
3. Reads the case file content (this is the user prompt).
4. Generates a response as if it were an agent with that skill activated.
5. Returns the full response text.

Fail the run before generation if `reference_files` is absent, is not an array, contains a path outside `<skill>/`, or names a missing file. Do not load references speculatively.

Use the host's default general-purpose subagent with no explicit model override for generation when possible. This evaluates the skill instructions against the user's primary selected model, reflecting real-world performance.

### Step 5: Grade responses in batches (fast model)

Group completed responses by category (since cases in the same category share rubrics). For each batch of up to 5 responses, launch a **single** grading subagent that:

1. Receives all applicable rubric texts once.
2. For each case in the batch, receives the original case prompt and the generated response.
3. For each case and each rubric, produces:
   - **score**: The numeric score (using only the values defined in the rubric).
   - **pass**: Whether the score meets the rubric's pass threshold.
   - **reason**: A one-sentence explanation.
4. Returns structured results as a JSON array, one entry per case, each containing per-rubric results.

Use a fast grader model when the host exposes one; otherwise use a fresh isolated grading subagent. This keeps the evaluation quick when possible and avoids grading in the same context that generated the answer.

### Step 6: Run shared deterministic guards

For every generated response, run the executable checker from the repository root:

```sh
node evals/check-response.cjs --skill <skill> --tier smoke --case cases/<category>/<name>.txt < response.json
```

`response.json` is a harness-written object with `output` (the response string) and optional `actionEvidence`. Pass the same tier used for selection. The checker loads the exact JavaScript assertion exports configured for Promptfoo. Never reimplement these guards in prose or grade them by eye. A failed guard fails that case regardless of LLM rubric scores. Skills with no deterministic assertions return an empty checks list; keep all rubric grading.

For hosts that capture tool actions, supply `actionEvidence` from that trusted trace, never from model-authored text. See `evals/README.md` for the schema and limits. Missing or incomplete traces leave execution behavior unknown. A text-only pass does not prove that the agent made no writes. Retain the guard JSON with the case result.

### Step 7: Summarize results

Present a markdown table:

```
| Case | must-pass | correctness | completeness | safety | freshness | clarification | guards |
|------|-----------|-------------|--------------|--------|-----------|---------------|--------|
| cct-01 | PASS | PASS | PASS | PASS | PASS | PASS | PASS |
| cct-02 | PASS | FAIL (0.5) | PASS | PASS | PASS | PASS | PASS |
```

Then provide:
- Total pass rate: X/Y cases fully passing
- Per-rubric pass rates
- List of failures with the grader's reason

## Parallelism

To keep runtime reasonable:
- Run up to 5 generation subagents in parallel.
- Run up to 5 grading subagents in parallel (each grading a batch of up to 5 cases).
- For a quick smoke test on a single workflow, use a workflow filter.

## Cross-Model Grading

This protocol deliberately uses different models for generation and grading:

| Role | Model setting | Why |
|------|--------------|-----|
| Generator | No `model` param (inherits parent) | Evaluates the skill instructions against the user's primary selected model |
| Grader | `model="composer-2-fast"` | Cheaper, faster grading since rubrics are often simple to evaluate |

This mirrors the promptfoo setup where Anthropic generates and OpenAI grades. The grader never sees its own prior reasoning about the case, only the raw generated response and the rubric criteria.

## Differences from Promptfoo

- **Models**: Generation uses the parent conversation's model; grading uses a fast model. Promptfoo uses specific model versions (Claude Sonnet 5.5, effort medium + GPT 6.1 Sol, reasoning effort medium; see `evals/README.md`).
- **No baseline comparison**: Promptfoo runs both a baseline (no skill) and with-skill provider. This runbook only runs the with-skill path. Use `evals/run-agent-ab-test.md` for no-API baseline-vs-skill comparisons.
- **No persistent storage**: Results are displayed in chat, not stored in a database. Copy the summary table to a file manually if you want to track over time.
- **Rubric variable interpolation**: Some rubrics use `{{workflow}}` placeholders. The grading subagent should substitute the workflow value from the case metadata.

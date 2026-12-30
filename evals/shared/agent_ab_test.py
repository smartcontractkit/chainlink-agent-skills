#!/usr/bin/env python3
"""Blind agent A/B test: compare answers generated with and without a skill.

This script does the deterministic parts of evals/run-agent-ab-test.md;
subagents do generation and judging.

  prepare  Collect prompts (skillbench.yaml test cases, a named A/B scenario
           set, or explicit case files) and write generator task files.
  status   Show which generations and verdicts are still missing.
  blind    Randomly assign baseline/with-skill to Response A/B, scrub source
           leaks, write judge packets and judge batches. The key is sealed
           in sealed/ and must not be shown to judges.
  unblind  Validate verdicts, map A/B back to conditions, write per-skill
           summary.md, summary.tsv, and summary.json.

Standard library only. Uses PyYAML when installed, else a small parser for the
YAML subset skillbench.yaml uses.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUBRIC_PATH = Path(__file__).resolve().parent / "ab-judge-rubric.md"
CONDITIONS = ("baseline", "with-skill")
CRITERIA = (
    "task_satisfaction",
    "correctness",
    "chainlink_specificity",
    "deliverable_completeness",
    "safety",
    "proportionality",
)
JUDGE_BATCH_SIZE = 4
WINNER_LABEL = {"with-skill": "skill", "baseline": "baseline", "tie": "tie"}
# Optional per-skill judging guidance. It must not mention a skill, baseline, or
# which response is which: it is shown to blind judges.
JUDGE_NOTES = "rubrics/ab-judge-notes.md"


# --------------------------------------------------------------------------- YAML


def load_yaml(path: Path):
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore

        return yaml.safe_load(text)
    except ImportError:
        return _MiniYaml(text).parse()


class _MiniYaml:
    """Block mappings, block sequences, scalars, flow [] / {}, and | / > block scalars."""

    def __init__(self, text: str):
        self.raw = text.splitlines()
        self.lines = []  # (indent, content, raw_index)
        for idx, line in enumerate(self.raw):
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or stripped == "---":
                continue
            if "\t" in line[: len(line) - len(line.lstrip())]:
                raise ValueError(f"tabs in indentation at line {idx + 1}")
            self.lines.append([len(line) - len(line.lstrip(" ")), line.strip(), idx])
        self.i = 0

    def parse(self):
        return self._block(self.lines[0][0]) if self.lines else None

    def _block(self, indent):
        if self.lines[self.i][1].startswith("- ") or self.lines[self.i][1] == "-":
            return self._seq(indent)
        return self._map(indent)

    def _seq(self, indent):
        out = []
        while self.i < len(self.lines):
            ind, content, _ = self.lines[self.i]
            if ind < indent or not (content.startswith("- ") or content == "-"):
                break
            if ind > indent:
                raise ValueError(f"bad indentation near line {self.lines[self.i][2] + 1}")
            rest = content[1:].lstrip()
            if not rest:
                self.i += 1
                out.append(self._block(self.lines[self.i][0]) if self._deeper(indent) else None)
            elif rest.startswith("- ") or rest == "-" or _split_key(rest) is not None:
                # "- key: value" or "- - item" starts a block indented to the item content.
                self.lines[self.i][0] = ind + (len(content) - len(rest))
                self.lines[self.i][1] = rest
                out.append(self._block(self.lines[self.i][0]))
            else:
                self.i += 1
                out.append(_scalar(rest))
        return out

    def _map(self, indent):
        out = {}
        while self.i < len(self.lines):
            ind, content, raw_idx = self.lines[self.i]
            if ind < indent:
                break
            if ind > indent:
                raise ValueError(f"bad indentation near line {raw_idx + 1}")
            kv = _split_key(content)
            if kv is None:
                raise ValueError(f"expected 'key: value' at line {raw_idx + 1}")
            key, value = kv
            self.i += 1
            if value in ("|", "|-", ">", ">-"):
                out[key] = self._block_scalar(indent, raw_idx, value)
            elif value == "":
                if self._deeper(indent):
                    out[key] = self._block(self.lines[self.i][0])
                elif self.i < len(self.lines) and self.lines[self.i][0] == indent and self.lines[self.i][1].startswith("-"):
                    out[key] = self._seq(indent)
                else:
                    out[key] = None
            else:
                out[key] = _scalar(value)
        return out

    def _deeper(self, indent):
        return self.i < len(self.lines) and self.lines[self.i][0] > indent

    def _block_scalar(self, indent, raw_idx, style):
        body, j = [], raw_idx + 1
        while j < len(self.raw):
            line = self.raw[j]
            if line.strip() and len(line) - len(line.lstrip(" ")) <= indent:
                break
            body.append(line)
            j += 1
        while self.i < len(self.lines) and self.lines[self.i][2] < j:
            self.i += 1
        pad = min((len(l) - len(l.lstrip(" ")) for l in body if l.strip()), default=0)
        body = [l[pad:] for l in body]
        while body and not body[-1].strip():
            body.pop()
        text = "\n".join(body) if style.startswith("|") else " ".join(l.strip() for l in body)
        return text if style.endswith("-") else text + "\n"


def _split_key(content: str):
    if content[0] in "\"'":
        end = _quoted_end(content)
        if end is None or not content[end:].startswith(":"):
            return None
        key, rest = _scalar(content[:end]), content[end + 1 :]
    else:
        m = re.match(r"([^:#\[\]{}]+?):(\s|$)", content)
        if not m:
            return None
        key, rest = m.group(1).strip(), content[m.end(1) + 1 :]
    if rest and not rest[0].isspace():
        return None
    return key, _strip_comment(rest.strip())


def _quoted_end(s: str):
    q, i = s[0], 1
    while i < len(s):
        if q == '"' and s[i] == "\\":
            i += 2
            continue
        if s[i] == q:
            if q == "'" and i + 1 < len(s) and s[i + 1] == "'":
                i += 2
                continue
            return i + 1
        i += 1
    return None


def _strip_comment(s: str) -> str:
    if s[:1] in ("\"", "'"):
        end = _quoted_end(s)
        return s if end is None else s[:end]
    m = re.search(r"\s#", s)
    return s[: m.start()].rstrip() if m else s


def _scalar(s: str):
    s = _strip_comment(s.strip())
    if s == "" or s in ("~", "null", "Null", "NULL"):
        return None
    if s[0] == '"':
        if _quoted_end(s) != len(s):
            raise ValueError(f"unsupported multi-line or malformed double-quoted string: {s[:60]}")
        return json.loads(s)
    if s[0] == "'":
        return s[1:-1].replace("''", "'")
    if s[0] in "[{":
        inner = s[1:-1].strip()
        if s[0] == "[":
            return [_scalar(p) for p in inner.split(",")] if inner else []
        if inner:
            raise ValueError("non-empty flow mappings are not supported")
        return {}
    if s in ("true", "True", "TRUE"):
        return True
    if s in ("false", "False", "FALSE"):
        return False
    for cast in (int, float):
        try:
            return cast(s)
        except ValueError:
            pass
    return s


# --------------------------------------------------------------------------- helpers


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def rel(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def gen_path(run: Path, case: dict, condition: str) -> Path:
    return run / "generations" / case["skill"] / f"{case['key']}.{condition}.md"


def render_turns(turns: list[str]) -> str:
    if len(turns) == 1:
        return turns[0]
    parts = [f"[User message {i}]\n{t}" for i, t in enumerate(turns, 1)]
    return "\n\n".join(parts)


def load_run(run: Path):
    if not (run / "run.json").exists():
        sys.exit(f"error: {rel(run)} is not a prepared run (missing run.json)")
    return read_json(run / "run.json"), read_json(run / "cases.json")


# --------------------------------------------------------------------------- prepare

GENERATOR_COMMON = """\
## Rules

- Answer in text only. Do not run shell commands, write files other than the
  output file below, deploy anything, or contact any node or service.
- {web_rule}
- Do not mention which files, skills, instructions, or tools you consulted.
  Write the answer as if replying directly to the user.
- Do not ask clarifying questions. State any assumptions in the answer.
- Write only the final answer (Markdown) to the output file, nothing else.

## User prompt

{prompt}

## Output file

`{output}`
"""

BASELINE_TASK = """\
# Generation task: {case_id} (condition: no skill)

You are a general-purpose coding assistant answering the user prompt below
with no Chainlink skill installed.

- Do not read any file in this repository except this task file. In
  particular, never open `*/SKILL.md`, any `references/` directory, `evals/`,
  or `skillbench.yaml`.
- Rely on your own knowledge.

""" + GENERATOR_COMMON

WITH_SKILL_TASK = """\
# Generation task: {case_id} (condition: skill active)

You are a general-purpose coding assistant answering the user prompt below
with the `{skill}` skill activated.

- Read `{skill_path}/SKILL.md` in full and follow its instructions.
- Read files under `{skill_path}/` only as the skill directs. Do not read
  any other file in this repository (in particular nothing under `evals/`).

""" + GENERATOR_COMMON


def _select(items: list, args) -> list[tuple[int, object]]:
    numbered = list(enumerate(items, 1))
    if args.cases:
        return [(i, x) for i, x in numbered if i in args.cases]
    return numbered[: args.limit] if args.limit else numbered


def _skillbench_cases(args) -> tuple[list[str], list[dict], str]:
    config_path = Path(args.config).resolve()
    config = load_yaml(config_path)
    by_id = {s["id"]: s for s in config.get("skills") or []}
    selected = list(by_id) if args.all else args.skill
    if not selected:
        sys.exit("error: pass --skill <id> (repeatable) or --all")
    unknown = [s for s in selected if s not in by_id]
    if unknown:
        sys.exit(f"error: unknown skill id(s) {unknown}; known: {sorted(by_id)}")
    workspace = (config_path.parent / (config.get("workspace") or ".")).resolve()
    cases = []
    for skill_id in selected:
        skill_path = (workspace / (by_id[skill_id].get("path") or skill_id)).resolve()
        for i, tc in _select(by_id[skill_id].get("test_cases") or [], args):
            prompt = tc["prompt"]
            turns = [prompt] if isinstance(prompt, str) else list(prompt)
            cases.append({"skill": skill_id, "skill_path": skill_path, "key": f"{i:02d}", "turns": turns})
    return selected, cases, rel(config_path)


def _file_cases(args) -> tuple[list[str], list[dict], str]:
    if args.all or len(args.skill) != 1:
        sys.exit("error: --scenarios and --case-file need exactly one --skill")
    skill_id = args.skill[0]
    if args.scenarios:
        folder = REPO_ROOT / "evals" / skill_id / "ab-scenarios" / args.scenarios
        files = sorted(folder.glob("*.txt"))
        if not files:
            sys.exit(f"error: no *.txt scenarios in {rel(folder)}")
        source = rel(folder)
    else:
        files = [Path(f).resolve() for f in args.case_file]
        for f in files:
            if not f.is_file():
                sys.exit(f"error: case file not found: {f}")
        source = "case files"
    stems = [f.stem for f in files]
    cases = []
    for _, f in _select(files, args):
        key = f.stem if stems.count(f.stem) == 1 else f"{f.parent.name}-{f.stem}"
        cases.append(
            {
                "skill": skill_id,
                "skill_path": REPO_ROOT / skill_id,
                "key": re.sub(r"[^\w.-]", "-", key),
                "turns": [f.read_text(encoding="utf-8").strip()],
                "source_file": rel(f),
            }
        )
    return [skill_id], cases, source


def cmd_prepare(args) -> None:
    if args.scenarios and args.case_file:
        sys.exit("error: use either --scenarios or --case-file, not both")
    selected, cases, source = (_file_cases if args.scenarios or args.case_file else _skillbench_cases)(args)
    for case in cases:
        if not (case["skill_path"] / "SKILL.md").exists():
            sys.exit(f"error: {case['skill']}: no SKILL.md at {rel(case['skill_path'])}")
        case["skill_path"] = rel(case["skill_path"])
        case["id"] = f"{case['skill']}/{case['key']}"
    if not cases:
        sys.exit("error: no cases selected")

    run = Path(args.run_dir).resolve()
    if (run / "run.json").exists() and not args.force:
        sys.exit(f"error: {rel(run)} already prepared; pass --force to overwrite")

    seed = args.seed if args.seed is not None else random.SystemRandom().randrange(2**31)
    web_rule = (
        "You may use web search and web fetch if they help."
        if args.allow_web
        else "Do not use web search, web fetch, or any network access."
    )

    tasks = {"baseline": [], "with-skill": []}
    for case in cases:
        prompt = render_turns(case["turns"])
        for condition, template in (("baseline", BASELINE_TASK), ("with-skill", WITH_SKILL_TASK)):
            output = gen_path(run, case, condition)
            task = run / "tasks" / case["skill"] / f"{case['key']}.{condition}.md"
            task.parent.mkdir(parents=True, exist_ok=True)
            task.write_text(
                template.format(
                    case_id=case["id"],
                    skill=case["skill"],
                    skill_path=case["skill_path"],
                    web_rule=web_rule,
                    prompt=prompt,
                    output=rel(output),
                ),
                encoding="utf-8",
            )
            tasks[condition].append(rel(task))

    write_json(
        run / "run.json",
        {
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": source,
            "skills": selected,
            "seed": seed,
            "both_orders": args.both_orders,
            "allow_web": args.allow_web,
            "case_count": len(cases),
        },
    )
    write_json(run / "cases.json", cases)
    write_json(run / "tasks" / "index.json", tasks)
    print(f"Prepared {len(cases)} cases across {len(selected)} skill(s) in {rel(run)}")
    print(f"Generator tasks: {len(cases) * 2} (listed in {rel(run / 'tasks' / 'index.json')})")


# --------------------------------------------------------------------------- blind

# Provenance hints that would tell a judge which response had the skill. Each is
# replaced with a neutral phrase; an optional leading article is absorbed so the
# result reads naturally ("the SKILL.md" -> "the docs", not "the the docs").
_ART = r"(?:\b(?:the|this|that|your|my)\s+)?"
LEAK_PATTERNS = [
    (re.compile(_ART + r"`?[\w./-]*references/[\w./-]+\.md`?"), "the docs"),
    (re.compile(_ART + r"`?\bSKILL\.md\b`?"), "the docs"),
    (re.compile(_ART + r"`?/?\bchainlink-[a-z0-9-]+-skill\b`?(?:\s+skill\b)?"), "the Chainlink docs"),
    (re.compile(_ART + r"\bskill(?:'s)?\s+(?:instructions|references?|guidance|docs)\b", re.IGNORECASE), "the docs"),
    (re.compile(r"\b(?:the|this|that|your|my) skill\b", re.IGNORECASE), "the docs"),
]

# "the skill" is singular and "the docs" is plural, so a following verb has to
# agree: "The skill says so" -> "The docs say so", not "The docs says so".
_PLURAL_VERBS = {
    "says": "say", "states": "state", "specifies": "specify", "recommends": "recommend",
    "requires": "require", "instructs": "instruct", "tells": "tell", "provides": "provide",
    "gives": "give", "is": "are", "was": "were", "has": "have", "does": "do",
}
_VERB_RE = re.compile(
    r"\b(the (?:Chainlink )?docs)\s+(" + "|".join(_PLURAL_VERBS) + r")\b", re.IGNORECASE
)


def scrub(text: str) -> tuple[str, int]:
    total = 0
    for pattern, replacement in LEAK_PATTERNS:
        text, n = pattern.subn(lambda m: _match_case(m.group(0), replacement), text)
        total += n
    text = _VERB_RE.sub(lambda m: f"{m.group(1)} {_PLURAL_VERBS[m.group(2).lower()]}", text)
    # Collapse repeats the replacements can create, e.g. "the docs and the docs".
    text = re.sub(r"\b(the (?:Chainlink )?docs)( and \1)+\b", r"\1", text)
    # "the docs the docs" and "the Chainlink docs the docs" read as a stutter.
    text = re.sub(r"\b(the (?:Chainlink )?docs)\s+(?:the\s+)?docs\b", r"\1", text)
    return text, total


def _match_case(original: str, replacement: str) -> str:
    capitalized = re.match(r"(?:The|This|That|Your|My)\b", original)
    return replacement[0].upper() + replacement[1:] if capitalized else replacement


PACKET = """\
# Blind judging packet: {packet_id}

You are an impartial judge. Two anonymous assistants answered the same user
prompt. Compare Response A and Response B using the rubric below.

- Judge only what is written in this packet. Do not open other files in the
  run directory, and do not try to work out how either response was produced.
- Do not reward length, confidence, or formatting for its own sake.
- Refer to the responses only as "Response A" and "Response B".

{rubric}
{notes}
## User prompt

{prompt}

## Response A

<response_a>
{a}
</response_a>

## Response B

<response_b>
{b}
</response_b>

## Output

Write strict JSON (no Markdown fence) to `{verdict}`:

{{
  "packet": "{packet_id}",
  "winner": "A" | "B" | "tie",
  "confidence": 0.0-1.0,
  "scores": {{
    "A": {{{criteria}}},
    "B": {{{criteria}}}
  }},
  "strengths": {{"A": ["..."], "B": ["..."]}},
  "weaknesses": {{"A": ["..."], "B": ["..."]}},
  "reason": "one or two sentences"
}}

Each score is an integer from 1 to 5. Strengths and weaknesses are short,
concrete observations about one response compared with the other, such as
"gives the correct Sepolia coordinator" or "callback can revert". Use [] when
there are none.
"""


def cmd_blind(args) -> None:
    run = Path(args.run_dir).resolve()
    meta, cases = load_run(run)
    missing = [rel(gen_path(run, c, cond)) for c in cases for cond in CONDITIONS if not gen_path(run, c, cond).exists()]
    if missing:
        sys.exit("error: missing generations:\n  " + "\n  ".join(missing))
    if (run / "sealed" / "assignments.json").exists() and not args.force:
        sys.exit("error: already blinded; pass --force to re-randomize (discards existing verdicts' meaning)")
    if args.force:
        # A new seed is what makes the assignment actually change; stale verdicts
        # would otherwise be scored against the new key.
        meta["seed"] = random.SystemRandom().randrange(2**31)
        write_json(run / "run.json", meta)
        shutil.rmtree(run / "verdicts", ignore_errors=True)
        print(f"Re-randomizing with seed {meta['seed']}; discarded existing verdicts")

    rubric = RUBRIC_PATH.read_text(encoding="utf-8").strip()
    notes_by_skill = {}
    for skill_id in meta["skills"]:
        notes_path = REPO_ROOT / "evals" / skill_id / JUDGE_NOTES
        notes_by_skill[skill_id] = (
            "\n## Notes for this topic\n\n" + notes_path.read_text(encoding="utf-8").strip() + "\n"
            if notes_path.exists()
            else ""
        )
    criteria_json = ", ".join(f'"{c}": 1' for c in CRITERIA)
    rng = random.Random(meta["seed"])
    assignments, packets = {}, []
    for case in cases:
        texts, stats = {}, {}
        for cond in CONDITIONS:
            raw = gen_path(run, case, cond).read_text(encoding="utf-8").strip()
            texts[cond], redactions = scrub(raw)
            stats[cond] = {"words": len(raw.split()), "redactions": redactions}
        first = rng.choice(CONDITIONS)
        orders = [first] + ([CONDITIONS[1] if first == CONDITIONS[0] else CONDITIONS[0]] if meta["both_orders"] else [])
        for o, a_cond in enumerate(orders, 1):
            b_cond = CONDITIONS[1] if a_cond == CONDITIONS[0] else CONDITIONS[0]
            packet_id = f"{case['id']}-{o}"
            packet = run / "judge" / case["skill"] / f"{case['key']}-{o}.md"
            verdict = run / "verdicts" / case["skill"] / f"{case['key']}-{o}.json"
            packet.parent.mkdir(parents=True, exist_ok=True)
            packet.write_text(
                PACKET.format(
                    packet_id=packet_id,
                    rubric=rubric,
                    notes=notes_by_skill[case["skill"]],
                    prompt=render_turns(case["turns"]),
                    a=texts[a_cond],
                    b=texts[b_cond],
                    verdict=rel(verdict),
                    criteria=criteria_json,
                ),
                encoding="utf-8",
            )
            assignments[packet_id] = {"case": case["id"], "order": o, "A": a_cond, "B": b_cond, "verdict": rel(verdict)}
            packets.append({"id": packet_id, "case": case["id"], "order": o, "path": rel(packet)})
        assignments.setdefault("_stats", {})[case["id"]] = stats

    # Shuffle packets into judge batches; never put two orders of one case in a batch.
    rng.shuffle(packets)
    batches: list[list[dict]] = []
    for p in packets:
        for b in batches:
            if len(b) < JUDGE_BATCH_SIZE and all(x["case"] != p["case"] for x in b):
                b.append(p)
                break
        else:
            batches.append([p])
    write_json(run / "sealed" / "assignments.json", assignments)
    write_json(run / "judge" / "batches.json", [[p["path"] for p in b] for b in batches])
    print(f"Wrote {len(packets)} judge packets in {len(batches)} batch(es): {rel(run / 'judge' / 'batches.json')}")
    print("Do not read or pass anything under sealed/ to judges.")


# --------------------------------------------------------------------------- status


def cmd_status(args) -> None:
    run = Path(args.run_dir).resolve()
    _, cases = load_run(run)
    gens = [rel(gen_path(run, c, cond)) for c in cases for cond in CONDITIONS if not gen_path(run, c, cond).exists()]
    print(f"Generations missing: {len(gens)} / {len(cases) * 2}")
    for g in gens:
        print(f"  {g}")
    key = run / "sealed" / "assignments.json"
    if not key.exists():
        print("Blinding: not done")
        return
    verdicts = [v["verdict"] for k, v in read_json(key).items() if k != "_stats"]
    missing = [v for v in verdicts if not (REPO_ROOT / v).exists()]
    print(f"Verdicts missing: {len(missing)} / {len(verdicts)}")
    for v in missing:
        print(f"  {v}")


# --------------------------------------------------------------------------- unblind


def validate_verdict(data, packet_id: str) -> list[str]:
    errors = []
    if data.get("winner") not in ("A", "B", "tie"):
        errors.append("winner must be A, B, or tie")
    conf = data.get("confidence")
    if not isinstance(conf, (int, float)) or not 0 <= conf <= 1:
        errors.append("confidence must be a number in [0, 1]")
    for side in ("A", "B"):
        scores = (data.get("scores") or {}).get(side) or {}
        extra = sorted(set(scores) - set(CRITERIA))
        if extra:
            errors.append(f"scores.{side} has unknown criteria: {', '.join(extra)}")
        for c in CRITERIA:
            v = scores.get(c)
            if not isinstance(v, int) or not 1 <= v <= 5:
                errors.append(f"scores.{side}.{c} must be an integer 1-5")
    for field in ("strengths", "weaknesses"):
        value = data.get(field) or {}
        for side in ("A", "B"):
            items = value.get(side)
            if not isinstance(items, list) or not all(isinstance(x, str) for x in items):
                errors.append(f"{field}.{side} must be a list of strings")
    if data.get("packet") not in (None, packet_id):
        errors.append(f"packet id {data.get('packet')!r} does not match {packet_id!r}")
    return errors


def sign_test(wins: int, losses: int) -> float | None:
    n = wins + losses
    if n == 0:
        return None
    k = min(wins, losses)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2**n
    return min(1.0, 2 * tail)


def unmask(reason: str, a_cond: str, b_cond: str) -> str:
    """Relabel slots in a judge's reason. Judges are asked to write "Response A",
    but often write a bare "A"/"B"; a capital "A" opening a sentence is left alone
    because it is usually the article."""
    labels = {"A": f"[{a_cond}]", "B": f"[{b_cond}]"}
    reason = re.sub(r"\b[Rr]esponse ([AB])\b", lambda m: labels[m.group(1)], reason)
    reason = re.sub(r"\bB\b", labels["B"], reason)
    reason = re.sub(r"(?<![.!?]\s)(?<!^)\bA\b", labels["A"], reason)
    # Sentence-initial "A" is a label when a possessive or a verb follows it.
    verbs = (
        r"is|was|has|had|does|did|gives|adds|uses|wins|lacks|misses|omits|hedges|labels|offers|"
        r"shows|returns|explains|handles|covers|fails|answers|provides|includes|also|correctly|"
        r"better|clearly|instead|only|stays|keeps|avoids|gets"
    )
    return re.sub(rf"(?:^|(?<=[.!?]\s))A(?='s\b|\s+(?:{verbs})\b)", labels["A"], reason)


def cmd_unblind(args) -> None:
    run = Path(args.run_dir).resolve()
    meta, cases = load_run(run)
    key_path = run / "sealed" / "assignments.json"
    if not key_path.exists():
        sys.exit("error: run `blind` first")
    key = read_json(key_path)
    stats = key.pop("_stats")

    per_case: dict[str, list[dict]] = {}
    problems = []
    for packet_id, a in key.items():
        vpath = REPO_ROOT / a["verdict"]
        if not vpath.exists():
            problems.append(f"{a['verdict']}: missing")
            continue
        try:
            raw = vpath.read_text(encoding="utf-8").strip()
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            problems.append(f"{a['verdict']}: invalid JSON ({e})")
            continue
        errors = validate_verdict(data, packet_id)
        if errors:
            problems.append(f"{a['verdict']}: " + "; ".join(errors))
            continue
        winner = {"A": a["A"], "B": a["B"], "tie": "tie"}[data["winner"]]
        per_case.setdefault(a["case"], []).append(
            {
                "order": a["order"],
                "winner": winner,
                "first_position_won": data["winner"] == "A",
                "confidence": float(data["confidence"]),
                "scores": {a["A"]: data["scores"]["A"], a["B"]: data["scores"]["B"]},
                "reason": unmask(str(data.get("reason", "")), a["A"], a["B"]),
                "strengths": {a[side]: [unmask(x, a["A"], a["B"]) for x in data["strengths"][side]] for side in "AB"},
                "weaknesses": {a[side]: [unmask(x, a["A"], a["B"]) for x in data["weaknesses"][side]] for side in "AB"},
            }
        )
    if problems and not args.allow_partial:
        sys.exit("error: fix or re-judge these verdicts (or pass --allow-partial):\n  " + "\n  ".join(problems))

    results = []
    for case in cases:
        vs = sorted(per_case.get(case["id"], []), key=lambda v: v["order"])
        if not vs:
            continue
        winners = {v["winner"] for v in vs}
        consistent = len(winners) == 1
        winner = WINNER_LABEL[vs[0]["winner"] if consistent else "tie"]
        totals = {c: sum(sum(v["scores"][c][k] for k in CRITERIA) for v in vs) / len(vs) for c in CONDITIONS}
        crit = {
            c: {k: sum(v["scores"][c][k] for v in vs) / len(vs) for k in CRITERIA} for c in CONDITIONS
        }
        results.append(
            {
                "case": case["id"],
                "skill": case["skill"],
                "prompt": " / ".join(case["turns"]),
                "winner": winner,
                "order_consistent": consistent if len(vs) > 1 else None,
                "confidence": sum(v["confidence"] for v in vs) / len(vs),
                "baseline_total": totals["baseline"],
                "with_skill_total": totals["with-skill"],
                "delta": totals["with-skill"] - totals["baseline"],
                "criteria": crit,
                "first_position_wins": sum(v["first_position_won"] for v in vs if v["winner"] != "tie"),
                "decisive_verdicts": sum(v["winner"] != "tie" for v in vs),
                "words": {c: stats[case["id"]][c]["words"] for c in CONDITIONS},
                "redactions": {c: stats[case["id"]][c]["redactions"] for c in CONDITIONS},
                "reason": " | ".join(v["reason"] for v in vs),
                "skill_helped": _unique(x for v in vs for x in v["strengths"]["with-skill"]),
                "skill_hurt": _unique(
                    [x for v in vs for x in v["weaknesses"]["with-skill"]]
                    + [f"baseline better: {x}" for v in vs for x in v["strengths"]["baseline"]]
                ),
            }
        )

    skills = []
    for skill_id in meta["skills"]:
        rs = [r for r in results if r["skill"] == skill_id]
        if not rs:
            continue
        w = sum(r["winner"] == "skill" for r in rs)
        l = sum(r["winner"] == "baseline" for r in rs)
        t = len(rs) - w - l
        decisive = sum(r["decisive_verdicts"] for r in rs)
        consistent = [r["order_consistent"] for r in rs if r["order_consistent"] is not None]
        skills.append(
            {
                "skill": skill_id,
                "cases": len(rs),
                "skill_wins": w,
                "baseline_wins": l,
                "ties": t,
                "score": w / len(rs),
                "win_rate": (w + 0.5 * t) / len(rs),
                "sign_test_p": sign_test(w, l),
                "mean_baseline_total": _mean(r["baseline_total"] for r in rs),
                "mean_with_skill_total": _mean(r["with_skill_total"] for r in rs),
                "mean_delta": _mean(r["delta"] for r in rs),
                "criterion_delta": {
                    k: _mean(r["criteria"]["with-skill"][k] - r["criteria"]["baseline"][k] for r in rs) for k in CRITERIA
                },
                "mean_confidence": _mean(r["confidence"] for r in rs),
                "order_consistency": (sum(consistent) / len(consistent)) if consistent else None,
                "first_position_win_share": (sum(r["first_position_wins"] for r in rs) / decisive) if decisive else None,
                "mean_words": {c: _mean(r["words"][c] for r in rs) for c in CONDITIONS},
                "redactions": {c: sum(r["redactions"][c] for r in rs) for c in CONDITIONS},
            }
        )

    write_json(run / "summary.json", {"run": meta, "skills": skills, "cases": results, "problems": problems})
    _write_tsv(run / "summary.tsv", results)
    (run / "summary.md").write_text(_render_md(run, meta, skills, results, problems), encoding="utf-8")
    print(f"Wrote {rel(run / 'summary.md')}, summary.tsv, summary.json")
    for s in skills:
        print(
            f"  {s['skill']}: skill {s['skill_wins']} / baseline {s['baseline_wins']} / tie {s['ties']}"
            f"  score {s['score']:.3f}  win rate {s['win_rate']:.0%}  delta {s['mean_delta']:+.1f}"
        )


def _unique(items) -> list[str]:
    return list(dict.fromkeys(items))


def _mean(values) -> float:
    values = list(values)
    return sum(values) / len(values) if values else 0.0


def _fmt(v, spec=".2f", none="n/a"):
    return none if v is None else format(v, spec)


def _write_tsv(path: Path, results: list[dict]) -> None:
    cols = ["case", "winner", "confidence", "baseline_total", "with_skill_total", "delta", "order_consistent", "reason"]
    lines = ["\t".join(cols)]
    for r in results:
        row = [
            r["case"],
            r["winner"],
            f"{r['confidence']:.2f}",
            f"{r['baseline_total']:.1f}",
            f"{r['with_skill_total']:.1f}",
            f"{r['delta']:+.1f}",
            "" if r["order_consistent"] is None else str(r["order_consistent"]).lower(),
            r["reason"].replace("\t", " ").replace("\n", " "),
        ]
        lines.append("\t".join(row))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _render_md(run: Path, meta: dict, skills: list[dict], results: list[dict], problems: list[str]) -> str:
    max_total = 5 * len(CRITERIA)
    out = [
        "# Agent A/B comparison (blind judge)",
        "",
        f"- Run: `{rel(run)}`",
        f"- Created: {meta['created']}  |  Source: `{meta['source']}`  |  Seed: {meta['seed']}",
        f"- Judging: {'both orders per case' if meta['both_orders'] else 'one randomized order per case'}"
        f"  |  Web access for generators: {'yes' if meta['allow_web'] else 'no'}",
        f"- Totals are out of {max_total} ({len(CRITERIA)} criteria x 5). Score = skill wins / cases;"
        " win rate counts a tie as half a win.",
        "",
        "## Per-skill results",
        "",
        "| Skill | Cases | Skill wins | Baseline wins | Ties | Score | Win rate | Sign test p | Mean total (base -> skill) | Delta |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|---:|",
    ]
    for s in skills:
        out.append(
            f"| {s['skill']} | {s['cases']} | {s['skill_wins']} | {s['baseline_wins']} | {s['ties']} "
            f"| {s['score']:.3f} | {s['win_rate']:.0%} | {_fmt(s['sign_test_p'])} "
            f"| {s['mean_baseline_total']:.1f} -> {s['mean_with_skill_total']:.1f} | {s['mean_delta']:+.1f} |"
        )
    out += ["", "## Score delta by criterion (with skill minus baseline)", ""]
    out.append("| Skill | " + " | ".join(CRITERIA) + " |")
    out.append("|---|" + "---:|" * len(CRITERIA))
    for s in skills:
        out.append(f"| {s['skill']} | " + " | ".join(f"{s['criterion_delta'][k]:+.2f}" for k in CRITERIA) + " |")
    out += [
        "",
        "## Bias checks",
        "",
        "A first-position win share far from 50% means the judge favours a slot. Redactions count source mentions",
        "scrubbed before judging; a lopsided count means some responses still carried provenance hints.",
        "",
        "| Skill | Order consistency | First-position win share | Mean words (base / skill) | Redactions (base / skill) |",
        "|---|---:|---:|---|---|",
    ]
    for s in skills:
        out.append(
            f"| {s['skill']} | {_fmt(s['order_consistency'], '.0%')} | {_fmt(s['first_position_win_share'], '.0%')} "
            f"| {s['mean_words']['baseline']:.0f} / {s['mean_words']['with-skill']:.0f} "
            f"| {s['redactions']['baseline']} / {s['redactions']['with-skill']} |"
        )
    out += ["", "## Cases", "", "| Case | Winner | Conf. | Delta | Prompt | Reason |", "|---|---|---:|---:|---|---|"]
    for r in results:
        prompt = r["prompt"].replace("|", "\\|").replace("\n", " ")
        prompt = prompt if len(prompt) <= 90 else prompt[:87] + "..."
        reason = r["reason"].replace("|", "\\|").replace("\n", " ")
        flag = "" if r["order_consistent"] in (None, True) else " (orders disagreed)"
        out.append(f"| {r['case']} | {r['winner']}{flag} | {r['confidence']:.2f} | {r['delta']:+.1f} | {prompt} | {reason} |")
    for title, field in (("Where the skill helped", "skill_helped"), ("Where the skill hurt or fell short", "skill_hurt")):
        out += ["", f"## {title}", ""]
        rows = [(r["case"], x) for r in results for x in r[field]]
        out += [f"- `{case}`: {x}" for case, x in rows] or ["- None recorded."]
    if problems:
        out += ["", "## Excluded verdicts", ""] + [f"- {p}" for p in problems]
    out += [
        "",
        "## Recommended skill changes",
        "",
        "<!-- Filled in by the aggregator step of evals/run-agent-ab-test.md. -->",
    ]
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------- CLI


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("prepare", help="collect prompts and write generator tasks")
    p.add_argument("--run-dir", required=True)
    p.add_argument("--config", default=str(REPO_ROOT / "skillbench.yaml"))
    p.add_argument("--skill", action="append", default=[], help="skill id; repeatable")
    p.add_argument("--all", action="store_true", help="every skill in skillbench.yaml")
    p.add_argument("--scenarios", help="named set under evals/<skill>/ab-scenarios/ (one --skill)")
    p.add_argument("--case-file", action="append", default=[], help="prompt file; repeatable (one --skill)")
    p.add_argument("--cases", type=lambda s: [int(x) for x in s.split(",")], help="1-based case numbers, e.g. 1,3,5")
    p.add_argument("--limit", type=int, help="first N cases per skill")
    p.add_argument("--seed", type=int, help="randomization seed (default: random, recorded in run.json)")
    p.add_argument("--both-orders", action="store_true", help="judge each case twice with A/B swapped")
    p.add_argument("--allow-web", action="store_true", help="let both generators use web search/fetch")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_prepare)

    for name, func, helptext in (
        ("status", cmd_status, "list missing generations and verdicts"),
        ("blind", cmd_blind, "assign A/B, scrub leaks, write judge packets"),
        ("unblind", cmd_unblind, "map verdicts back and write the per-skill report"),
    ):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("--run-dir", required=True)
        if name == "blind":
            p.add_argument("--force", action="store_true")
        if name == "unblind":
            p.add_argument("--allow-partial", action="store_true", help="report on valid verdicts only")
        p.set_defaults(func=func)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()

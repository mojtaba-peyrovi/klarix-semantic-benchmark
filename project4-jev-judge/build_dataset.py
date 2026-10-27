"""Experiment J1, step 1: join traces + scores + rubric + truth into one judged-answers dataset.

Writes runs/jev_judge/dataset.jsonl (one record per judged answer) and prints the inventory
(DEV_PLAN_JEV_JUDGE section 5.2). Free: no LLM call of any kind.

Split: the three pinned Project 1 runs are the test split (every headline number comes from
it); every other run directory with both traces.jsonl and scores.csv is the dev split (used
only to tune criteria v2).

Run as a file: `uv run python project4-jev-judge/build_dataset.py` (the folder name has a
hyphen, so it is not a package).
"""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from pathlib import Path

import yaml

from shared.evals.golden_questions import load_golden_questions
from shared.evals.judge import CACHE_DIR, _cache_key
from shared.evals.scorers import resolve_truth_ref
from shared.settings import REPO_ROOT, load_settings
from shared.world.truth import ANSWERS_PATH

RUNS_DIR = REPO_ROOT / "runs"
OUT_DIR = RUNS_DIR / "jev_judge"
DATASET_PATH = OUT_DIR / "dataset.jsonl"


def _pinned_test_runs() -> list[str]:
    pins = yaml.safe_load((REPO_ROOT / "config" / "runs.yaml").read_text(encoding="utf-8"))
    return [v for v in pins["project1"].values() if v]


def _truncate_tail(text: str, n: int = 60) -> str:
    return text if len(text) <= n else text[:n] + "..."


def _load_run(run_dir: Path) -> list[tuple[dict, dict]]:
    """(scores row, trace) pairs in order. scores.csv has one extra 'consistency' row per
    numeric/table question; traces.jsonl has none, so they align after dropping those."""
    with (run_dir / "scores.csv").open(encoding="utf-8", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["paraphrase_index"] != "consistency"]
    traces = [
        json.loads(line)
        for line in (run_dir / "traces.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if len(rows) != len(traces):
        raise SystemExit(f"{run_dir.name}: {len(rows)} scored rows but {len(traces)} traces")
    for row, trace in zip(rows, traces, strict=True):
        if row["paraphrase"] != trace["question"]:
            raise SystemExit(
                f"{run_dir.name}: row/trace misaligned at {row['question_id']} "
                f"{_truncate_tail(row['paraphrase'])!r} vs {_truncate_tail(trace['question'])!r}"
            )
    return list(zip(rows, traces, strict=True))


def _bool(value: str) -> bool | None:
    return None if value == "" else value == "True"


def build() -> list[dict]:
    settings = load_settings()
    judge_model = settings.models.judge
    answers = json.loads(ANSWERS_PATH.read_text(encoding="utf-8"))
    questions = {q.id: q for q in load_golden_questions()}
    test_runs = _pinned_test_runs()

    records: list[dict] = []
    dropped: Counter[str] = Counter()
    for run_dir in sorted(
        p for p in RUNS_DIR.iterdir() if p.is_dir() and not p.name.startswith(".")
    ):
        if not ((run_dir / "traces.jsonl").exists() and (run_dir / "scores.csv").exists()):
            continue
        split = "test" if run_dir.name in test_runs else "dev"
        for row, trace in _load_run(run_dir):
            q = questions[row["question_id"]]
            truth = resolve_truth_ref(answers, q.expected.truth_ref)
            output = trace["output"]

            # The judge cache key includes the rubric, question, output and truth. If today's
            # inputs still hash to a cache entry, the stored verdict was made with exactly
            # today's rubric. A miss means the rubric (or truth) changed since that run.
            key = _cache_key(
                judge_model,
                row["paraphrase"],
                q.rubric,
                json.dumps(output, sort_keys=True, default=str),
                json.dumps(truth, sort_keys=True, default=str),
            )
            cache_path = CACHE_DIR / f"{key}.json"
            cached = (
                json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else None
            )
            judge_passed = _bool(row["judge_passed"])
            if cached is None:
                dropped[f"{split}: verdict not in judge cache (rubric or truth changed)"] += 1
                if split == "dev":
                    continue
            elif judge_passed is not None and cached["passed"] != judge_passed:
                dropped[f"{split}: cache verdict differs from scores.csv"] += 1

            records.append(
                {
                    "split": split,
                    "run": run_dir.name,
                    "question_id": q.id,
                    "category": q.category,
                    "planted_problems": q.planted_problems(),
                    "paraphrase_index": int(row["paraphrase_index"]),
                    "paraphrase": row["paraphrase"],
                    "terminal_tool": trace["terminal_tool"],
                    "agent_output": output,
                    "rubric": q.rubric,
                    "expected_kind": q.expected.kind,
                    "truth_ref": q.expected.truth_ref,
                    "truth": truth,
                    "tolerance_pct": q.expected.tolerance_pct,
                    "numeric_gates": "P4" not in q.planted_problems(),
                    "judge_passed": judge_passed,
                    "judge_reason": row["judge_reason"],
                    "judge_cache_key": key,
                    "judge_in_cache": cached is not None,
                    "numeric_passed": _bool(row["numeric_passed"]),
                    "clarification_passed": _bool(row["clarification_passed"]),
                    "overall_passed": _bool(row["passed"]),
                    # No final answer at all: code fails it before any judge is involved.
                    "trivial": trace["terminal_tool"] not in ("final_answer", "ask_clarification"),
                }
            )
    build.dropped = dropped  # type: ignore[attr-defined]
    return records


def _table(title: str, counter: Counter) -> None:
    print(f"\n{title}")
    for k, v in sorted(counter.items()):
        print(f"  {k}: {v}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    records = build()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    DATASET_PATH.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, sort_keys=True) for r in records) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {len(records)} records -> {DATASET_PATH.relative_to(REPO_ROOT)}")

    test = [r for r in records if r["split"] == "test"]
    dev = [r for r in records if r["split"] == "dev"]
    print(f"test: {len(test)}   dev: {len(dev)}")
    _table("per run", Counter(f"{r['split']} {r['run']}" for r in records))
    _table("test, per category", Counter(r["category"] for r in test))
    _table(
        "test, per planted problem",
        Counter(p or "none" for r in test for p in (r["planted_problems"] or [None])),
    )
    _table("test, per question", Counter(r["question_id"] for r in test))
    _table(
        "trivial (no final answer)",
        Counter(f"{r['split']} {r['run']}" for r in records if r["trivial"]),
    )
    _table(
        "Claude verdict on test (pass / fail)",
        Counter(str(r["judge_passed"]) for r in test),
    )
    missing = [r for r in records if not r["judge_in_cache"] or r["judge_passed"] is None]
    print(f"\nrecords whose Claude verdict is missing from scores.csv or the cache: {len(missing)}")
    for reason, n in build.dropped.items():  # type: ignore[attr-defined]
        print(f"  {reason}: {n}")
    if len(dev) < 40:
        print(f"\nNOTE: dev has only {len(dev)} usable answers (< ~40): v2 may not be worth doing.")


if __name__ == "__main__":
    main()

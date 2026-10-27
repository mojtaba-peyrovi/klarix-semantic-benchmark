"""Experiment J1 CLI: `uv run python project4-jev-judge/run.py judge`.

Judges the dataset with the hybrid judge (criteria v1) and writes one row per answer to
runs/jev_judge/hybrid_<criteria>_<model>.jsonl. Jev calls are cached, so a rerun costs nothing.
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

import typer

sys.path.insert(0, str(Path(__file__).resolve().parent))
import criteria as crit  # noqa: E402
import hybrid_judge as hj  # noqa: E402
from jev_client import JEV_MODEL, JevClient  # noqa: E402

from shared.settings import REPO_ROOT  # noqa: E402
from shared.world.truth import ANSWERS_PATH  # noqa: E402

OUT_DIR = REPO_ROOT / "runs" / "jev_judge"
DATASET = OUT_DIR / "dataset.jsonl"
CRITERIA_DIR = Path(__file__).resolve().parent / "criteria"

app = typer.Typer(add_completion=False)


@app.callback()
def _main() -> None:
    """Experiment J1: a cheap judge built from TypeSafe Jev plus deterministic code."""


def load_dataset(split: str | None = None) -> list[dict]:
    rows = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines() if line]
    return [r for r in rows if split is None or r["split"] == split]


def result_path(version: str, model: str, tag: str = "") -> Path:
    return OUT_DIR / f"hybrid_{version}_{model}{'_' + tag if tag else ''}.jsonl"


@app.command()
def judge(
    split: str = typer.Option("test", help="test | dev"),
    version: str = typer.Option("v1", help="criteria version"),
    model: str = typer.Option(JEV_MODEL, help="pinned Jev model id (never an alias)"),
    rerun_tag: str = typer.Option(
        "", help="J-5 determinism re-run: bypass the cache, write a separate cache and result file"
    ),
) -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if model.endswith("latest") or model.endswith("preview"):
        raise SystemExit(f"{model!r} is an alias; pin an exact model id such as {JEV_MODEL}")
    path = CRITERIA_DIR / f"{version}.yaml"
    if version == "v1" and not crit.hash_matches(path, CRITERIA_DIR / "v1.sha256"):
        raise SystemExit("criteria/v1.yaml does not match criteria/v1.sha256: v1 is frozen")
    criteria = crit.load_criteria(path)
    problems = crit.validate(criteria, sorted(criteria))
    if problems:
        raise SystemExit("invalid criteria:\n" + "\n".join(problems))
    if not DATASET.exists():
        raise SystemExit("dataset missing: run `make jev-dataset` first")

    answers = json.loads(ANSWERS_PATH.read_text(encoding="utf-8"))
    records = load_dataset(split)
    if rerun_tag:  # never overwrite the original cache or results
        jev = JevClient(model=model, cache_dir=OUT_DIR / f"jev_cache_{rerun_tag}", read_cache=False)
    else:
        jev = JevClient(model=model)
    rows = []
    try:
        for rec in records:
            rows.append(hj.judge_record(rec, criteria[rec["question_id"]], answers, jev))
    finally:
        jev.close()

    out = result_path(version, model, rerun_tag)
    out.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, sort_keys=True) for r in rows) + "\n",
        encoding="utf-8",
    )
    called = [r for r in rows if r["jev_called"]]
    fresh = [r for r in called if not r["jev_cached"]]
    lat = sorted(r["latency_ms"] for r in called)
    print(f"{len(rows)} answers judged -> {out.relative_to(REPO_ROOT)}")
    print(
        f"  passed: {sum(r['passed'] for r in rows)}   uncertain (band 0.2-0.8): "
        f"{sum(r['uncertain'] for r in rows)}"
    )
    print(
        f"  Jev requests: {len(called)} ({len(fresh)} new, {len(called) - len(fresh)} from cache)"
    )
    print(
        f"  input tokens: {sum(r['input_tokens'] for r in called):,}   "
        f"cost: ${sum(r['cost_usd'] for r in called):.6f}"
    )
    if lat:
        print(f"  latency ms: p50 {statistics.median(lat):.0f}   max {lat[-1]:.0f}")


if __name__ == "__main__":
    app()

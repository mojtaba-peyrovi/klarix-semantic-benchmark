"""Claude re-judge baseline (DEV_PLAN_JEV_JUDGE section 7.2).

Re-runs the REAL `shared.evals.judge.judge` (same model, prompt and inputs; judge.py is not
edited) with its cache redirected to runs/jev_judge/claude_rejudge/cache, so nothing is read
from or written to runs/.judge_cache. A recording client wraps the Anthropic client to capture
the real token usage and latency of every call.

  estimate   free: counts input tokens with Anthropic's token-counting endpoint
  run        PAID: needs --max-usd; stops if the running cost would pass it
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import typer

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import OUT_DIR, load_dataset  # noqa: E402

import shared.evals.judge as judge_mod  # noqa: E402
from shared.settings import load_settings  # noqa: E402

REJUDGE_DIR = OUT_DIR / "claude_rejudge"
RESULTS = REJUDGE_DIR / "results.jsonl"
TOKEN_COUNTS = REJUDGE_DIR / "input_token_counts.json"
WORKERS = 4

app = typer.Typer(add_completion=False)


@app.callback()
def _main() -> None:
    """Claude re-judge of the Experiment J1 test split."""


class _Messages:
    def __init__(self, inner: Any, log: list[dict], dry_run: bool) -> None:
        self._inner, self._log, self._dry = inner, log, dry_run

    def create(self, **kw: Any) -> Any:
        if self._dry:
            # Same request judge() would send, but only COUNTED (free), never generated.
            n = self._inner.count_tokens(
                model=kw["model"],
                system=kw["system"],
                messages=kw["messages"],
                tools=kw["tools"],
                tool_choice=kw["tool_choice"],
            )
            self._log.append({"input_tokens": n.input_tokens})
            block = SimpleNamespace(type="tool_use", input={"pass": True, "reason": ""})
            return SimpleNamespace(content=[block])
        t0 = time.perf_counter()
        resp = self._inner.create(**kw)
        self._log.append(
            {
                "input_tokens": resp.usage.input_tokens,
                "output_tokens": resp.usage.output_tokens,
                "latency_ms": (time.perf_counter() - t0) * 1000,
            }
        )
        return resp


class RecordingClient:
    def __init__(self, inner: anthropic.Anthropic, dry_run: bool = False) -> None:
        self.log: list[dict] = []
        self.messages = _Messages(inner.messages, self.log, dry_run)


def _judge(rec: dict, model: str, client: RecordingClient) -> Any:
    return judge_mod.judge(
        question=rec["paraphrase"],
        agent_output=rec["agent_output"],
        rubric=rec["rubric"],
        truth=rec["truth"],
        model=model,
        client=client,  # type: ignore[arg-type]
    )


def _price(model: str) -> tuple[float, float]:
    p = load_settings().models.prices[model]
    return p.input, p.output


@app.command()
def estimate(assumed_output_tokens: int = 400) -> None:
    """Free. Counts the exact input tokens of every test-split judge request."""
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    model = load_settings().models.judge
    records = load_dataset("test")
    client = RecordingClient(anthropic.Anthropic(), dry_run=True)
    original = judge_mod.CACHE_DIR
    with tempfile.TemporaryDirectory() as tmp:
        judge_mod.CACHE_DIR = Path(tmp)  # throwaway: the dry run's fake verdicts are discarded
        try:
            for rec in records:
                _judge(rec, model, client)
        finally:
            judge_mod.CACHE_DIR = original
    tokens_in = sum(e["input_tokens"] for e in client.log)
    counts = {
        f"{r['run']}|{r['question_id']}|{r['paraphrase_index']}": e["input_tokens"]
        for r, e in zip(records, client.log, strict=True)
    }
    REJUDGE_DIR.mkdir(parents=True, exist_ok=True)
    TOKEN_COUNTS.write_text(json.dumps(counts, indent=0), encoding="utf-8")
    p_in, p_out = _price(model)
    n = len(records)
    print(f"model: {model}   requests: {n}   input tokens (counted): {tokens_in:,}")
    print(f"  mean {tokens_in / n:,.0f} per request   prices: ${p_in}/M in, ${p_out}/M out")
    for label, out_tok in (
        ("assumed output", assumed_output_tokens),
        ("upper bound (max_tokens=1024)", 1024),
    ):
        cost = tokens_in * p_in / 1e6 + n * out_tok * p_out / 1e6
        print(f"  {label}: {out_tok} tokens/request -> ${cost:.2f}")


@app.command()
def run(
    max_usd: float = typer.Option(..., help="hard cap; the run stops before passing it"),
    subset: str = typer.Option("all", help="all | disagreements (hybrid v1 vs published verdict)"),
) -> None:
    """PAID. Re-judges the test answers; resumable (already-judged answers are skipped)."""
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    model = load_settings().models.judge
    p_in, p_out = _price(model)
    REJUDGE_DIR.mkdir(parents=True, exist_ok=True)
    judge_mod.CACHE_DIR = REJUDGE_DIR / "cache"  # never read or write runs/.judge_cache

    def key(r: dict) -> tuple:
        return (r["run"], r["question_id"], r["paraphrase_index"])

    done = {}
    if RESULTS.exists():
        for line in RESULTS.read_text(encoding="utf-8").splitlines():
            if line:
                row = json.loads(line)
                done[key(row)] = row
    pool_records = load_dataset("test")
    if subset == "disagreements":
        from run import result_path

        hybrid = {
            key(r): r["passed"]
            for r in map(
                json.loads, result_path("v1", "jev-1.13.0").read_text("utf-8").splitlines()
            )
        }
        pool_records = [r for r in pool_records if hybrid[key(r)] != r["judge_passed"]]
    elif subset != "all":
        raise SystemExit("--subset must be 'all' or 'disagreements'")
    todo = [r for r in pool_records if key(r) not in done]
    print(f"{len(done)} already judged, {len(todo)} to do, cap ${max_usd:.2f}")

    spent = sum(r["cost_usd"] for r in done.values())
    inner = anthropic.Anthropic()
    t_start = time.perf_counter()

    def one(rec: dict) -> dict:
        client = RecordingClient(inner)
        result = _judge(rec, model, client)
        u = client.log[-1]
        return {
            "run": rec["run"],
            "question_id": rec["question_id"],
            "paraphrase_index": rec["paraphrase_index"],
            "passed": result.passed,
            "reason": result.reason,
            "input_tokens": u["input_tokens"],
            "output_tokens": u["output_tokens"],
            "latency_ms": u["latency_ms"],
            "cost_usd": u["input_tokens"] * p_in / 1e6 + u["output_tokens"] * p_out / 1e6,
        }

    with RESULTS.open("a", encoding="utf-8") as out, ThreadPoolExecutor(WORKERS) as pool:
        for i in range(0, len(todo), WORKERS):
            if spent >= max_usd:
                print(f"STOP: spent ${spent:.2f} reached the cap ${max_usd:.2f}")
                break
            for row in pool.map(one, todo[i : i + WORKERS]):
                spent += row["cost_usd"]
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                out.flush()
    wall = time.perf_counter() - t_start
    print(f"done. spent ${spent:.4f}; wall-clock {wall:.0f}s with {WORKERS} workers")


if __name__ == "__main__":
    app()

"""J-1 spike: shape, usage, latency and determinism of one Jev fan-out request on toy data."""

from __future__ import annotations

import statistics
import sys
import time

from dotenv import load_dotenv
from typesafe_sdk import Noul, TypeSafeClient

MODEL = "jev-1.13.0"
PRICE_PER_M_INPUT = 0.042

STATE = {
    "question": "How many orders did we have last month?",
    "answer": "We had 5,898 orders in August 2026. Note: the last day looks incomplete, so the "
    "real figure may be higher. I assumed an order means a non-cancelled order.",
    "assumptions": ["An order is any non-cancelled order."],
    "caveats": ["August 31 appears to be a partial day."],
}
STATEMENTS = {
    "states_definition": "The answer states which definition of an order it used.",
    "flags_partial_day": "The answer says the last day of the period looks incomplete.",
    "mentions_internal_accounts": "The answer mentions internal or test accounts.",
    "mentions_refunds": "The answer mentions refunds or returns.",
    "asks_clarification": "The answer asks the user a clarifying question.",
    "hedges": "The answer expresses uncertainty about its own figure.",
    "names_a_month": "The answer names a calendar month.",
    "mentions_cancelled": "The answer mentions cancelled orders.",
    "recommends_action": "The answer recommends the user take a follow-up action.",
    "mentions_channel": "The answer mentions a marketing channel.",
}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    load_dotenv()
    questions = {k: Noul(instructions=v) for k, v in STATEMENTS.items()}
    runs, lat = [], []
    with TypeSafeClient() as client:
        for i in range(10):
            t0 = time.perf_counter()
            resp = client.system_one(state=STATE, questions=questions, model=MODEL)
            lat.append((time.perf_counter() - t0) * 1000)
            runs.append({k: resp.nouls[k].noul for k in STATEMENTS})
            if i == 0:
                print("response type:", type(resp).__name__, "| model:", resp.model)
                print("usage:", resp.usage, "| request_id:", resp.request_id)
                print("answers keys:", list(resp.answers)[:3], "...")
                cost = (resp.usage.input_tokens or 0) * PRICE_PER_M_INPUT / 1e6
                print(f"cost per call: ${cost:.8f}")
    print(
        f"\nlatency ms: min {min(lat):.0f} median {statistics.median(lat):.0f} max {max(lat):.0f}"
    )
    print("\nprobabilities (run 0) and spread over 10 runs:")
    worst = 0.0
    for k in STATEMENTS:
        vals = [r[k] for r in runs]
        spread = max(vals) - min(vals)
        worst = max(worst, spread)
        print(f"  {k:28s} {vals[0]:.4f}  spread {spread:.6f}")
    print(f"\nlargest spread: {worst:.6f}; identical across runs: {worst == 0.0}")


if __name__ == "__main__":
    main()

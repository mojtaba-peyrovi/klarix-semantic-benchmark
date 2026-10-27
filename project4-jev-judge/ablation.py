"""J-5 numeric ablation (DEV_PLAN_JEV_JUDGE section 9, item 2).

For the numeric questions, the code check for the number is replaced by a Jev statement that
asks the model to compare numbers ("the answer reports X within N percent of Y"), which Jev's
own documentation says it cannot do reliably. Everything else (the other criteria, the rule)
is unchanged, so any difference comes from asking Jev to do the number comparison.

These statements deliberately break the v1 guard rail against numeric comparisons: that is the
point of the ablation. The committed v1 criteria are not touched.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import typer

sys.path.insert(0, str(Path(__file__).resolve().parent))
import criteria as crit  # noqa: E402
import hybrid_judge as hj  # noqa: E402
from criteria import Criterion, QuestionCriteria  # noqa: E402
from jev_client import JEV_MODEL, JevClient  # noqa: E402
from run import CRITERIA_DIR, OUT_DIR, load_dataset  # noqa: E402

from shared.world.truth import ANSWERS_PATH  # noqa: E402

app = typer.Typer(add_completion=False)


@app.callback()
def _main() -> None:
    """J-5 numeric ablation."""


def _pct(x: float) -> str:
    return f"{x * 100:.2f} percent"


def replacement_statements(answers: dict[str, Any]) -> dict[str, dict[str, str]]:
    """question id -> {code criterion id -> the Jev statement that replaces it}."""
    lm, wt, lq = answers["last_month"], answers["window_totals"], answers["last_quarter"]
    rel = "(relative to that value)"
    months = ", ".join(f"{r['month']}: {r['signups']}" for r in answers["signups_last_6_months"])
    return {
        "Q01": {
            "within_tolerance": f"The answer reports an order count within 2 percent {rel} of "
            f"{lm['orders']}."
        },
        "Q02": {
            "within_tolerance": f"The answer reports a net revenue within 2 percent {rel} of "
            f"{lm['net_revenue']:.2f}."
        },
        "Q05": {
            "values_match": f"The answer reports monthly signups within 5 percent {rel} of each "
            f"of these values: {months}."
        },
        "Q06": {
            "matched_gross": f"The answer reports a revenue figure within 3 percent {rel} of "
            f"{lq['gross_revenue']:.2f}.",
            "matched_net": f"The answer reports a revenue figure within 3 percent {rel} of "
            f"{lq['net_revenue']:.2f}.",
        },
        "Q07": {
            "within_tolerance": f"The answer reports an average order value within 3 percent "
            f"{rel} of {wt['aov']:.2f}."
        },
        "Q08": {
            "within_tolerance": f"The answer reports a return rate within 3 percent {rel} of "
            f"{_pct(wt['return_rate'])}."
        },
        "Q09": {
            "within_tolerance": f"The answer reports a conversion rate within 5 percent {rel} of "
            f"{_pct(wt['session_conversion_rate'])}."
        },
        "Q14": {
            "within_tolerance": f"The answer reports a repeat purchase rate within 5 percent "
            f"{rel} of {_pct(answers['repeat_purchase_rate_90d'])}."
        },
    }


def ablated(
    criteria: dict[str, QuestionCriteria], answers: dict[str, Any]
) -> dict[str, QuestionCriteria]:
    out = {}
    for qid, replace in replacement_statements(answers).items():
        new = []
        for c in criteria[qid].criteria:
            if c.id in replace:
                new.append(Criterion(id=c.id, kind="jev", statement=replace[c.id]))
            elif c.when and any(r in c.when for r in replace):
                # `when` may only read code criteria, and the criterion it read is now a
                # Jev statement, so the precondition is dropped (Jev is simply always asked).
                new.append(c.model_copy(update={"when": None}))
            else:
                new.append(c)
        out[qid] = QuestionCriteria(rule=criteria[qid].rule, criteria=new)
    return out


def ablation_path(model: str) -> Path:
    return OUT_DIR / f"ablation_{model}.jsonl"


@app.command()
def run(model: str = JEV_MODEL) -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if not crit.hash_matches(CRITERIA_DIR / "v1.yaml", CRITERIA_DIR / "v1.sha256"):
        raise SystemExit("criteria/v1.yaml does not match criteria/v1.sha256")
    answers = json.loads(ANSWERS_PATH.read_text(encoding="utf-8"))
    criteria = ablated(crit.load_criteria(CRITERIA_DIR / "v1.yaml"), answers)
    jev = JevClient(model=model, cache_dir=OUT_DIR / "jev_cache_ablation")
    rows = []
    try:
        for rec in load_dataset("test"):
            if rec["question_id"] in criteria:
                rows.append(hj.judge_record(rec, criteria[rec["question_id"]], answers, jev))
    finally:
        jev.close()
    ablation_path(model).write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, sort_keys=True) for r in rows) + "\n",
        encoding="utf-8",
    )
    print(f"{len(rows)} answers -> {ablation_path(model).name}")
    calls = sum(r["jev_called"] for r in rows)
    cost = sum(r["cost_usd"] for r in rows)
    print(f"  Jev requests {calls}   cost ${cost:.6f}")


if __name__ == "__main__":
    app()

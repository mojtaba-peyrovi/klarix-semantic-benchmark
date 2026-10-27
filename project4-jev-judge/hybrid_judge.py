"""The hybrid judge (DEV_PLAN_JEV_JUDGE section 7.1): code checks for every fact, one Jev
request for the meaning statements, a rule evaluated in code, and an uncertainty flag.

`decide()` is pure (no I/O): it turns code results + Jev probabilities into a verdict, so the
analysis can re-decide under other uncertainty bands without calling Jev again.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from checks import CHECKS, CheckContext  # noqa: E402
from criteria import (  # noqa: E402
    Criterion,
    QuestionCriteria,
    evaluate_expression,
    render_statement,
)
from jev_client import JevClient  # noqa: E402

DEFAULT_BAND = (0.2, 0.8)
TRIVIAL_TOOLS = ("final_answer", "ask_clarification")


def build_state(record: dict[str, Any]) -> dict[str, Any]:
    """What Jev reads: the question and the agent's answer as DATA. Not the rubric, not the
    truth, not the criteria (those go only in the questions), not the tool trace."""
    out = record["agent_output"]
    state: dict[str, Any] = {"question_asked": record["paraphrase"]}
    if record["terminal_tool"] == "ask_clarification":
        state["clarifying_question"] = out.get("question", "")
        state["options"] = out.get("options") or []
    else:
        state["answer"] = out.get("answer", "")
        state["key_numbers"] = out.get("key_numbers") or []
        state["assumptions"] = out.get("assumptions") or []
        state["caveats"] = out.get("caveats") or []
    return state


@dataclass(frozen=True)
class Decision:
    passed: bool
    uncertain: bool
    values: dict[str, bool]  # criterion id -> final truth value
    active: dict[str, bool]  # criterion id -> its `when` precondition held
    decisive: list[str]  # ids whose flip alone would change the verdict


def _when_holds(c: Criterion, code_values: dict[str, bool]) -> bool:
    return True if not c.when else evaluate_expression(c.when, code_values)


def decide(
    qc: QuestionCriteria,
    code_values: dict[str, bool],
    probs: dict[str, float | None],
    band: tuple[float, float] = DEFAULT_BAND,
) -> Decision:
    """A Jev criterion is True at probability >= 0.5, False below, and False when its `when`
    precondition fails. The verdict is uncertain if a Jev criterion the verdict actually
    depended on (flipping it alone would change the verdict) has a probability inside `band`."""
    values: dict[str, bool] = {}
    active: dict[str, bool] = {}
    for c in qc.criteria:
        if c.kind == "code":
            values[c.id] = code_values[c.id]
            active[c.id] = True
        else:
            active[c.id] = _when_holds(c, code_values)
            p = probs.get(c.id)
            values[c.id] = bool(active[c.id] and p is not None and p >= 0.5)

    passed = evaluate_expression(qc.rule, values)
    decisive = []
    for c in qc.criteria:
        if not active[c.id]:
            continue
        flipped = {**values, c.id: not values[c.id]}
        if evaluate_expression(qc.rule, flipped) != passed:
            decisive.append(c.id)

    lo, hi = band
    uncertain = any(
        c.kind == "jev"
        and c.id in decisive
        and probs.get(c.id) is not None
        and lo <= probs[c.id] <= hi  # type: ignore[operator]
        for c in qc.criteria
    )
    return Decision(passed, uncertain, values, active, decisive)


def run_code_checks(qc: QuestionCriteria, ctx: CheckContext) -> dict[str, Any]:
    return {
        c.id: CHECKS[c.check](ctx, c.args)  # type: ignore[index]
        for c in qc.criteria
        if c.kind == "code"
    }


def judge_record(
    record: dict[str, Any],
    qc: QuestionCriteria,
    answers: dict[str, Any],
    jev: JevClient,
    band: tuple[float, float] = DEFAULT_BAND,
) -> dict[str, Any]:
    """Judge one dataset record. Returns a JSON-serialisable result row."""
    base = {
        "run": record["run"],
        "question_id": record["question_id"],
        "paraphrase_index": record["paraphrase_index"],
        "trivial": record["trivial"],
    }
    if record["terminal_tool"] not in TRIVIAL_TOOLS:
        return {
            **base,
            "passed": False,
            "uncertain": False,
            "reason": f"no final answer (terminal_tool={record['terminal_tool']})",
            "values": {},
            "probs": {},
            "decisive": [],
            "code_details": {},
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "latency_ms": 0.0,
            "jev_called": False,
        }

    ctx = CheckContext(
        terminal_tool=record["terminal_tool"],
        output=record["agent_output"],
        answers=answers,
        truth_ref=record["truth_ref"],
        tolerance_pct=record["tolerance_pct"],
    )
    code_results = run_code_checks(qc, ctx)
    code_values = {k: r.value for k, r in code_results.items()}

    jev_criteria = [c for c in qc.criteria if c.kind == "jev"]
    probs: dict[str, float | None] = {}
    tokens_in = tokens_out = 0
    cost = latency = 0.0
    cached = True
    if jev_criteria:
        # Speculative fan-out: ask every statement, even those whose `when` may be false;
        # decide() ignores the answers it should not use.
        statements = {c.id: render_statement(c.statement, answers) for c in jev_criteria}  # type: ignore[arg-type]
        answer = jev.ask(build_state(record), statements)
        probs = dict(answer.probs)
        tokens_in, tokens_out = answer.input_tokens, answer.output_tokens
        cost, latency, cached = answer.cost_usd, answer.latency_ms, answer.cached

    d = decide(qc, code_values, probs, band)
    return {
        **base,
        "passed": d.passed,
        "uncertain": d.uncertain,
        "reason": "rule: " + qc.rule,
        "values": d.values,
        "probs": {k: v for k, v in probs.items() if d.active.get(k)},
        "all_probs": probs,
        "decisive": d.decisive,
        "code_details": {k: r.detail for k, r in code_results.items()},
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        "cost_usd": cost,
        "latency_ms": latency,
        "jev_called": bool(jev_criteria),
        "jev_cached": cached if jev_criteria else None,
    }

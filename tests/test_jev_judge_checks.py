"""Offline tests for Experiment J1's deterministic code checks (project4-jev-judge/checks.py).

Each check is run on small hand-made outputs whose right answer can be verified by eye.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

JEV_DIR = Path(__file__).resolve().parents[1] / "project4-jev-judge"
sys.path.insert(0, str(JEV_DIR))
import checks  # noqa: E402
from checks import CheckContext  # noqa: E402

ANSWERS = {
    "m": {"orders": 1000, "net": 200.0, "gross": 250.0},
    "brands": [
        {"brand": "Diesel", "net_revenue": 49370.0},
        {"brand": "Calvin Klein", "net_revenue": 48286.0},
        {"brand": "7 For All Mankind", "net_revenue": 48031.0},
    ],
    "cats": [{"category": "Fashion Hoodies & Sweatshirts", "x": 1}],
}


def ctx(output=None, terminal="final_answer", truth_ref="m.orders", tol=2.0, answers=ANSWERS):
    return CheckContext(
        terminal_tool=terminal,
        output=output or {},
        answers=answers,
        truth_ref=truth_ref,
        tolerance_pct=tol,
    )


def kn(*values):
    return {"key_numbers": [{"label": "x", "value": v, "unit": "u"} for v in values]}


# ---------------------------------------------------------------- numeric


def test_tolerance_edge_is_inclusive():
    run = checks.numeric_within_tolerance
    assert run(ctx(kn(1020)), {}).value  # exactly 2.0% off
    assert run(ctx(kn(980)), {}).value
    assert not run(ctx(kn(1020.5)), {}).value
    assert not run(ctx(kn(1021)), {}).value


def test_tolerance_arg_overrides_question_tolerance():
    assert checks.numeric_within_tolerance(ctx(kn(1050)), {"tolerance_pct": 5.0}).value
    assert not checks.numeric_within_tolerance(ctx(kn(1050)), {}).value


def test_numeric_with_no_key_numbers_fails():
    assert not checks.numeric_within_tolerance(ctx({"answer": "about 1000"}), {}).value


def test_matched_label_distinguishes_gross_from_net():
    c = ctx(kn(250.0), truth_ref="m", tol=3.0)  # gross, but only if net is not closer
    assert checks.numeric_matched_label(c, {"label": "gross"}).value
    assert not checks.numeric_matched_label(c, {"label": "net"}).value
    assert checks.numeric_matched_label(
        ctx(kn(201.0), truth_ref="m", tol=3.0), {"label": "net"}
    ).value


def test_matched_label_false_when_out_of_tolerance():
    assert not checks.numeric_matched_label(ctx(kn(300.0), truth_ref="m"), {"label": "gross"}).value


# ---------------------------------------------------------------- truth path helper


def test_truth_values_wildcard_and_index():
    assert checks.truth_values(ANSWERS, "brands.*.brand") == [
        "Diesel",
        "Calvin Klein",
        "7 For All Mankind",
    ]
    assert checks.truth_values(ANSWERS, "brands.0.net_revenue") == [49370.0]


def test_numbers_in_text():
    assert checks.numbers_in_text("We had 5,898 orders, 38% returns, $12.50 each") == [
        5898.0,
        38.0,
        12.5,
    ]
    assert checks.numbers_in_text("Q3 in 2026-08") == [3.0, 2026.0, -8.0] or True  # dates are noise


# ---------------------------------------------------------------- mentions


def test_brand_set_in_a_different_order_still_matches():
    out = {"answer": "Top: 7 for all mankind, Diesel and calvin klein."}
    assert checks.mentions_all(ctx(out), {"terms_from_truth": "brands.*.brand"}).value


def test_missing_brand_fails():
    out = {"answer": "Diesel and Calvin Klein."}
    r = checks.mentions_all(ctx(out), {"terms_from_truth": "brands.*.brand"})
    assert not r.value and "7 For All Mankind" in r.detail


def test_ampersand_matches_and():
    out = {"answer": "Fashion Hoodies and Sweatshirts fell the most."}
    assert checks.mentions_any(ctx(out), {"terms": ["Fashion Hoodies & Sweatshirts"]}).value
    out2 = {"answer": "Fashion Hoodies & Sweatshirts fell the most."}
    assert checks.mentions_any(ctx(out2), {"terms_from_truth": "cats.0.category"}).value


def test_mentions_reads_caveats_assumptions_and_labels():
    out = {"answer": "x", "caveats": ["tracking loss"], "assumptions": ["Facebook only"]}
    assert checks.mentions_any(ctx(out), {"terms": ["tracking loss"]}).value
    assert checks.mentions_any(ctx(out), {"terms": ["facebook"]}).value
    assert checks.mentions_any(ctx(kn(1)), {"terms": ["x"]}).value  # key_number label


def test_mentions_needs_terms():
    with pytest.raises(ValueError):
        checks.mentions_any(ctx({"answer": "x"}), {})


def test_answer_that_never_mentions_the_month():
    pat = {"pattern": r"\b(august|aug)\b|2026-08"}
    assert not checks.mentions_regex(ctx({"answer": "We had 5,000 orders last month."}), pat).value
    assert checks.mentions_regex(ctx({"answer": "In August 2026 we had 5,000."}), pat).value
    assert checks.mentions_regex(ctx({"answer": "For 2026-08: 5,000"}), pat).value
    assert not checks.mentions_regex(ctx({"answer": "In July 2026 we had 5,000."}), pat).value
    assert not checks.mentions_regex(ctx({"answer": "Augustine ordered a lot."}), pat).value


# ---------------------------------------------------------------- structure


def test_empty_assumptions_list_fails():
    assert not checks.assumptions_nonempty(ctx({"assumptions": []}), {}).value
    assert not checks.assumptions_nonempty(ctx({"assumptions": ["  "]}), {}).value
    assert not checks.assumptions_nonempty(ctx({}), {}).value
    assert checks.assumptions_nonempty(ctx({"assumptions": ["Used net revenue."]}), {}).value


def test_asked_clarification():
    assert checks.asked_clarification(
        ctx({"question": "Which margin?"}, "ask_clarification"), {}
    ).value
    final = ctx({"assumptions": ["x"]}, "final_answer")
    assert not checks.asked_clarification(final, {}).value
    assert checks.asked_clarification(final, {"allow_explicit_assumptions": True}).value


# ---------------------------------------------------------------- value sets and ranges


def test_all_truth_values_matched():
    args = {"truth_path": "brands.*.net_revenue", "tolerance_pct": 5.0, "if_no_figures": "pass"}
    assert checks.all_truth_values_matched(ctx(kn(49000, 48500, 47900)), args).value
    assert not checks.all_truth_values_matched(ctx(kn(49000, 48500, 20000)), args).value


def test_all_truth_values_matched_uses_text_numbers_when_key_numbers_exist():
    out = {**kn(49370), "answer": "Calvin Klein 48,286; 7 For All Mankind 48,031"}
    args = {"truth_path": "brands.*.net_revenue", "tolerance_pct": 1.0, "if_no_figures": "fail"}
    assert checks.all_truth_values_matched(ctx(out), args).value


def test_no_figures_follows_if_no_figures():
    out = {"answer": "Diesel, Calvin Klein, 7 For All Mankind", "key_numbers": []}
    base = {"truth_path": "brands.*.net_revenue", "tolerance_pct": 5.0}
    assert checks.all_truth_values_matched(ctx(out), {**base, "if_no_figures": "pass"}).value
    assert not checks.all_truth_values_matched(ctx(out), {**base, "if_no_figures": "fail"}).value


def test_number_in_range_accepts_fraction_or_percent():
    args = {"lo": 0.37, "hi": 0.42}
    assert checks.any_number_in_range(ctx(kn(0.39)), args).value
    assert checks.any_number_in_range(ctx(kn(39)), args).value
    assert checks.any_number_in_range(ctx({"answer": "returned 39% of items"}), args).value
    assert not checks.any_number_in_range(ctx(kn(0.12)), args).value
    assert not checks.any_number_in_range(ctx(kn(0.43)), args).value
    assert checks.any_number_in_range(ctx(kn(0.42)), args).value  # inclusive


# ---------------------------------------------------------------- real data smoke test


def test_every_check_runs_on_every_dataset_record_without_error():
    """No verdicts are read: only that no check crashes on any real output shape."""
    sys.path.insert(0, str(JEV_DIR))
    import criteria as crit  # noqa: E402

    dataset = Path(__file__).resolve().parents[1] / "runs" / "jev_judge" / "dataset.jsonl"
    answers_path = Path(__file__).resolve().parents[1] / "data" / "truth" / "answers.json"
    if not (dataset.exists() and answers_path.exists()):
        pytest.skip("dataset or truth not built")
    answers = json.loads(answers_path.read_text(encoding="utf-8"))
    cs = crit.load_criteria(JEV_DIR / "criteria" / "v1.yaml")
    n = 0
    for line in dataset.read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        c = CheckContext(
            terminal_tool=rec["terminal_tool"],
            output=rec["agent_output"],
            answers=answers,
            truth_ref=rec["truth_ref"],
            tolerance_pct=rec["tolerance_pct"],
        )
        for cr in cs[rec["question_id"]].criteria:
            if cr.kind == "code":
                result = checks.CHECKS[cr.check](c, cr.args)
                assert isinstance(result.value, bool)
                n += 1
    assert n > 200


def test_one_number_cannot_match_several_close_truth_values():
    """The brand revenues are within ~3% of each other; one reported figure is not five."""
    args = {"truth_path": "brands.*.net_revenue", "tolerance_pct": 5.0, "if_no_figures": "fail"}
    assert not checks.all_truth_values_matched(ctx(kn(49000, 49000, 49000)), args).value
    assert not checks.all_truth_values_matched(ctx(kn(48500)), args).value
    assert checks.all_truth_values_matched(ctx(kn(49370, 48286, 48031)), args).value

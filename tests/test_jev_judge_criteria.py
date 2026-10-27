"""Offline tests for the pre-registered criteria file (project4-jev-judge/criteria/v1.yaml)."""

from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JEV_DIR = ROOT / "project4-jev-judge"
sys.path.insert(0, str(JEV_DIR))
import criteria as crit  # noqa: E402
from criteria import Criterion, QuestionCriteria  # noqa: E402

from shared.evals.golden_questions import load_golden_questions  # noqa: E402

V1 = JEV_DIR / "criteria" / "v1.yaml"
V1_HASH = JEV_DIR / "criteria" / "v1.sha256"
QUESTION_IDS = [q.id for q in load_golden_questions()]


@pytest.fixture(scope="module")
def v1():
    return crit.load_criteria(V1)


def test_v1_is_valid(v1):
    assert crit.validate(v1, QUESTION_IDS) == []


def test_every_question_q01_to_q20_present(v1):
    assert sorted(v1) == sorted(QUESTION_IDS) and len(v1) == 20


def test_v1_hash_is_committed_and_matches():
    assert V1_HASH.exists(), "run `uv run python project4-jev-judge/criteria.py` to freeze v1"
    assert crit.hash_matches(V1, V1_HASH), "criteria/v1.yaml changed after it was frozen"


def test_hash_ignores_line_endings(tmp_path):
    a, b = tmp_path / "a.yaml", tmp_path / "b.yaml"
    a.write_bytes(b"x: 1\ny: 2\n")
    b.write_bytes(b"x: 1\r\ny: 2\r\n")
    assert crit.criteria_hash(a) == crit.criteria_hash(b)


def test_rules_are_satisfiable_and_not_tautologies(v1):
    """A rule that is always true (or never true) would make the question meaningless."""
    for qid, qc in v1.items():
        ids = [c.id for c in qc.criteria]
        outcomes = set()
        for combo in itertools.product([False, True], repeat=len(ids)):
            outcomes.add(crit.evaluate_expression(qc.rule, dict(zip(ids, combo, strict=True))))
        assert outcomes == {True, False}, f"{qid}: rule is constant"


def test_truth_paths_and_placeholders_resolve(v1):
    answers_path = ROOT / "data" / "truth" / "answers.json"
    if not answers_path.exists():
        pytest.skip("truth not built")
    answers = json.loads(answers_path.read_text(encoding="utf-8"))
    from checks import truth_values

    for qid, qc in v1.items():
        for c in qc.criteria:
            for key in ("terms_from_truth", "truth_path"):
                if key in c.args:
                    assert truth_values(answers, c.args[key]), f"{qid}.{c.id}"
            if c.kind == "jev":
                rendered = crit.render_statement(c.statement, answers)
                assert "{" not in rendered, f"{qid}.{c.id}"


def test_placeholder_is_filled_from_truth():
    answers = {"top": [{"country": "China"}]}
    assert crit.render_statement("Names {truth:top.0.country}.", answers) == "Names China."


# ---------------------------------------------------------------- the numeric guard rail


@pytest.mark.parametrize(
    "statement",
    [
        "The reported figure is within 5 of the truth.",
        "The answer says returns are 38% of items.",
        "The number is close to the expected value.",
        "The answer reports at least 3 channels.",
        "The answer gives 5,898 orders.",
        "The count is approximately right.",
    ],
)
def test_guard_rejects_numeric_comparisons(statement):
    assert crit.statement_problems(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "The answer says Knitwear had no sales before October 2025.",
        "The answer names Search as the top channel for new customers.",
        "The answer says one channel is far more profitable than the others.",
        "The answer names {truth:a.0.b} as the country with the most customers.",
    ],
)
def test_guard_allows_entities_years_and_qualitative_claims(statement):
    assert crit.statement_problems(statement) == []


def test_every_v1_statement_passes_the_guard(v1):
    for qid, qc in v1.items():
        for c in qc.criteria:
            if c.kind == "jev":
                assert crit.statement_problems(c.statement) == [], f"{qid}.{c.id}"


# ---------------------------------------------------------------- validation catches mistakes


def _one(criteria, rule, qid="Q01"):
    return {qid: QuestionCriteria(rule=rule, criteria=criteria)}


def _code(i, check="mentions_any", **kw):
    return Criterion(id=i, kind="code", check=check, args={"terms": ["x"]}, **kw)


def _jev(i, statement="The answer names Search.", **kw):
    return Criterion(id=i, kind="jev", statement=statement, **kw)


@pytest.mark.parametrize(
    ("name", "mutant", "expected"),
    [
        ("unknown check", _one([_code("a", "no_such_check")], "a"), "unknown check"),
        ("unknown id in rule", _one([_code("a")], "a and b"), "unknown ids"),
        ("duplicate id", _one([_code("a"), _code("a")], "a"), "duplicate"),
        ("jev without statement", _one([_jev("a", "")], "a"), "needs a statement"),
        (
            "numeric jev statement",
            _one([_jev("a", "The value is within 5 of 100.")], "a"),
            "statement",
        ),
        ("unused criterion", _one([_code("a"), _jev("b")], "a"), "not used by the rule"),
        ("when uses a jev id", _one([_jev("a"), _jev("b", when="a")], "a and b"), "code ids only"),
        ("bad expression", _one([_code("a")], "a +"), "bad rule"),
        (
            "code with statement",
            _one([Criterion(id="a", kind="code", check="mentions_any", statement="s")], "a"),
            "no statement",
        ),
        ("function call in rule", _one([_code("a")], "len(a)"), "bad rule"),
    ],
)
def test_validate_catches(name, mutant, expected):
    problems = crit.validate(mutant, ["Q01"])
    assert any(expected in p for p in problems), (name, problems)


def test_validate_flags_missing_and_extra_questions():
    problems = crit.validate(_one([_code("a")], "a", qid="Q99"), ["Q01"])
    assert any("Q01: missing" in p for p in problems)
    assert any("Q99" in p for p in problems)


def test_expression_evaluation_is_safe():
    with pytest.raises(ValueError):
        crit.evaluate_expression("__import__('os').system('x')", {})
    assert crit.evaluate_expression("a and not b", {"a": True, "b": False})
    assert not crit.evaluate_expression("a or b", {"a": False, "b": False})

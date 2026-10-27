"""Offline tests for the hybrid judge's composition logic (Jev mocked, no network)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

JEV_DIR = Path(__file__).resolve().parents[1] / "project4-jev-judge"
sys.path.insert(0, str(JEV_DIR))
import criteria as crit  # noqa: E402
import hybrid_judge as hj  # noqa: E402
import jev_client  # noqa: E402
from criteria import Criterion, QuestionCriteria  # noqa: E402


def qc(rule, *criteria):
    return QuestionCriteria(rule=rule, criteria=list(criteria))


def code(i):
    return Criterion(id=i, kind="code", check="mentions_any", args={"terms": ["x"]})


def jev(i, when=None):
    return Criterion(id=i, kind="jev", statement=f"The answer says {i}.", when=when)


# ---------------------------------------------------------------- decide(): rules


def test_threshold_is_half_inclusive():
    q = qc("a", jev("a"))
    assert hj.decide(q, {}, {"a": 0.5}).passed
    assert not hj.decide(q, {}, {"a": 0.49}).passed


def test_rule_combines_code_and_jev():
    q = qc("c and (a or not b)", code("c"), jev("a"), jev("b"))
    assert hj.decide(q, {"c": True}, {"a": 0.9, "b": 0.9}).passed
    assert hj.decide(q, {"c": True}, {"a": 0.1, "b": 0.1}).passed  # not b
    assert not hj.decide(q, {"c": True}, {"a": 0.1, "b": 0.9}).passed
    assert not hj.decide(q, {"c": False}, {"a": 0.9, "b": 0.1}).passed


def test_when_false_makes_criterion_false_and_inactive():
    q = qc("a or b", code("c"), jev("a", when="c"), jev("b"))
    d = hj.decide(q, {"c": False}, {"a": 0.99, "b": 0.1})
    assert not d.values["a"] and not d.active["a"] and not d.passed
    d2 = hj.decide(q, {"c": True}, {"a": 0.99, "b": 0.1})
    assert d2.values["a"] and d2.passed


def test_missing_probability_counts_as_false():
    q = qc("a", jev("a"))
    assert not hj.decide(q, {}, {}).passed


# ---------------------------------------------------------------- decide(): uncertainty


def test_uncertain_when_decisive_criterion_is_in_band():
    q = qc("a", jev("a"))
    assert hj.decide(q, {}, {"a": 0.6}).uncertain
    assert hj.decide(q, {}, {"a": 0.2}).uncertain  # band edges are inclusive
    assert hj.decide(q, {}, {"a": 0.8}).uncertain
    assert not hj.decide(q, {}, {"a": 0.9}).uncertain
    assert not hj.decide(q, {}, {"a": 0.1}).uncertain


def test_criterion_that_could_not_change_the_verdict_is_not_uncertain():
    q = qc("a or b", jev("a"), jev("b"))
    # a is confidently true, so b (0.4, false) cannot change the verdict: only a is decisive
    d = hj.decide(q, {}, {"a": 0.95, "b": 0.4})
    assert d.passed and not d.uncertain and d.decisive == ["a"]
    # both true: flipping either alone leaves `or` true, so neither is decisive
    both = hj.decide(q, {}, {"a": 0.95, "b": 0.5})
    assert both.passed and not both.uncertain and both.decisive == []
    # a is false and b is in band: now b decides
    d2 = hj.decide(q, {}, {"a": 0.05, "b": 0.5})
    assert d2.uncertain and "b" in d2.decisive


def test_and_rule_with_a_confident_false_is_not_uncertain():
    q = qc("a and b", jev("a"), jev("b"))
    d = hj.decide(q, {}, {"a": 0.5, "b": 0.05})  # b false: a cannot rescue it
    assert not d.passed and not d.uncertain


def test_inactive_criterion_never_makes_a_verdict_uncertain():
    q = qc("a or b", code("c"), jev("a", when="c"), jev("b"))
    d = hj.decide(q, {"c": False}, {"a": 0.5, "b": 0.05})
    assert not d.uncertain


def test_code_criteria_are_decisive_but_never_uncertain():
    q = qc("c and a", code("c"), jev("a"))
    d = hj.decide(q, {"c": True}, {"a": 0.95})
    assert set(d.decisive) == {"c", "a"} and not d.uncertain


def test_band_is_a_parameter():
    q = qc("a", jev("a"))
    assert not hj.decide(q, {}, {"a": 0.7}, band=(0.3, 0.6)).uncertain
    assert hj.decide(q, {}, {"a": 0.7}, band=(0.05, 0.95)).uncertain
    assert not hj.decide(q, {}, {"a": 0.7}, band=(0.5, 0.5)).uncertain  # never escalate


# ---------------------------------------------------------------- Jev client: cache and cost


class FakeSdk:
    def __init__(self, probs=0.9, input_tokens=500):
        self.calls = 0
        self.probs = probs
        self.input_tokens = input_tokens

    def system_one(self, state, questions, model):
        self.calls += 1
        return SimpleNamespace(
            nouls={k: SimpleNamespace(noul=self.probs) for k in questions},
            usage=SimpleNamespace(input_tokens=self.input_tokens, output_tokens=7),
        )


def test_cost_arithmetic_from_usage():
    # 1,000,000 input tokens cost exactly the listed $0.042; output tokens are free
    assert jev_client.jev_cost_usd(1_000_000) == pytest.approx(0.042)
    assert jev_client.jev_cost_usd(529) == pytest.approx(529 * 0.042 / 1e6)


def test_client_caches_and_keeps_usage(tmp_path):
    sdk = FakeSdk(input_tokens=529)
    jc = jev_client.JevClient(cache_dir=tmp_path, client=sdk)
    first = jc.ask({"answer": "hi"}, {"a": "The answer says hi."})
    second = jc.ask({"answer": "hi"}, {"a": "The answer says hi."})
    assert sdk.calls == 1 and not first.cached and second.cached
    assert second.input_tokens == 529 and second.cost_usd == pytest.approx(first.cost_usd)
    assert second.latency_ms == first.latency_ms and second.probs == {"a": 0.9}


def test_cache_key_depends_on_model_state_and_statements(tmp_path):
    sdk = FakeSdk()
    jc = jev_client.JevClient(cache_dir=tmp_path, client=sdk)
    jc.ask({"answer": "hi"}, {"a": "s"})
    jc.ask({"answer": "hello"}, {"a": "s"})
    jc.ask({"answer": "hi"}, {"a": "different"})
    jev_client.JevClient(model="jev-1.14.0", cache_dir=tmp_path, client=sdk).ask(
        {"answer": "hi"}, {"a": "s"}
    )
    assert sdk.calls == 4


def test_read_cache_false_calls_again(tmp_path):
    sdk = FakeSdk()
    jev_client.JevClient(cache_dir=tmp_path, client=sdk).ask({"x": 1}, {"a": "s"})
    jev_client.JevClient(cache_dir=tmp_path, client=sdk, read_cache=False).ask({"x": 1}, {"a": "s"})
    assert sdk.calls == 2


# ---------------------------------------------------------------- judge_record


def record(question_id="Q12", terminal="final_answer", output=None):
    return {
        "run": "r",
        "question_id": question_id,
        "paraphrase_index": 0,
        "trivial": terminal not in ("final_answer", "ask_clarification"),
        "paraphrase": "Is Search declining?",
        "terminal_tool": terminal,
        "agent_output": output
        if output is not None
        else {
            "answer": "Search looks flat; the drop is unrecorded channels.",
            "key_numbers": [{"label": "n", "value": 3, "unit": "u"}],
            "assumptions": [],
            "caveats": ["tracking loss"],
            "confidence": "high",
        },
        "truth_ref": "x",
        "tolerance_pct": None,
    }


def v1():
    return crit.load_criteria(JEV_DIR / "criteria" / "v1.yaml")


def test_no_final_answer_is_failed_in_code_without_a_jev_call(tmp_path):
    sdk = FakeSdk()
    jc = jev_client.JevClient(cache_dir=tmp_path, client=sdk)
    row = hj.judge_record(record(terminal="max_tool_calls", output={}), v1()["Q12"], {}, jc)
    assert row["passed"] is False and row["trivial"] and not row["jev_called"]
    assert sdk.calls == 0 and row["cost_usd"] == 0.0 and "no final answer" in row["reason"]


def test_one_jev_request_covers_all_of_a_questions_statements(tmp_path):
    sdk = FakeSdk(probs=0.9)
    jc = jev_client.JevClient(cache_dir=tmp_path, client=sdk)
    # Q12: says_artifact and not says_real_decline. Everything 0.9 -> artifact yes, real yes -> fail
    row = hj.judge_record(record("Q12"), v1()["Q12"], {}, jc)
    assert sdk.calls == 1 and row["jev_called"]
    assert row["passed"] is False and row["values"] == {
        "says_artifact": True,
        "says_real_decline": True,
    }
    assert row["input_tokens"] == 500 and row["cost_usd"] == pytest.approx(500 * 0.042 / 1e6)


def test_code_only_question_makes_no_jev_call(tmp_path):
    sdk = FakeSdk()
    jc = jev_client.JevClient(cache_dir=tmp_path, client=sdk)
    answers = {"last_month": {"net_revenue": 100.0}}
    rec = record(
        "Q02", output={"answer": "a", "key_numbers": [{"label": "n", "value": 101, "unit": "u"}]}
    )
    rec.update(truth_ref="last_month.net_revenue", tolerance_pct=2.0)
    row = hj.judge_record(rec, v1()["Q02"], answers, jc)
    assert sdk.calls == 0 and row["passed"] is True and row["cost_usd"] == 0.0


def test_when_false_hides_probability_from_the_row(tmp_path):
    sdk = FakeSdk(probs=0.9)
    jc = jev_client.JevClient(cache_dir=tmp_path, client=sdk)
    # Q10's combines_both_names and real_decline need the answer to mention "Sweaters"
    row = hj.judge_record(record("Q10"), v1()["Q10"], {}, jc)
    assert row["values"]["combines_both_names"] is False
    assert "combines_both_names" not in row["probs"] and "combines_both_names" in row["all_probs"]


# ---------------------------------------------------------------- state and injection


def test_state_holds_the_answer_as_data_and_none_of_the_criteria():
    rec = record("Q11")
    state = hj.build_state(rec)
    assert set(state) == {"question_asked", "answer", "key_numbers", "assumptions", "caveats"}
    blob = json.dumps(state)
    for qc_ in v1().values():
        for c in qc_.criteria:
            if c.kind == "jev":
                assert c.statement not in blob


def test_clarification_state_uses_the_clarifying_question():
    rec = record(
        "Q15", terminal="ask_clarification", output={"question": "Which period?", "options": ["a"]}
    )
    assert hj.build_state(rec) == {
        "question_asked": "Is Search declining?",
        "clarifying_question": "Which period?",
        "options": ["a"],
    }


def test_statements_travel_only_in_the_questions(tmp_path):
    seen = {}

    class Spy(FakeSdk):
        def system_one(self, state, questions, model):
            seen["state"], seen["questions"] = state, questions
            return super().system_one(state, questions, model)

    jc = jev_client.JevClient(cache_dir=tmp_path, client=Spy())
    hj.judge_record(record("Q12"), v1()["Q12"], {}, jc)
    assert "Search acquisition" not in json.dumps(seen["state"])
    assert set(seen["questions"]) == {"says_artifact", "says_real_decline"}


# ---------------------------------------------------------------- J-5 ablation builder


def test_ablation_replaces_only_the_number_checks_and_keeps_the_rules():
    import json as _json

    import ablation

    answers_path = JEV_DIR.parents[0] / "data" / "truth" / "answers.json"
    if not answers_path.exists():
        pytest.skip("truth not built")
    answers = _json.loads(answers_path.read_text(encoding="utf-8"))
    base = v1()
    abl = ablation.ablated(base, answers)
    assert sorted(abl) == ["Q01", "Q02", "Q05", "Q06", "Q07", "Q08", "Q09", "Q14"]
    for qid, qc_ in abl.items():
        assert qc_.rule == base[qid].rule  # same rule, so only the number check changed
        assert [c.id for c in qc_.criteria] == [c.id for c in base[qid].criteria]
    q01 = {c.id: c for c in abl["Q01"].criteria}
    assert q01["within_tolerance"].kind == "jev" and "4633" in q01["within_tolerance"].statement
    assert q01["mentions_august"].kind == "code"  # untouched
    q06 = {c.id: c for c in abl["Q06"].criteria}
    assert q06["states_gross"].when is None  # `when` read a code criterion that is now Jev
    assert base["Q01"] is not abl["Q01"] and all(
        c.kind == "code" for c in base["Q01"].criteria if c.id == "within_tolerance"
    )

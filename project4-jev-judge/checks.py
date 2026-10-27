"""Deterministic code checks for Experiment J1's hybrid judge (DEV_PLAN_JEV_JUDGE section 6.2).

Everything numeric, set-based or structural lives here, never in a Jev statement. The numeric
and clarification checks wrap `shared.evals.scorers` (reused, not copied or edited).

Each check is `fn(ctx, args) -> CheckResult`. `CHECKS` maps the names used in
criteria/v1.yaml to these functions.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from shared.evals.scorers import score_clarification, score_numeric


@dataclass(frozen=True)
class CheckContext:
    """Everything a code check may look at. `answers` is the whole truth file
    (data/truth/answers.json); `truth_ref`/`tolerance_pct` come from the golden question."""

    terminal_tool: str
    output: dict[str, Any]
    answers: dict[str, Any]
    truth_ref: str
    tolerance_pct: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CheckResult:
    value: bool
    detail: str


# ---------------------------------------------------------------- text and number helpers


def normalize(text: str) -> str:
    """Lower-case, '&' -> 'and', whitespace collapsed, so 'Hoodies & Sweatshirts' matches
    'hoodies and sweatshirts'."""
    return re.sub(r"\s+", " ", text.lower().replace("&", " and ")).strip()


def output_text(output: dict[str, Any]) -> str:
    """The answer's readable text: answer, key-number labels, assumptions, caveats, and for a
    clarification the question and options."""
    parts: list[str] = []
    for key in ("answer", "question"):
        if isinstance(output.get(key), str):
            parts.append(output[key])
    for key in ("assumptions", "caveats", "options"):
        parts.extend(str(x) for x in (output.get(key) or []))
    parts.extend(str(kn.get("label", "")) for kn in (output.get("key_numbers") or []))
    return "\n".join(parts)


_NUMBER_RE = re.compile(r"(?<![\w.])-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.])-?\d+(?:\.\d+)?")


def numbers_in_text(text: str) -> list[float]:
    """Plain numbers in free text ('5,898' -> 5898.0). No unit suffixes ('1.2k' reads as 1.2)."""
    return [float(m.replace(",", "")) for m in _NUMBER_RE.findall(text)]


def key_number_values(output: dict[str, Any]) -> list[float]:
    values = []
    for kn in output.get("key_numbers") or []:
        v = kn.get("value") if isinstance(kn, dict) else None
        if isinstance(v, int | float) and not isinstance(v, bool):
            values.append(float(v))
    return values


def truth_values(answers: dict[str, Any], path: str) -> list[Any]:
    """Resolve a dotted path into the truth file. A '*' segment fans out over a list;
    a digit segment indexes a list ('top_5_brands_12m.*.brand')."""
    nodes: list[Any] = [answers]
    for part in path.split("."):
        nxt: list[Any] = []
        for node in nodes:
            if part == "*":
                nxt.extend(node)
            elif part.isdigit():
                nxt.append(node[int(part)])
            else:
                nxt.append(node[part])
        nodes = nxt
    return nodes


def _pct_diff(actual: float, expected: float) -> float:
    if actual == expected == 0:
        return 0.0
    return abs(actual - expected) / max(abs(expected), 1e-9) * 100


# ---------------------------------------------------------------- numeric (wraps scorers)


def numeric_within_tolerance(ctx: CheckContext, args: dict[str, Any]) -> CheckResult:
    """The existing numeric scorer: ANY key_number within tolerance of ANY numeric field
    of the question's truth_ref."""
    tol = args.get("tolerance_pct", ctx.tolerance_pct if ctx.tolerance_pct is not None else 5.0)
    score = score_numeric(
        ctx.output.get("key_numbers") or [], ctx.answers, ctx.truth_ref, float(tol)
    )
    return CheckResult(score.passed, score.reason)


def numeric_matched_label(ctx: CheckContext, args: dict[str, Any]) -> CheckResult:
    """Within tolerance AND the closest truth field is `args.label` (e.g. gross_revenue).
    Q06 needs this: the answer's stated definition must match the number it reports."""
    tol = args.get("tolerance_pct", ctx.tolerance_pct if ctx.tolerance_pct is not None else 5.0)
    score = score_numeric(
        ctx.output.get("key_numbers") or [], ctx.answers, ctx.truth_ref, float(tol)
    )
    ok = score.passed and score.matched_label == args["label"]
    return CheckResult(ok, f"matched {score.matched_label!r}, passed={score.passed}")


def _max_matching(expected: list[float], candidates: list[float], tol: float) -> int:
    """Size of the largest one-to-one assignment of candidates to expected values within
    `tol` percent. One-to-one matters: brand revenues sit within a few percent of each other,
    so without it a single reported number would 'match' all five."""
    options = [[j for j, c in enumerate(candidates) if _pct_diff(c, e) <= tol] for e in expected]
    owner: dict[int, int] = {}

    def assign(i: int, seen: set[int]) -> bool:
        for j in options[i]:
            if j in seen:
                continue
            seen.add(j)
            if j not in owner or assign(owner[j], seen):
                owner[j] = i
                return True
        return False

    return sum(assign(i, set()) for i in range(len(expected)))


def all_truth_values_matched(ctx: CheckContext, args: dict[str, Any]) -> CheckResult:
    """Every value at `truth_path` is matched by a DIFFERENT number in the answer, within
    `tolerance_pct`. Candidates are the key_numbers plus plain numbers in the answer text
    (distinct values only). If the answer gives no key_numbers at all ('figures where
    given'), `if_no_figures` decides."""
    expected = [float(v) for v in truth_values(ctx.answers, args["truth_path"])]
    given = key_number_values(ctx.output)
    if not given:
        passed = args.get("if_no_figures", "fail") == "pass"
        return CheckResult(passed, "no key_numbers given")
    candidates = sorted(set(given + numbers_in_text(output_text(ctx.output))))
    matched = _max_matching(expected, candidates, float(args["tolerance_pct"]))
    return CheckResult(matched == len(expected), f"{matched}/{len(expected)} matched")


def any_number_in_range(ctx: CheckContext, args: dict[str, Any]) -> CheckResult:
    """Some number in the answer lies in [lo, hi], read either as a fraction or as a
    percentage (0.38 or 38)."""
    lo, hi = float(args["lo"]), float(args["hi"])
    candidates = key_number_values(ctx.output) + numbers_in_text(output_text(ctx.output))
    for c in candidates:
        if lo <= c <= hi or lo * 100 <= c <= hi * 100:
            return CheckResult(True, f"found {c}")
    return CheckResult(False, f"no number in [{lo}, {hi}] (or as a percentage)")


# ---------------------------------------------------------------- clarification / structure


def asked_clarification(ctx: CheckContext, args: dict[str, Any]) -> CheckResult:
    score = score_clarification(
        ctx.terminal_tool,
        ctx.output,
        allow_explicit_assumptions=bool(args.get("allow_explicit_assumptions", False)),
    )
    return CheckResult(score.passed, score.reason)


def assumptions_nonempty(ctx: CheckContext, args: dict[str, Any]) -> CheckResult:
    items = [a for a in (ctx.output.get("assumptions") or []) if str(a).strip()]
    return CheckResult(bool(items), f"{len(items)} assumption(s)")


# ---------------------------------------------------------------- mentions


def _terms(ctx: CheckContext, args: dict[str, Any]) -> list[str]:
    terms = [str(t) for t in args.get("terms", [])]
    if "terms_from_truth" in args:
        terms += [str(t) for t in truth_values(ctx.answers, args["terms_from_truth"])]
    if not terms:
        raise ValueError("mentions_* needs `terms` or `terms_from_truth`")
    return terms


def mentions_any(ctx: CheckContext, args: dict[str, Any]) -> CheckResult:
    text = normalize(output_text(ctx.output))
    hits = [t for t in _terms(ctx, args) if normalize(t) in text]
    return CheckResult(bool(hits), f"found {hits}" if hits else "none found")


def mentions_all(ctx: CheckContext, args: dict[str, Any]) -> CheckResult:
    text = normalize(output_text(ctx.output))
    terms = _terms(ctx, args)
    missing = [t for t in terms if normalize(t) not in text]
    return CheckResult(not missing, f"missing {missing}" if missing else "all found")


def mentions_regex(ctx: CheckContext, args: dict[str, Any]) -> CheckResult:
    found = re.search(args["pattern"], normalize(output_text(ctx.output)))
    return CheckResult(bool(found), f"matched {found.group(0)!r}" if found else "no match")


CHECKS: dict[str, Callable[[CheckContext, dict[str, Any]], CheckResult]] = {
    "numeric_within_tolerance": numeric_within_tolerance,
    "numeric_matched_label": numeric_matched_label,
    "all_truth_values_matched": all_truth_values_matched,
    "any_number_in_range": any_number_in_range,
    "asked_clarification": asked_clarification,
    "assumptions_nonempty": assumptions_nonempty,
    "mentions_any": mentions_any,
    "mentions_all": mentions_all,
    "mentions_regex": mentions_regex,
}

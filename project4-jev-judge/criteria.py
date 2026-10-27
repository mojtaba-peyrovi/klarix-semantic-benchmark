"""Loads and validates the decomposed rubrics (criteria/v1.yaml, DEV_PLAN_JEV_JUDGE section 6).

One entry per golden question: an ordered list of atomic criteria, each either a deterministic
code check (`kind: code`, see checks.py) or a yes/no statement for Jev (`kind: jev`), plus a
`rule`: a boolean expression over the criterion ids, evaluated in code. Jev is never asked to
combine conditions.

Also owns the pre-registration hash (criteria/v1.sha256).
"""

from __future__ import annotations

import ast
import hashlib
import re
import sys
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent))
from checks import CHECKS, truth_values  # noqa: E402

CRITERIA_DIR = Path(__file__).resolve().parent / "criteria"


class Criterion(BaseModel):
    id: str
    kind: Literal["code", "jev"]
    check: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    statement: str | None = None
    # Optional precondition: a boolean expression over CODE criterion ids. When it is false
    # the criterion is False and is excluded from the uncertainty flag. Jev is still asked
    # (speculative fan-out); code simply ignores the answer.
    when: str | None = None


class QuestionCriteria(BaseModel):
    rule: str
    criteria: list[Criterion] = Field(min_length=1)


def load_criteria(path: Path) -> dict[str, QuestionCriteria]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw.pop("version", None)
    return {qid: QuestionCriteria.model_validate(body) for qid, body in raw.items()}


# ---------------------------------------------------------------- expressions

_ALLOWED_NODES = (
    ast.Expression,
    ast.BoolOp,
    ast.And,
    ast.Or,
    ast.UnaryOp,
    ast.Not,
    ast.Name,
    ast.Load,
)


def expression_names(expr: str) -> set[str]:
    """Parse a rule/when expression and return the ids it references. Only and / or / not,
    parentheses and criterion ids are allowed -- nothing that could run code."""
    tree = ast.parse(expr, mode="eval")
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise ValueError(f"{expr!r}: only and / or / not and criterion ids are allowed")
        if isinstance(node, ast.Name):
            names.add(node.id)
    return names


def evaluate_expression(expr: str, values: dict[str, bool]) -> bool:
    expression_names(expr)  # validates the node types before anything is evaluated
    return bool(
        eval(compile(ast.parse(expr, mode="eval"), "<rule>", "eval"), {"__builtins__": {}}, values)
    )  # noqa: S307


# ---------------------------------------------------------------- Jev statements

_TRUTH_PLACEHOLDER = re.compile(r"\{truth:([^}]+)\}")


def render_statement(statement: str, answers: dict[str, Any]) -> str:
    """Fill `{truth:dotted.path}` placeholders with the entity name from the truth file."""
    return _TRUTH_PLACEHOLDER.sub(lambda m: str(truth_values(answers, m.group(1))[0]), statement)


# Guard rail against Jev being asked to compare numbers (section 3). Not proof: every
# statement is also reviewed by a human. A statement may contain a 4-digit year (a date is
# text it names), but no other digit, no '%', and none of these words.
_NUMERIC_WORDS = re.compile(
    r"\b(within|close to|closer to|approximately|roughly|about \d|at least|at most|exceeds?)\b",
    re.IGNORECASE,
)
_NON_YEAR_DIGITS = re.compile(r"(?<!\d)(?!(?:19|20)\d\d(?!\d))\d+")

# Reviewed exceptions, id -> reason. Empty on purpose: add one only with a comment and a review.
NUMERIC_GUARD_ALLOW: dict[str, str] = {}


def statement_problems(statement: str) -> list[str]:
    problems = []
    if "%" in statement:
        problems.append("contains '%'")
    stripped = _TRUTH_PLACEHOLDER.sub("", statement)
    if _NON_YEAR_DIGITS.search(stripped):
        problems.append("contains a number")
    if _NUMERIC_WORDS.search(statement):
        problems.append(
            f"contains a numeric-comparison word ({_NUMERIC_WORDS.search(statement).group(0)!r})"
        )  # type: ignore[union-attr]
    return problems


# ---------------------------------------------------------------- validation


def validate(criteria: dict[str, QuestionCriteria], question_ids: list[str]) -> list[str]:
    """Return a list of human-readable problems (empty = valid)."""
    problems: list[str] = []
    for qid in question_ids:
        if qid not in criteria:
            problems.append(f"{qid}: missing")
    for qid in criteria:
        if qid not in question_ids:
            problems.append(f"{qid}: not a golden question")
    for qid, qc in criteria.items():
        ids = [c.id for c in qc.criteria]
        for dup in {i for i in ids if ids.count(i) > 1}:
            problems.append(f"{qid}: duplicate criterion id {dup!r}")
        code_ids = {c.id for c in qc.criteria if c.kind == "code"}
        for c in qc.criteria:
            if c.kind == "code":
                if c.check not in CHECKS:
                    problems.append(f"{qid}.{c.id}: unknown check {c.check!r}")
                if c.statement:
                    problems.append(f"{qid}.{c.id}: a code criterion has no statement")
            else:
                if not (c.statement or "").strip():
                    problems.append(f"{qid}.{c.id}: jev criterion needs a statement")
                if c.check:
                    problems.append(f"{qid}.{c.id}: a jev criterion has no check")
                if c.id not in NUMERIC_GUARD_ALLOW:
                    for p in statement_problems(c.statement or ""):
                        problems.append(f"{qid}.{c.id}: statement {p}")
            if c.when:
                try:
                    unknown = expression_names(c.when) - code_ids
                except (SyntaxError, ValueError) as e:
                    problems.append(f"{qid}.{c.id}: bad `when`: {e}")
                else:
                    if unknown:
                        problems.append(f"{qid}.{c.id}: `when` may use code ids only: {unknown}")
        try:
            unknown = expression_names(qc.rule) - set(ids)
        except (SyntaxError, ValueError) as e:
            problems.append(f"{qid}: bad rule: {e}")
        else:
            if unknown:
                problems.append(f"{qid}: rule references unknown ids {unknown}")
            used = expression_names(qc.rule)
            for c in qc.criteria:
                if c.when:
                    used |= expression_names(c.when)
            unused = set(ids) - used
            if unused:
                problems.append(f"{qid}: criteria not used by the rule: {sorted(unused)}")
    return problems


# ---------------------------------------------------------------- pre-registration hash


def criteria_hash(path: Path) -> str:
    """SHA-256 of the file with line endings normalised, so Windows checkouts agree."""
    data = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def hash_matches(path: Path, hash_path: Path) -> bool:
    return hash_path.exists() and hash_path.read_text(encoding="utf-8").split()[0] == criteria_hash(
        path
    )


def write_hash(path: Path, hash_path: Path) -> str:
    digest = criteria_hash(path)
    hash_path.write_text(f"{digest}  {path.name}\n", encoding="utf-8")
    return digest


if __name__ == "__main__":  # `python criteria.py` freezes v1: rewrites criteria/v1.sha256
    target = CRITERIA_DIR / "v1.yaml"
    print(write_hash(target, CRITERIA_DIR / "v1.sha256"))

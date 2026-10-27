"""Experiment J1 analysis (DEV_PLAN_JEV_JUDGE section 7.3) -> runs/jev_judge/REPORT.md.

Refuses to report v1 numbers if criteria/v1.yaml no longer matches its frozen hash.
Sections that need the Claude re-judge baseline are skipped, and say so, until it exists.
"""

from __future__ import annotations

import csv
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

import typer

sys.path.insert(0, str(Path(__file__).resolve().parent))
import criteria as crit  # noqa: E402
import hybrid_judge as hj  # noqa: E402
import impact  # noqa: E402
from jev_client import JEV_MODEL  # noqa: E402
from run import CRITERIA_DIR, OUT_DIR, load_dataset, result_path  # noqa: E402

app = typer.Typer(add_completion=False)


# ---------------------------------------------------------------- metrics


def confusion(pairs: list[tuple[bool, bool]]) -> dict[str, int]:
    """pairs are (reference verdict, candidate verdict)."""
    c = Counter(pairs)
    return {
        "both_pass": c[(True, True)],
        "both_fail": c[(False, False)],
        "ref_pass_cand_fail": c[(True, False)],
        "ref_fail_cand_pass": c[(False, True)],
    }


def agreement(pairs: list[tuple[bool, bool]]) -> float | None:
    return sum(a == b for a, b in pairs) / len(pairs) if pairs else None


def cohens_kappa(pairs: list[tuple[bool, bool]]) -> float | None:
    """Agreement corrected for chance. None if undefined (no pairs, or both always one value)."""
    n = len(pairs)
    if n == 0:
        return None
    po = sum(a == b for a, b in pairs) / n
    pa = sum(a for a, _ in pairs) / n
    pb = sum(b for _, b in pairs) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return None if pe == 1 else (po - pe) / (1 - pe)


def fmt(x: float | None, pct: bool = False) -> str:
    if x is None:
        return "n/a"
    return f"{x * 100:.1f}%" if pct else f"{x:.3f}"


def percentile(values: list[float], q: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, round(q * (len(s) - 1)))]


# ---------------------------------------------------------------- report sections


def join(dataset: list[dict], hybrid: list[dict]) -> list[dict]:
    index = {(h["run"], h["question_id"], h["paraphrase_index"]): h for h in hybrid}
    out = []
    for rec in dataset:
        h = index[(rec["run"], rec["question_id"], rec["paraphrase_index"])]
        out.append({**rec, "hybrid": h})
    return out


def agreement_table(rows: list[dict], title: str, key) -> list[str]:
    groups: dict[str, list[tuple[bool, bool]]] = {}
    for r in rows:
        for k in key(r):
            groups.setdefault(k, []).append((r["judge_passed"], r["hybrid"]["passed"]))
    lines = [f"**{title}**", "", "| group | n | agreement | kappa |", "|---|---:|---:|---:|"]
    for k in sorted(groups):
        p = groups[k]
        lines.append(f"| {k} | {len(p)} | {fmt(agreement(p), True)} | {fmt(cohens_kappa(p))} |")
    return lines + [""]


def headline(rows: list[dict]) -> list[str]:
    lines = [
        "| answers | n | agreement | kappa | both pass | both fail | Claude pass, hybrid fail "
        "| Claude fail, hybrid pass |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, subset in (
        ("all", rows),
        ("non-trivial only", [r for r in rows if not r["trivial"]]),
    ):
        pairs = [(r["judge_passed"], r["hybrid"]["passed"]) for r in subset]
        c = confusion(pairs)
        lines.append(
            f"| {name} | {len(pairs)} | {fmt(agreement(pairs), True)} | {fmt(cohens_kappa(pairs))} "
            f"| {c['both_pass']} | {c['both_fail']} | {c['ref_pass_cand_fail']} "
            f"| {c['ref_fail_cand_pass']} |"
        )
    return lines + [""]


def shorten(text: str, n: int = 260) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n] + "..."


def disagreements(rows: list[dict]) -> list[str]:
    bad = [r for r in rows if r["judge_passed"] != r["hybrid"]["passed"]]
    lines = [f"{len(bad)} cases where the hybrid and the original Claude verdict differ.", ""]
    for r in sorted(bad, key=lambda r: (r["question_id"], r["run"], r["paraphrase_index"])):
        h = r["hybrid"]
        answer = r["agent_output"].get("answer") or r["agent_output"].get("question") or ""
        probs = ", ".join(f"{k}={v:.2f}" for k, v in sorted(h["probs"].items())) or "(code only)"
        lines += [
            f"- **{r['question_id']}** `{r['run'][:15]}` p{r['paraphrase_index']}: "
            f"Claude **{'pass' if r['judge_passed'] else 'fail'}**, hybrid "
            f"**{'pass' if h['passed'] else 'fail'}**"
            f"{' (trivial)' if r['trivial'] else ''}{' (uncertain)' if h['uncertain'] else ''}",
            f"  - question: {r['paraphrase']}",
            f"  - answer: {shorten(answer)}",
            f"  - Claude: {shorten(r['judge_reason'])}",
            f"  - hybrid: deciding {h['decisive']}; code {h['code_details']}; Jev {probs}",
        ]
    return lines + [""]


def cost_latency(rows: list[dict]) -> list[str]:
    hy = [r["hybrid"] for r in rows]
    called = [h for h in hy if h["jev_called"]]
    n = len(hy)
    tokens = sum(h["input_tokens"] for h in called)
    cost = sum(h["cost_usd"] for h in called)
    lat = [h["latency_ms"] for h in called]
    lines = [
        "| | value |",
        "|---|---:|",
        f"| answers judged | {n} |",
        f"| answers needing no Jev call (trivial or code-only) | {n - len(called)} |",
        f"| Jev requests | {len(called)} |",
        f"| input tokens (total) | {tokens:,} |",
        f"| input tokens per Jev request (mean) | {tokens / max(len(called), 1):,.0f} |",
        f"| total cost | ${cost:.6f} |",
        f"| cost per 1,000 answers | ${cost / n * 1000:.4f} |",
    ]
    if lat:
        lines += [
            f"| Jev latency p50 / p95 (ms) | {statistics.median(lat):.0f} / "
            f"{percentile(lat, 0.95):.0f} |",
        ]
    return lines + [""]


# ---------------------------------------------------------------- cascade (no Claude re-run)

DEFAULT_BAND = hj.DEFAULT_BAND
BANDS = [(0.5, 0.5), (0.4, 0.6), (0.3, 0.7), (0.2, 0.8), (0.1, 0.9), (0.05, 0.95)]
REJUDGE_RESULTS = OUT_DIR / "claude_rejudge" / "results.jsonl"
# Claude's output tokens: measured on the partial re-judge (23 disagreements) when it exists,
# otherwise an assumption of 400.
_rj = (
    [json.loads(x) for x in REJUDGE_RESULTS.read_text(encoding="utf-8").splitlines() if x]
    if REJUDGE_RESULTS.exists()
    else []
)
CLAUDE_OUTPUT_MEASURED = bool(_rj)
CLAUDE_OUTPUT_TOKENS = statistics.mean(r["output_tokens"] for r in _rj) if _rj else 400.0
CLAUDE_LATENCY_P50_MS = statistics.median(r["latency_ms"] for r in _rj) if _rj else None
CLAUDE_PRICE_IN, CLAUDE_PRICE_OUT = 5.0, 25.0  # USD per 1M tokens, config/settings.yaml
TOKEN_COUNTS = OUT_DIR / "claude_rejudge" / "input_token_counts.json"


def row_key(r: dict) -> str:
    return f"{r['run']}|{r['question_id']}|{r['paraphrase_index']}"


def redecide(rows: list[dict], criteria: dict, band: tuple[float, float]) -> None:
    """Recompute each hybrid verdict and uncertainty flag under `band` from the stored
    probabilities (no Jev call). Stored in r['band_passed'] / r['band_uncertain']."""
    for r in rows:
        h = r["hybrid"]
        if not h["values"]:  # trivial: decided in code, never uncertain
            r["band_passed"], r["band_uncertain"] = h["passed"], False
            continue
        qc = criteria[r["question_id"]]
        code_values = {c.id: h["values"][c.id] for c in qc.criteria if c.kind == "code"}
        d = hj.decide(qc, code_values, h["all_probs"], band)
        r["band_passed"], r["band_uncertain"] = d.passed, d.uncertain


def claude_cost_usd(input_tokens: float) -> float:
    return input_tokens * CLAUDE_PRICE_IN / 1e6 + CLAUDE_OUTPUT_TOKENS * CLAUDE_PRICE_OUT / 1e6


def token_counts() -> dict[str, int]:
    if not TOKEN_COUNTS.exists():
        raise SystemExit("run `claude_rejudge.py estimate` first (free) for the token counts")
    return json.loads(TOKEN_COUNTS.read_text(encoding="utf-8"))


def cascade_sweep(rows: list[dict], criteria: dict) -> tuple[list[str], list[dict]]:
    counts = token_counts()
    n = len(rows)
    claude_all = sum(claude_cost_usd(counts[row_key(r)]) for r in rows)
    jev_cost = sum(r["hybrid"]["cost_usd"] for r in rows)
    lines = [
        "Escalated answers go to Claude. Two things are bounds, not measurements: (1) the "
        "cascade's overall agreement assumes a Claude re-run returns its published verdict (an "
        "upper bound; "
        "Claude's self-agreement was only measured on the 23 disagreements, see section 2), "
        "(2) Claude's cost uses exactly counted input tokens plus "
        + (
            f"the {CLAUDE_OUTPUT_TOKENS:.0f} output tokens per call measured on the 23 re-run "
            "calls."
            if CLAUDE_OUTPUT_MEASURED
            else f"an ASSUMED {CLAUDE_OUTPUT_TOKENS:.0f} output tokens per call."
        ),
        "",
        "| uncertainty band | escalated | agreement on the confident cases | cascade agreement "
        "(upper bound) | est. cost per 1,000 answers |",
        "|---|---:|---:|---:|---:|",
    ]
    sweep = []
    for band in BANDS:
        redecide(rows, criteria, band)
        conf = [r for r in rows if not r["band_uncertain"]]
        esc = [r for r in rows if r["band_uncertain"]]
        pairs = [(r["judge_passed"], r["band_passed"]) for r in conf]
        upper = (sum(a == b for a, b in pairs) + len(esc)) / n
        esc_cost = sum(claude_cost_usd(counts[row_key(r)]) for r in esc)
        entry = {
            "band": band,
            "escalated": len(esc) / n,
            "agree_conf": agreement(pairs),
            "upper": upper,
            "cost_per_1000": (jev_cost + esc_cost) / n * 1000,
        }
        sweep.append(entry)
        tag = " (never escalate)" if band[0] == band[1] else ""
        lines.append(
            f"| {band[0]:.2f} to {band[1]:.2f}{tag} | {len(esc)}/{n} ({len(esc) / n * 100:.1f}%) "
            f"| {fmt(entry['agree_conf'], True)} | {fmt(upper, True)} "
            f"| ${entry['cost_per_1000']:.2f} |"
        )
    lines += [
        "",
        f"Claude judging all {n} answers (same assumptions): "
        f"${claude_all / n * 1000:.2f} per 1,000.",
        "",
    ]
    redecide(rows, criteria, DEFAULT_BAND)
    return lines, sweep


def cascade_svg(sweep: list[dict]) -> str:
    """Agreement on the confident cases against cost, one point per band (no plotting library
    is installed and none was approved, so this is drawn by hand)."""
    w, h, m = 520, 320, 50
    xs = [s["cost_per_1000"] for s in sweep]
    ys = [s["agree_conf"] or 0 for s in sweep]
    x0, x1 = 0.0, max(xs) * 1.15
    y0, y1 = min(ys + [0.8]) - 0.02, 1.0

    def px(x: float) -> float:
        return m + (x - x0) / (x1 - x0) * (w - 2 * m)

    def py(y: float) -> float:
        return h - m - (y - y0) / (y1 - y0) * (h - 2 * m)

    pts = " ".join(f"{px(x):.1f},{py(y):.1f}" for x, y in zip(xs, ys, strict=True))
    dots = "".join(
        f'<circle cx="{px(x):.1f}" cy="{py(y):.1f}" r="4" fill="#2a6f97"/>'
        f'<text x="{px(x) + 7:.1f}" y="{py(y) - 6:.1f}" font-size="10">'
        f"{s['band'][0]:.2f}-{s['band'][1]:.2f}</text>"
        for s, x, y in zip(sweep, xs, ys, strict=True)
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        'font-family="sans-serif">'
        f'<rect width="{w}" height="{h}" fill="white"/>'
        f'<line x1="{m}" y1="{h - m}" x2="{w - m}" y2="{h - m}" stroke="#444"/>'
        f'<line x1="{m}" y1="{m}" x2="{m}" y2="{h - m}" stroke="#444"/>'
        f'<polyline points="{pts}" fill="none" stroke="#2a6f97" stroke-width="1.5"/>{dots}'
        f'<text x="{w / 2}" y="{h - 12}" font-size="11" text-anchor="middle">'
        "estimated cost per 1,000 answers (USD)</text>"
        f'<text x="14" y="{h / 2}" font-size="11" text-anchor="middle" '
        f'transform="rotate(-90 14 {h / 2})">agreement on confident cases</text>'
        f'<text x="{m}" y="{m - 12}" font-size="12" font-weight="bold">'
        "Cascade: agreement against cost (label = uncertainty band)</text></svg>"
    )


# ---------------------------------------------------------------- re-scored Project 1 pass rates


def paraphrase_passes(r: dict, judge_ok: bool) -> bool:
    """ParaphraseResult.passed: judge AND numeric (if it gates) AND clarification (if any)."""
    checks = [judge_ok]
    if r["numeric_passed"] is not None and r["numeric_gates"]:
        checks.append(r["numeric_passed"])
    if r["clarification_passed"] is not None:
        checks.append(r["clarification_passed"])
    return all(checks)


def consistency_ok(run: str) -> dict[str, bool]:
    from shared.settings import REPO_ROOT

    out = {}
    with (REPO_ROOT / "runs" / run / "scores.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if row["paraphrase_index"] == "consistency" and row["passed"] != "":
                out[row["question_id"]] = row["passed"] == "True"
    return out


def rescored(rows: list[dict]) -> list[str]:
    band_name = f"{DEFAULT_BAND[0]:.1f}-{DEFAULT_BAND[1]:.1f}"
    variants = {
        "Claude (published)": lambda r: r["judge_passed"],
        "hybrid v1": lambda r: r["hybrid"]["passed"],
        f"cascade {band_name} (escalated = published)": lambda r: (
            r["judge_passed"] if r["band_uncertain"] else r["band_passed"]
        ),
    }
    # Validation: the published-verdict variant must reproduce the stored overall verdicts.
    for r in rows:
        assert paraphrase_passes(r, r["judge_passed"]) == r["overall_passed"], r["question_id"]

    runs = sorted({r["run"] for r in rows})
    cats = ["straightforward", "definition", "trap", "ambiguous", "insight"]
    category_of = {r["question_id"]: r["category"] for r in rows}
    results: dict[str, dict[str, dict]] = {}
    for vname, fn in variants.items():
        results[vname] = {}
        for run in runs:
            rr = [r for r in rows if r["run"] == run]
            cons = consistency_ok(run)
            q_pass: dict[str, bool] = {}
            for qid in sorted({r["question_id"] for r in rr}):
                ps = [paraphrase_passes(r, fn(r)) for r in rr if r["question_id"] == qid]
                q_pass[qid] = all(ps) and cons.get(qid, True)
            cat = {
                c: (
                    sum(v for q, v in q_pass.items() if category_of[q] == c),
                    sum(1 for q in q_pass if category_of[q] == c),
                )
                for c in cats
            }
            results[vname][run] = {"q": q_pass, "cat": cat}
    lines = [
        "Question-level pass = every paraphrase passes (judge, numeric gate, clarification) "
        "and the consistency check passes, exactly as `QuestionResult.passed`. The Claude row "
        "reproduces the published Project 1 numbers (verified by assertion on every answer).",
        "",
        "| judge | " + " | ".join(r[9:] for r in runs) + " | ranking |",
        "|---|" + "---:|" * len(runs) + "---|",
    ]
    rankings = {}
    for vname in variants:
        counts = {run: sum(results[vname][run]["q"].values()) for run in runs}
        order = sorted(runs, key=lambda x: -counts[x])
        rankings[vname] = [o[9:] for o in order]
        cells = " | ".join(f"{counts[r]}/20" for r in runs)
        lines.append(f"| {vname} | {cells} | {' > '.join(rankings[vname])} |")
    same = len({tuple(v) for v in rankings.values()}) == 1
    verdict = "unchanged" if same else "CHANGED"
    lines += ["", f"Ranking of the three runs is **{verdict}** across judges.", ""]
    lines += ["By category (questions passing / questions):", ""]
    lines += ["| judge | run | " + " | ".join(cats) + " |", "|---|---|" + "---:|" * len(cats)]
    for vname in variants:
        for run in runs:
            c = results[vname][run]["cat"]
            cells = " | ".join(f"{c[k][0]}/{c[k][1]}" for k in cats)
            lines.append(f"| {vname} | {run[9:]} | {cells} |")
    return lines + [""]


def claude_rerun_section(rows: list[dict]) -> list[str]:
    if not _rj:
        return ["_Not measured: the paid Claude re-judge was not run._", ""]
    key = {(r["run"], r["question_id"], r["paraphrase_index"]): r for r in rows}
    n = len(_rj)
    same = flips = agree_hybrid = 0
    flipped = []
    for r in _rj:
        k = (r["run"], r["question_id"], r["paraphrase_index"])
        base = key[k]
        same += r["passed"] == base["judge_passed"]
        agree_hybrid += r["passed"] == base["hybrid"]["passed"]
        if r["passed"] != base["judge_passed"]:
            flips += 1
            flipped.append(f"{k[1]} p{k[2]} ({k[0][9:25]})")
    cost = sum(r["cost_usd"] for r in _rj)
    out = [r["output_tokens"] for r in _rj]
    lat = [r["latency_ms"] for r in _rj]
    return [
        f"Claude (`claude-opus-5`, same prompt and inputs, cache bypassed) was re-run on the {n} "
        "test answers where the hybrid and the published verdict disagree. This is **not** a "
        "ceiling: these are the hardest answers, not a random sample, and only 23 of 180 were "
        "re-run.",
        "",
        "| | |",
        "|---|---:|",
        f"| re-run verdict equals Claude's published verdict | {same}/{n} |",
        f"| verdicts that flipped | {flips}: {', '.join(flipped) or 'none'} |",
        f"| re-run verdict equals the hybrid's | {agree_hybrid}/{n} |",
        f"| measured cost | ${cost:.4f} |",
        f"| measured output tokens per call (mean / max) | "
        f"{statistics.mean(out):.0f} / {max(out)} |",
        f"| measured latency per call, 4 parallel workers (p50 / max, ms) | "
        f"{statistics.median(lat):.0f} / {max(lat):.0f} |",
        "",
        "Claude repeats itself on most of the disagreements, so they are systematic (the code "
        "checks and Claude read the rubric differently), not Claude noise. Both flips moved to the "
        "hybrid's side. Who is right in the 21 stable cases needs a human.",
        "",
    ]


# ---------------------------------------------------------------- J-5 robustness


def _load(path: Path) -> list[dict] | None:
    if not path.exists():
        return None
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _by_key(rows: list[dict]) -> dict[tuple, dict]:
    return {(r["run"], r["question_id"], r["paraphrase_index"]): r for r in rows}


def determinism_section(model: str, version: str) -> list[str]:
    runs = {"original": _load(result_path(version, model))}
    for tag in ("rerun1", "rerun2"):
        runs[tag] = _load(result_path(version, model, tag))
    if any(v is None for v in runs.values()):
        return ["_Not run: needs `run.py judge --rerun-tag rerun1` and `rerun2`._", ""]
    idx = {k: _by_key(v) for k, v in runs.items()}  # type: ignore[arg-type]
    names = list(runs)
    lines = [
        "The same 180 answers judged three times (the original run and two re-runs with the Jev "
        "cache bypassed). Only answers that make a Jev request can differ.",
        "",
        "| pair | verdicts that flip | uncertain-flag flips | probabilities compared "
        "| changed at all | changed by more than 0.05 | largest change |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    flipped_examples: list[str] = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = idx[names[i]], idx[names[j]]
            flips = unc = n = changed = big = 0
            largest = 0.0
            for k, ra in a.items():
                rb = b[k]
                if not ra["jev_called"]:
                    continue
                if ra["passed"] != rb["passed"]:
                    flips += 1
                    flipped_examples.append(f"{k[1]} p{k[2]} ({names[i]} vs {names[j]})")
                unc += ra["uncertain"] != rb["uncertain"]
                for cid, p in ra["all_probs"].items():
                    d = abs(p - rb["all_probs"][cid])
                    n += 1
                    changed += d > 1e-9
                    big += d > 0.05 + 1e-9
                    largest = max(largest, d)
            lines.append(
                f"| {names[i]} vs {names[j]} | {flips} | {unc} | {n} | {changed} "
                f"({changed / n * 100:.1f}%) | {big} | {largest:.2f} |"
            )
    if flipped_examples:
        lines += ["", "Verdicts that flipped: " + "; ".join(sorted(set(flipped_examples))) + "."]
    return lines + [""]


def ablation_section(rows: list[dict], model: str) -> list[str]:
    abl = _load(OUT_DIR / f"ablation_{model}.jsonl")
    if abl is None:
        return ["_Not run: needs `ablation.py run`._", ""]
    ab = _by_key(abl)
    qids = sorted({k[1] for k in ab})
    sub = [r for r in rows if (r["run"], r["question_id"], r["paraphrase_index"]) in ab]
    lines = [
        f"Numeric questions ({', '.join(qids)}): the code check for the number is replaced by a "
        "Jev statement asking it to compare numbers. Same rule, same other criteria.",
        "",
        "| | n | agreement with Claude | kappa |",
        "|---|---:|---:|---:|",
    ]
    for label, subset in (
        ("all answers", sub),
        ("non-trivial only", [r for r in sub if not r["trivial"]]),
    ):
        for name, fn in (
            ("hybrid (code checks the number)", lambda r: r["hybrid"]["passed"]),
            (
                "ablation (Jev checks the number)",
                lambda r: ab[(r["run"], r["question_id"], r["paraphrase_index"])]["passed"],
            ),
        ):
            pairs = [(r["judge_passed"], fn(r)) for r in subset]
            lines.append(
                f"| {name}, {label} | {len(pairs)} | {fmt(agreement(pairs), True)} "
                f"| {fmt(cohens_kappa(pairs))} |"
            )
    lines += [
        "",
        "How often Jev's verdict on the number itself matches the code check's verdict "
        "(non-trivial answers, each replaced criterion):",
        "",
        "| question | criterion | n | Jev matches the code check | Jev says yes where code says no "
        "| Jev says no where code says yes |",
        "|---|---|---:|---:|---:|---:|",
    ]
    code_ids = {
        "Q01": ["within_tolerance"],
        "Q02": ["within_tolerance"],
        "Q05": ["values_match"],
        "Q06": ["matched_gross", "matched_net"],
        "Q07": ["within_tolerance"],
        "Q08": ["within_tolerance"],
        "Q09": ["within_tolerance"],
        "Q14": ["within_tolerance"],
    }
    tot = match_tot = 0
    for qid in qids:
        for cid in code_ids[qid]:
            n = match = yes_no = no_yes = 0
            for r in sub:
                k = (r["run"], r["question_id"], r["paraphrase_index"])
                if r["question_id"] != qid or r["trivial"]:
                    continue
                code_v = r["hybrid"]["values"][cid]
                jev_v = ab[k]["values"][cid]
                n += 1
                match += code_v == jev_v
                yes_no += jev_v and not code_v
                no_yes += code_v and not jev_v
            tot += n
            match_tot += match
            lines.append(f"| {qid} | {cid} | {n} | {match}/{n} | {yes_no} | {no_yes} |")
    lines += [
        "",
        f"Overall: Jev matched the code check on {match_tot}/{tot} number comparisons.",
        "",
    ]
    return lines


def second_model_section(rows: list[dict], model: str, version: str) -> list[str]:
    other = "jev-1.14.0"
    second = _load(result_path(version, other))
    if second is None:
        return [f"_Not run: needs `run.py judge --model {other}`._", ""]
    sec = _by_key(second)
    lines = [
        f"Hybrid v1 with `{other}` (released 2026-10-14), same criteria, same 180 answers. A "
        f"sensitivity check, reported separately; `{model}` stays the headline.",
        "",
        "| | agreement with Claude | kappa | verdicts that differ from " + model + " |",
        "|---|---:|---:|---:|",
    ]
    for name, fn in (
        (model, lambda r: r["hybrid"]["passed"]),
        (other, lambda r: sec[(r["run"], r["question_id"], r["paraphrase_index"])]["passed"]),
    ):
        pairs = [(r["judge_passed"], fn(r)) for r in rows]
        differ = sum(
            r["hybrid"]["passed"]
            != sec[(r["run"], r["question_id"], r["paraphrase_index"])]["passed"]
            for r in rows
        )
        lines.append(
            f"| {name} | {fmt(agreement(pairs), True)} | {fmt(cohens_kappa(pairs))} "
            f"| {differ if name == other else '-'} |"
        )
    esc = sum(r["uncertain"] for r in second)
    lines += ["", f"Answers flagged uncertain (band 0.2-0.8): {esc} with {other}.", ""]
    return lines


# ---------------------------------------------------------------- command


@app.command()
def report(model: str = JEV_MODEL, version: str = "v1") -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if version == "v1" and not crit.hash_matches(
        CRITERIA_DIR / "v1.yaml", CRITERIA_DIR / "v1.sha256"
    ):
        raise SystemExit("criteria/v1.yaml does not match criteria/v1.sha256: refusing to report")
    path = result_path(version, model)
    if not path.exists():
        raise SystemExit(f"{path.name} missing: run `run.py judge` first")
    hybrid = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    rows = join(load_dataset("test"), hybrid)
    criteria = crit.load_criteria(CRITERIA_DIR / f"{version}.yaml")
    redecide(rows, criteria, DEFAULT_BAND)
    for r in rows:  # stored verdicts must equal a fresh re-decision at the default band
        assert r["band_passed"] == r["hybrid"]["passed"], (r["question_id"], r["run"])
    sweep_lines, sweep = cascade_sweep(rows, criteria)
    (OUT_DIR / "cascade.svg").write_text(cascade_svg(sweep), encoding="utf-8")
    rescored_lines = rescored(rows)
    counts = token_counts()
    redecide(rows, criteria, DEFAULT_BAND)
    jev_lat = [r["hybrid"]["latency_ms"] for r in rows if r["hybrid"]["jev_called"]]
    impact_lines = impact.impact_lines(
        jev_cost_per_answer=sum(r["hybrid"]["cost_usd"] for r in rows) / len(rows),
        claude_input_tokens_mean=sum(counts[row_key(r)] for r in rows) / len(rows),
        escalation=sum(r["band_uncertain"] for r in rows) / len(rows),
        band=DEFAULT_BAND,
        jev_latency_p50_ms=statistics.median(jev_lat),
        claude_output_tokens=CLAUDE_OUTPUT_TOKENS,
        output_measured=CLAUDE_OUTPUT_MEASURED,
        claude_latency_p50_ms=CLAUDE_LATENCY_P50_MS,
    )

    out: list[str] = [
        f"# Experiment J1 report (criteria {version}, {model})",
        "",
        f"Criteria hash verified: `{crit.criteria_hash(CRITERIA_DIR / 'v1.yaml')[:16]}...`. "
        "Reference = the published Claude verdict (`judge_passed`) on the 180 test answers.",
        "",
        "> **Scope:** the full paid Claude re-judge (180 answers, about $7.70) was NOT run "
        "(decision 2026-10-27). Claude was re-run only on the 23 answers where the hybrid and the "
        "published verdict disagree ($0.36). So there is no full self-agreement ceiling; Claude's "
        "output tokens and latency come from those 23 calls. Everything that depends on them is "
        "labelled.",
        "",
        "## 1. Agreement with the published Claude verdicts",
        "",
        *headline(rows),
        *agreement_table(rows, "By category (all answers)", lambda r: [r["category"]]),
        *agreement_table(
            rows, "By planted problem (all answers)", lambda r: r["planted_problems"] or ["none"]
        ),
        *agreement_table(rows, "By run (all answers)", lambda r: [r["run"]]),
        *agreement_table(
            [r for r in rows if not r["trivial"]],
            "By question (non-trivial answers)",
            lambda r: [r["question_id"]],
        ),
        "## 2. Ceiling (Claude agreeing with itself)",
        "",
        *claude_rerun_section(rows),
        "## 3. Disagreements",
        "",
        *disagreements(rows),
        "## 4. Cascade sweep",
        "",
        *sweep_lines,
        "Chart: `runs/jev_judge/cascade.svg`.",
        "",
        "## 5. Re-scored Project 1 pass rates",
        "",
        *rescored_lines,
        "## 6. Cost and latency (Jev hybrid)",
        "",
        *cost_latency(rows),
        "## 7. Impact model",
        "",
        *impact_lines,
        "## 8. Determinism at scale",
        "",
        *determinism_section(model, version),
        "## 9. Ablation: Jev asked to compare numbers",
        "",
        *ablation_section(rows, model),
        "## 10. Criteria v2",
        "",
        "_Skipped._ The dev split has only 26 usable non-trivial answers (63 usable in total, 37 "
        "of them trivial), below the plan's threshold of about 40, so a v2 tuned on dev would "
        "mostly fit noise. v1 stays the only criteria version reported.",
        "",
        "## 11. Second model (sensitivity)",
        "",
        *second_model_section(rows, model, version),
    ]
    target = OUT_DIR / "REPORT.md"
    target.write_text("\n".join(out), encoding="utf-8")
    print("\n".join(sweep_lines))
    print("\n".join(rescored_lines))
    print(f"full report: {target}")


if __name__ == "__main__":
    app()

"""Impact model (DEV_PLAN_JEV_JUDGE section 7.3, item 7): turns measured cost and agreement
into money saved per benchmark run, per year of continuous evaluation, and in production.

What is measured here: Jev's tokens, cost and latency (the full real run); Claude's INPUT tokens
(counted exactly with Anthropic's token-counting endpoint for all 180 answers); and, from the
partial Claude re-run on the 23 disagreement answers, Claude's output tokens and latency per
call. What is NOT measured: Claude's self-agreement over all answers, because the full paid
re-judge was not run. The 23-call sample is the hardest answers, not a random sample.

All volume assumptions are parameters below and are printed in the table.
"""

from __future__ import annotations

# ---- volume assumptions (printed in the report, never hidden) ---------------------------
ANSWERS_PER_RUN = 60  # one benchmark run: 20 questions x 3 paraphrases
RUNS_PER_YEAR = 220  # continuous evaluation: one full run per working day
PRODUCTION_ANSWERS_PER_DAY = 2_000
PRODUCTION_DAYS_PER_YEAR = 365
# ---- Claude side ------------------------------------------------------------------------
CLAUDE_PRICE_IN_PER_M = 5.0  # USD, config/settings.yaml
CLAUDE_PRICE_OUT_PER_M = 25.0
MAX_OUTPUT_TOKENS = 1024  # the judge's max_tokens: the worst case
# A real production judge would not carry the benchmark's large truth JSON, so its input
# would be smaller. Sensitivity case only, NOT a measurement.
SMALL_INPUT_TOKENS_ASSUMED = 1_500
# No exchange rate was provided, so costs are in USD and not converted to EUR.


def per_answer_costs(
    jev_cost_per_answer: float, claude_input_tokens: float, output_tokens: float, escalation: float
) -> tuple[float, float]:
    """(Claude-only cost, cascade cost) per answer. In the cascade every answer goes through
    Jev, and a share `escalation` is also judged by Claude."""
    claude = (
        claude_input_tokens * CLAUDE_PRICE_IN_PER_M / 1e6
        + output_tokens * CLAUDE_PRICE_OUT_PER_M / 1e6
    )
    return claude, jev_cost_per_answer + escalation * claude


def saving_pct(claude_only: float, cascade: float) -> float:
    return (1 - cascade / claude_only) * 100


def impact_lines(
    jev_cost_per_answer: float,
    claude_input_tokens_mean: float,
    escalation: float,
    band: tuple[float, float],
    jev_latency_p50_ms: float,
    claude_output_tokens: float = 400.0,
    output_measured: bool = False,
    claude_latency_p50_ms: float | None = None,
) -> list[str]:
    scenarios = [
        ("One benchmark run", ANSWERS_PER_RUN, f"{ANSWERS_PER_RUN} answers"),
        (
            "Continuous evaluation, one year",
            ANSWERS_PER_RUN * RUNS_PER_YEAR,
            f"{RUNS_PER_YEAR} runs x {ANSWERS_PER_RUN} answers",
        ),
        (
            "Production monitoring, one year",
            PRODUCTION_ANSWERS_PER_DAY * PRODUCTION_DAYS_PER_YEAR,
            f"{PRODUCTION_ANSWERS_PER_DAY:,} answers/day x {PRODUCTION_DAYS_PER_YEAR} days, "
            "every answer graded",
        ),
    ]
    mid = round(claude_output_tokens)
    cases = [
        (0, "none (floor)"),
        (mid, "measured mean" if output_measured else "assumed"),
        (MAX_OUTPUT_TOKENS, "max_tokens (worst case)"),
    ]
    out_note = (
        f"Claude output tokens: mean {claude_output_tokens:.0f} per call, **measured on the 23 "
        "re-run calls**"
        if output_measured
        else f"Claude output tokens: an ASSUMED {claude_output_tokens:.0f} per call"
    )
    lines = [
        f"Setting used for illustration: uncertainty band {band[0]:.2f}-{band[1]:.2f}, "
        f"escalating {escalation * 100:.1f}% of answers to Claude. **The plan's rule for the "
        "recommended setting (within 2 points of Claude's self-agreement) cannot be applied: "
        "self-agreement was measured only on the 23 disagreements, not on all answers.** This "
        "band is therefore an illustration, not a recommendation.",
        "",
        f"Measured: Jev cost {jev_cost_per_answer * 1e6:.1f} micro-USD per answer (all 180 test "
        "answers, including those needing no Jev call); Claude input "
        f"{claude_input_tokens_mean:,.0f} tokens per answer (counted). {out_note}.",
        "",
        "| scenario | volume | Claude output tokens | Claude only (USD) "
        "| Jev + escalation (USD) | saving |",
        "|---|---|---|---:|---:|---:|",
    ]
    for name, n, vol in scenarios:
        for out_tok, label in cases:
            claude, casc = per_answer_costs(
                jev_cost_per_answer, claude_input_tokens_mean, out_tok, escalation
            )
            lines.append(
                f"| {name} | {vol} | {out_tok:,} ({label}) | ${claude * n:,.2f} | ${casc * n:,.2f} "
                f"| {saving_pct(claude, casc):.1f}% (${(claude - casc) * n:,.2f}) |"
            )
    claude, casc = per_answer_costs(
        jev_cost_per_answer, SMALL_INPUT_TOKENS_ASSUMED, claude_output_tokens, escalation
    )
    lines += [
        "",
        "Sensitivity (assumption, not measured): if a production Claude judge needed only "
        f"{SMALL_INPUT_TOKENS_ASSUMED:,} input tokens per answer (no large truth JSON), the "
        f"saving would be {saving_pct(claude, casc):.1f}% instead.",
        "",
    ]
    jev_s = ANSWERS_PER_RUN * jev_latency_p50_ms / 1000
    if claude_latency_p50_ms is None:
        lines += [
            f"Judge time per benchmark run: Jev median {jev_latency_p50_ms:.0f} ms per request "
            f"(measured), about {jev_s:.0f} s for {ANSWERS_PER_RUN} answers sequentially. Claude "
            "latency was not measured, so no time saving is claimed.",
            "",
        ]
    else:
        claude_s = ANSWERS_PER_RUN * claude_latency_p50_ms / 1000
        casc_s = jev_s + escalation * ANSWERS_PER_RUN * claude_latency_p50_ms / 1000
        lines += [
            f"Judge time per benchmark run, {ANSWERS_PER_RUN} answers judged one after another: "
            f"Claude only about {claude_s:.0f} s (median {claude_latency_p50_ms / 1000:.1f} s per "
            f"call), Jev plus escalation about {casc_s:.0f} s (Jev median "
            f"{jev_latency_p50_ms:.0f} ms) , a {(1 - casc_s / claude_s) * 100:.0f}% reduction. "
            "Claude's latency is measured on only the 23 hardest answers, so treat it as a "
            "rough guide.",
            "",
        ]
    lines += [
        "Break-even on escalation (saving as the share escalated to Claude rises; same Claude "
        "output tokens as above):",
        "",
        "| share escalated | saving vs Claude only |",
        "|---:|---:|",
    ]
    for share in (0.05, 0.10, 0.20, 0.30, 0.50, 0.80):
        c, k = per_answer_costs(
            jev_cost_per_answer, claude_input_tokens_mean, claude_output_tokens, share
        )
        lines.append(f"| {share * 100:.0f}% | {saving_pct(c, k):.1f}% |")
    return lines + [""]

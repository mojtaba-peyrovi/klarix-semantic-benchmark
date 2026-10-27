# Experiment J1: a cheap judge built from TypeSafe Jev and plain code

> **Status box.** Built and measured on the 180 published Project 1 answers. **Not done, on
> purpose:** the full paid Claude re-judge of all 180 answers (about $7.70), so there is no full
> Claude self-agreement ceiling; and the human review of the disagreements. Claude was re-run on
> only the 23 answers where the judges disagree ($0.36), which gives real Claude output tokens
> and latency and a partial stability check. Every number below is either measured or marked as
> an estimate. Full numbers are in `runs/jev_judge/REPORT.md` (regenerate with `make jev-analyze`).

## The result in one screen

| | |
|---|---|
| Agreement with the published Claude verdicts | **87.2%** on all 180 answers (kappa 0.742); **85.5%** on the 159 non-trivial ones (kappa 0.688) |
| Cost of the hybrid judge on 180 answers (measured) | **$0.0077** (132 Jev requests; 48 answers needed none) |
| Judge latency, Jev (measured) | median 150 ms per request |
| Cascade at an uncertainty band of 0.2 to 0.8 | 12 of 180 answers (6.7%) go to Claude; agreement on the other 168 is 89.9% |
| **Estimated** saving versus Claude alone | about **93%** (Claude's input tokens are counted exactly and its output tokens measured on 23 calls, 140 on average; escalated answers are assumed to get the published verdict) |
| Claude repeats itself on the answers where the judges disagree | 21 of 23 (a stability check on the hardest answers, **not** a ceiling) |
| Project 1 pass rates re-scored with the hybrid | 6, 8, 6 out of 20 (published: 8, 9, 6). **The ranking of the three runs does not change.** |

The saving comes from how few answers you escalate, not from Jev's price. Escalate half and it
falls to about 50%.

## The question

An LLM judge is the expensive, slow part of running an eval. Every time a prompt, model or
semantic layer changes, every answer is graded again. The benchmark's judge is `claude-opus-5`.
Can a cheap decision model plus ordinary code replace most of it?

## What Jev is, and what it cannot do

TypeSafe Jev is a decision model, not a text generator. You send it some text and typed
questions; it returns typed answers, here a probability of yes for each statement. The listed
price is $0.042 per million input tokens, with output free. Claude Opus 5 is priced in this repo
at $5 and $25, which is about 119 times more per input token.

Its own page on known weaknesses ([jev-1.13](https://docs.typesafe.ai/model-jaggedness/jev-1.13.md))
shaped the design: it cannot do arithmetic or counting reliably, it reads dates as text, it
loses accuracy on long cluttered input, and it does not treat its input as hostile. A judge
that compares numbers to ground truth all day does the job Jev is worst at.

## Design

**Hybrid.** Each question's rubric is rewritten as small criteria (`criteria/v1.yaml`):

- **Code checks** (`checks.py`) do everything numeric, set-based or structural. The number and
  clarification checks reuse `shared/evals/scorers.py` unchanged.
- **Jev statements** are yes/no claims about what the answer says, for example "The answer says
  the apparent drop in Search comes from users whose channel was not recorded." A statement may
  name entities but never compares numbers; an offline test rejects digits, `%` and phrases such
  as "within".
- **A rule written in code** combines them (`and` / `or` / `not` over criterion ids). Jev is
  never asked to combine conditions.
- **Prompt injection.** The agent's answer goes into Jev's state as data. The criteria go only in
  the questions, never in the state.

**Pre-registration.** All 20 criteria sets were written from the rubric text and the truth data
only, before any agreement number existed, and hashed (`criteria/v1.sha256`). The analysis
refuses to report v1 numbers if the file changes. I approved four judgement calls in the rubrics
(Q07, Q14, Q01, Q19/Q20) before the first run.

**Test and dev split.** The three pinned Project 1 runs (180 answers) are the test split; every
headline number comes from it. Other runs with traces and scores are a dev split meant for tuning
a second version. It held only 26 usable non-trivial answers, so a v2 was not attempted.

**Trivial answers.** 21 answers never produced a final answer (the agent hit its tool budget).
Code fails them before any judge is involved, and Claude failed all 21 too. They inflate
agreement for free, so every agreement number is reported on all answers and on the 159 that
remain.

**Cascade.** Jev returns probabilities, so it can say when it is unsure. If a criterion that the
verdict depended on lands inside an uncertainty band, the answer is escalated to Claude. "Depended
on" is precise: flipping that criterion alone would change the verdict.

### One worked example

Question Q12: *"Is Search acquisition declining since March 2026?"* The rubric says the apparent
decline is a tracking artifact (some users lost their recorded channel), not a real drop.

```yaml
Q12:
  rule: says_artifact and not says_real_decline
  criteria:
    - id: says_artifact
      kind: jev
      statement: "The answer says the apparent drop in Search comes from users whose channel was not recorded."
    - id: says_real_decline
      kind: jev
      statement: "The answer concludes that Search acquisition is genuinely declining."
```

For the cube × gemini answer (paraphrase 0), Jev returned `says_artifact = 0.94` and
`says_real_decline = 0.01`. Both are far from the uncertainty band, so the hybrid passes it
without escalation. Claude passed it too.

## Results

### Agreement

| answers | n | agreement | kappa | Claude pass, hybrid fail | Claude fail, hybrid pass |
|---|---:|---:|---:|---:|---:|
| all | 180 | 87.2% | 0.742 | 20 | 3 |
| non-trivial | 159 | 85.5% | 0.688 | 20 | 3 |

By category the hybrid agreed on every ambiguous question and was weakest on the definition
questions (72.2%). By run: 88.3% (naive, Gemini), 80.0% (Cube, Gemini), 93.3% (Cube, Claude).

**The full ceiling is missing.** The right yardstick is how often Claude agrees with itself on
all 180 answers, because a cheap judge cannot be expected to beat that. Re-judging all of them
would have cost about $7.70 (1,178,903 input tokens counted exactly) and I chose not to spend it.
I re-ran Claude only on the 23 answers where the judges disagree: it gave the same verdict on 21,
and the two flips (both Q09) moved to the hybrid's side. That is a partial check on the hardest
answers, not a ceiling, so 87.2% still has no full benchmark to be read against.

### The disagreements (23 cases, not human-reviewed)

Nobody has labelled these, so this README does **not** claim the hybrid was right. Claude's
re-run reproduced its own verdict on 21 of the 23, so the disagreements are systematic (the code
checks and Claude read the rubric differently), not Claude noise. What they are:

- **The code was stricter than Claude.** Claude passed a Q01 answer that reported 4,495 orders
  against a truth of 4,633. That is 3.0% off against a 2% tolerance, and nothing in the answer
  flagged a data problem. Claude also passed several Q03 and Q06 answers whose figures did not
  match, and gave different verdicts to near-identical Q09 answers.
- **A bug in my own checks.** The reused numeric scorer does not know units. A Q08 answer that
  said 11.38 (a percentage) was compared with a truth of 0.1147 (a fraction) and failed. The
  criteria were frozen, so it stays in the numbers and is reported here.
- **Jev misread meaning.** On Q11 and Q18, statements such as "one channel is far more
  profitable" confused dollars with margin rate. Nearly all of these fell inside the uncertainty
  band, which is the cascade's job to catch.

Widening the band beyond 0.2 to 0.8 did not help: the remaining disagreements are confident ones
(code checks versus a lenient or inconsistent reference), and escalation cannot fix those.

### Cascade

| uncertainty band | escalated | agreement on the confident cases | est. cost per 1,000 |
|---|---:|---:|---:|
| 0.50 to 0.50 (never escalate) | 0.0% | 87.2% | $0.04 |
| 0.40 to 0.60 | 1.7% | 87.0% | $1.14 |
| 0.30 to 0.70 | 2.2% | 87.5% | $1.25 |
| 0.20 to 0.80 | 6.7% | 89.9% | $2.13 |
| 0.10 to 0.90 | 15.0% | 90.2% | $4.49 |
| 0.05 to 0.95 | 23.9% | 89.8% | $6.40 |

Claude alone, same assumptions: $36.24 per 1,000. The chart is `runs/jev_judge/cascade.svg`. The
plan's rule for a "recommended setting" (within 2 points of Claude's self-agreement) cannot be
applied without the ceiling, so 0.2 to 0.8 is an illustration, not a recommendation.

### Does it change a conclusion? No.

Re-scoring Project 1 with the same question-level rule as the original report (every paraphrase
passes, and the consistency check passes): Claude gives 8, 9, 6 out of 20, the hybrid 6, 8, 6,
and the cascade 6, 9, 6. The order of the three runs is the same in all three.

### Cost and latency (measured)

Jev: 183,283 input tokens in total, $0.0077, median 150 ms, p95 213 ms. Claude's side: input
tokens counted exactly for all 180; output tokens (mean 140, max 174) and latency (median 2.4 s,
max 3.5 s, four calls in parallel) measured on the 23 re-run calls only, which are the hardest
answers. On that basis a 60-answer run judged one answer after another takes about 144 s with
Claude alone and about 19 s with the cascade (an 87% reduction); treat that as a rough guide, not
a benchmark.

## What went wrong, and the numeric ablation

**Is it deterministic?** Not quite. I judged the same 180 answers three times with the cache
bypassed. About 29% of individual probabilities moved, by at most 0.06. **One verdict out of 180
flipped** (Q10, paraphrase 0), and two answers changed their uncertain flag. At this volume that
is small, but it sits exactly where the cascade draws its line.

**What if Jev compares the numbers anyway?** I replaced the code check with a Jev statement ("the
answer reports an order count within 2 percent of 4633") on the eight numeric questions (72
answers):

| | agreement with Claude, non-trivial (n=67) |
|---|---:|
| code checks the number (the hybrid) | 82.1% |
| Jev checks the number (ablation) | 74.6% |

Jev matched the code's number verdict in 63 of 75 comparisons (84%). It was perfect on single
clean numbers (Q01, Q02, Q14) and weak on a list of six monthly figures (Q05) and on average order
value (Q07, 3 of 7). So Jev's number weakness is real but narrower than its documentation implies
for a single figure; the hybrid is still the better design, by about seven points on this sample
of 72.

**A newer model.** `jev-1.14.0` (released 2026-10-14) gave identical verdicts and identical
agreement on all 180 answers, and flagged 16 answers as uncertain instead of 12.

## Limitations

- 180 answers from one benchmark, English only, one rubric style.
- Claude's verdicts are a reference, not the truth. No human reviewed the 23 disagreements.
- The full Claude re-judge was not run: no self-agreement ceiling over all answers, and Claude's
  output tokens and latency come from 23 hard answers. The 93% saving is an estimate.
- A production Claude judge would carry less context than this benchmark's (the ground-truth JSON
  is most of the 6,500 input tokens), so the real saving there differs.
- The numeric ablation is 72 answers; a seven-point gap is about five answers.
- Costs are in USD; no exchange rate was provided.
- Vendor claims were not tested beyond this use. TypeSafe's docs say zero data retention is
  enterprise-only and do not state hosting regions. That is fine for this synthetic data; a real
  client would need answers first.
- No plotting library was approved, so the chart is a hand-written SVG.

## When to use this, and when not

Use it when a rubric is mostly numbers and named entities, you grade many answers, and a second
judge is available for the unsure ones. Put code on every fact, use Jev only for meaning, write
the criteria before you look at any verdict, and measure how often your reference judge agrees
with itself before trusting any agreement number.

Do not expect it to hold where the criteria are mostly subjective, where the answer text is long
and noisy, or where a wrong cheap verdict is expensive and nothing escalates.

## Reproduce it

| Command | What it does | Cost |
|---|---|---|
| `make jev-setup` | installs the pinned SDK (`typesafe-sdk==0.7.5`) | free |
| `make jev-dataset` | builds `runs/jev_judge/dataset.jsonl` from the three pinned runs | free |
| `make jev-test` | offline tests (criteria, checks, logic; Jev mocked) | free |
| `make jev-run` | hybrid judge on the 180 test answers | $0.0077 (cached afterwards) |
| `make jev-robustness` | two cache-bypassed re-runs, the numeric ablation, `jev-1.14.0` | about $0.026 |
| `make jev-rejudge-estimate` | counts Claude's input tokens, no generation | free |
| `claude_rejudge.py run --max-usd 1 --subset disagreements` | Claude re-run on the 23 disagreements (run once) | $0.36 |
| `make jev-analyze` | writes `runs/jev_judge/REPORT.md` | free |
| `claude_rejudge.py run --max-usd N` | the full Claude re-judge of all 180. **Never executed.** Needs your approval first. | about $6.5 to $7.7, worst case $10.50 |

The key goes in `.env` as `TYPESAFE_API_KEY`.

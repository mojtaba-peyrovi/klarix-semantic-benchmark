# Klarix Semantic AI Benchmark: Experiment J1, a cheap judge with TypeSafe Jev

This is the development plan for Claude Code. Save it as `jev-judge/DEV_PLAN_JEV_JUDGE.md`.

**Read these files in full before writing any code:**

1. `docs/DEV_PLAN.md`, especially section 12 (evals, judge, scorers).
2. `CLAUDE.md`: every decision and finding from Projects 1 to 3.
3. `shared/evals/judge.py`, `shared/evals/scorers.py`, `shared/evals/golden_questions.yaml`.
4. This file.
5. TypeSafe's docs, starting from `https://docs.typesafe.ai/llms.txt`. Read at least these pages: Introduction, How to build with TypeSafe, Primitives, Noul, Confidence, Models, Jev 1.13 jaggedness, Speculative fan-out, Composite scoring, Confidence-gated routing, the Python SDK pages, and the Agent skill page.

Work one milestone at a time and **stop after each one for review**. A milestone is done only when its acceptance checks pass. Tell me what you ran and what came out.

---

## 1. Context and goal

The benchmark grades every agent answer with an **LLM judge**: one fixed Claude model (`claude-opus-5`, see `shared/evals/judge.py`) reads the question, the agent's output, the question's rubric and the ground truth, and returns `{pass, reason}`. Project 1's three published runs hold **180 judged answers**: 3 runs, 20 questions, 3 paraphrases each.

**TypeSafe Jev** is a decision model, not a text generator. You send it a state and typed questions, and it returns typed answers:

- yes/no probabilities ("Noul")
- choices
- scores with confidence

Its listed price is **$0.042 per million input tokens**, with output free. The benchmark's config prices Claude Opus 5 at $5 per million input tokens plus $25 per million output tokens.

**The question this experiment answers:** can a judge built from Jev plus deterministic code agree with the Claude judge often enough to replace it, fully or for most cases, at a fraction of the cost?

It has to measure:

1. **Agreement** with the Claude judge on the 180 published verdicts.
2. **The ceiling:** how often Claude agrees with *itself* when re-run on the same answers. A cheap judge can't be expected to beat that.
3. **Who is right when they disagree,** decided by a human, me, on the disagreements.
4. **A cascade:** Jev decides the confident cases, and only uncertain ones go to Claude. What share is escalated, what agreement does that give, and what does it cost?
5. **Whether the benchmark's conclusions change** if Project 1's runs are re-scored with the cheap judge.
6. **Cost, latency and determinism,** measured, not taken from the vendor's claims.

### 1.1 The impact this experiment must quantify

The point is not "Jev agrees with Claude X%". The point is **money and time saved down the road**, so the report and README must turn agreement into those terms. The savings are a hypothesis until measured. **Never state a saving that wasn't computed from this experiment's own measured tokens, latency and agreement.**

Where the saving shows up:

1. **Every eval run.** The benchmark re-judges every answer whenever a model, prompt or semantic layer changes. The judge is a large share of each run's cost and wall-clock time.
2. **Continuous evaluation.** A team that re-runs its eval suite on every change runs it hundreds of times a year. Cost per run, multiplied by that cadence, is the real budget line.
3. **Production monitoring.** This is the biggest one. An AI analyst in production answers thousands of questions a day. With an LLM judge, teams can afford to grade only a sample. If the cheap judge holds up, they can grade **every** answer and catch a bad answer before a manager acts on it.

**The honest expectation, so the headline isn't oversold:**

- Jev-only judging may be hundreds of times cheaper than Claude per judgment.
- But the real saving comes from the **cascade**, and it's set mostly by the share of answers escalated to Claude. Escalating 20% saves about 80%, not 99%.
- The headline number is the measured cascade saving **at the setting where agreement stays close to Claude's own self-agreement** (7.3).

**Why this is hard, and why the design below exists.** According to TypeSafe's own documentation, Jev:

- can't do arithmetic or counting
- reads dates as text
- loses accuracy on long, distracting input
- leans towards the first option in a choice

The Claude judge compares numbers against truth all the time. So a Jev-only judge would be the wrong experiment. **The judge built here is a hybrid:** deterministic code does every numeric, set and structural check, and Jev answers only the semantic yes/no questions. The plan also includes one ablation that shows what happens when Jev is asked to compare numbers anyway.

**This experiment builds:**

1. A frozen **judged-answers dataset** assembled from existing runs and the judge cache.
2. **Decomposed rubrics:** each question's rubric rewritten as atomic criteria, each one either a code check or a Jev yes/no statement.
3. The **hybrid judge**, the **cascade**, the **Claude re-judge baseline** and the **analysis**.
4. A small **human adjudication** step.
5. A case-study README.

**Out of scope:**

- Replacing the judge in `shared/evals/runner.py`
- Any new agent runs
- Projects 2 and 3 (which have no agent runs to judge)
- Using Jev anywhere other than as a judge

---

## 2. Frozen: do not change these

Everything frozen in the Project 2 and Project 3 plans stays frozen, including:

- `shared/evals/judge.py`, `scorers.py`, `golden_questions.yaml` and `runner.py`
- `data/**`
- every `runs/<run>/` directory, read-only
- `runs/.judge_cache/`, read-only
- `config/runs.yaml`
- all `project*/` folders

Before you start, create a git tag `project3-final` on the current HEAD, if it doesn't exist. At the end, `git diff project3-final` must show changes only under `jev-judge/`, `tests/test_jev_judge*.py`, `Makefile`, `pyproject.toml`, the root `README.md`, `CLAUDE.md`, `.env.example` and `.gitignore`.

**Reuse, don't copy.** Import `resolve_truth_ref`, `score_numeric` and `score_clarification` from `shared/evals/scorers.py` for the code checks. If they need a small extension, write a wrapper inside `jev-judge/`. Don't edit them.

**If anything else seems to need changing, stop and ask me.**

---

## 3. Hard constraints

Everything in DEV_PLAN section 2 still applies:

- no agent frameworks
- deterministic outputs
- Python 3.12, `uv`, `ruff`, `pytest`, pydantic v2
- secrets only in `.env`
- small, readable modules
- Windows-first, with UTF-8 stdout for any script that prints LLM text

New for this experiment:

- **Dependency.** The official TypeSafe Python SDK is approved. Find its package name, the environment variable for the API key, and the current model IDs **from the docs, not from memory**. Pin the version exactly, add it as a `jev` dependency group, and record the versions and the date checked in CLAUDE.md. Add the key to `.env.example`. Anything else needs my approval first.
- **Model.** Pin an exact model ID, e.g. `jev-1.13.0`, never an alias like `jev-latest`, so results can be reproduced. A second model can only be run as a separately reported sensitivity check (milestone J-5).
- **Jev never compares numbers, counts or orders dates.** Every criterion that needs that is a code check.
  - A Jev statement may *name* specific entities taken from truth, e.g. "The answer names Search as the top channel".
  - It may never ask whether a number is close to, above or below another number.
  - An offline test enforces this as a rule that is reviewed per criterion (6.3).
- **Pre-registration.** Criteria v1 are written from the rubric text and the truth data **only**. While writing them, don't open `scores.csv` verdicts or `judge_reason` text. Commit and hash them **before** the first agreement number is computed. Any later revision is v2, tuned only on the dev split (5.2), and is reported separately from v1. This is the main thing that keeps the result honest.
- **Spending.**
  - Every Jev call goes through a local cache keyed by a hash of (model, state, questions), the same idea as the Claude judge cache.
  - Before any paid Claude call (the re-judge baseline), estimate the cost with Anthropic's free token-counting endpoint and **stop for my approval**.
  - The budget for the whole experiment is about **$10**, almost all of it the Claude baseline. Jev's cost should be cents.
- **Prompt injection.** Agent answers are LLM output, and TypeSafe's docs say Jev doesn't treat the state as hostile. Put the answer in the state as data, and put the criteria only in the questions. Never put criteria inside the state.

---

## 4. Repository layout (new files only)

```text
jev-judge/
├── README.md                     # case study (J-6)
├── DEV_PLAN_JEV_JUDGE.md         # this file
├── build_dataset.py              # joins traces + scores + rubric + truth -> runs/jev_judge/dataset.jsonl
├── criteria/
│   ├── v1.yaml                   # pre-registered, frozen at J-2
│   └── v2.yaml                   # optional, J-5, tuned on dev only
├── checks.py                     # deterministic code checks (wraps shared scorers)
├── jev_client.py                 # thin cached wrapper around the TypeSafe SDK
├── hybrid_judge.py               # criteria -> code checks + one Jev request -> verdict + uncertainty
├── claude_rejudge.py             # re-runs the existing Claude judge with the cache bypassed (J-3, approved spend only)
├── adjudicate.py                 # writes the human-review CSV, reads my labels back
├── analyze.py                    # agreement, kappa, cascade sweep, re-scored pass rates -> REPORT.md
├── impact.py                     # measured cost/latency/agreement -> savings per run, per year, in production
└── run.py                        # CLI entry point
runs/jev_judge/                   # gitignored (under runs/): dataset, Jev cache, outputs, REPORT.md
tests/
├── test_jev_judge_criteria.py    # criteria file validation (offline)
├── test_jev_judge_checks.py      # code checks (offline)
└── test_jev_judge_logic.py       # composition, uncertainty, cascade math (offline, Jev mocked)
```

`jev-judge/` has a hyphen, so it isn't a Python package. Load modules by file path, as in the other projects.

---

## 5. Milestone J-1: Spike and dataset inventory (stop and report)

### 5.1 Spike (toy data, a few cents)

Answer each question with evidence, then stop.

1. **Setup.** The SDK installs into the `uv` environment without downgrading anything, and the API key works. Report the exact package, version and model IDs.
2. **Fan-out.** One request with one state and **10 yes/no questions** returns 10 typed answers. Record:
   - the response shape
   - where token usage is reported, so cost per call can be computed from the real response
   - latency
3. **Determinism.** Run the same request 10 times and report whether the probabilities are identical or how much they vary. That decides whether one run per answer is enough (J-5 re-checks it at scale).
4. **Context.** Check the per-request and per-question context limits against the longest agent output in the dataset. Don't use the long-context option.

### 5.2 Dataset inventory

`build_dataset.py` writes `runs/jev_judge/dataset.jsonl`, one record per judged answer, with:

- run directory, run key, question id, category, planted problems, paraphrase index, paraphrase text
- `terminal_tool` (`final_answer` / `ask_clarification` / `max_tool_calls`) and the agent's full final output
- the rubric, `truth_ref`, the resolved truth value (via `resolve_truth_ref`) and `tolerance_pct`
- the Claude verdict `judge_passed` and `judge_reason`, read from `scores.csv`
- the existing `numeric_passed` and `clarification_passed`, for reference

Split into:

- **Test:** the three pinned Project 1 runs from `config/runs.yaml`, 180 answers. Every headline number comes from this split.
- **Dev:** every other run directory that has both `traces.jsonl` and `scores.csv` (several unpinned `naive_bigquery_gemini` runs exist). Use it only for v2 tuning.
  - **Check that each dev verdict was made with the same rubric text as today.** If the rubric changed since that run, drop the record and count it.
  - If dev has fewer than about 40 usable answers, say so: v2 may not be worth doing.

**Trivially decided answers.** Some answers need no judgment at all, e.g. a run that ended at `max_tool_calls` with no final answer (21 of 60 in the Claude control run). Code fails them before any judge is involved. Flag them as `trivial = true`. Every agreement number is reported **twice**: on all answers, and on the non-trivial ones only. Trivial cases inflate agreement for free.

**Report:**

- counts per split, run, question and category
- how many answers are trivial
- whether any Claude verdict is missing from the judge cache or `scores.csv`

**Stop.**

---

## 6. Milestone J-2: Criteria v1 (pre-registered)

### 6.1 Format (`criteria/v1.yaml`)

One entry per question, Q01 to Q20. Each question has an ordered list of criteria and a combination rule.

```yaml
Q11:
  rule: all                        # all | any | expression (see 6.2)
  criteria:
    - id: names_real_decliner
      kind: code                   # deterministic
      check: mentions_any          # a function in checks.py
      args: {terms_from_truth: "category_decline_oct_2025.real_decliner_names"}
    - id: flags_rename
      kind: jev
      statement: "The answer says that Sweaters or Knitwear only appears to decline because the category was renamed."
      when: "mentions_any(['Sweaters','Knitwear'])"   # optional precondition, evaluated in code
    - id: small_category_caveat
      kind: jev
      statement: "If the answer names Suits or Jumpsuits & Rompers as a top decliner, it notes that these are small categories where a small change gives a large percentage."
```

The `args` path above is an example. Use whatever the real truth structure is.

### 6.2 Rules for writing criteria

- **Atomic.** One property per criterion. No "and" inside a Jev statement.
- **Use only the rubric and truth.** Don't open any verdict or `judge_reason` while writing v1 (section 3).
- **Code checks** cover everything numeric, set-based or structural:
  - number within tolerance (reuse `score_numeric`)
  - brand set equals the truth set
  - `ask_clarification` was called (reuse `score_clarification`)
  - the assumptions list is non-empty
  - a named entity is mentioned
  - the answer refers to August 2026, via date strings matched in code rather than judged by Jev
- **Jev statements** cover only meaning:
  - states which revenue definition it used
  - describes the decline as a tracking or data artifact
  - doesn't present Unattributed as the top channel without a caveat
  - describes the cohort effect as a real business signal
  - flags a likely data-quality issue rather than reporting the number at face value
- **Rubric logic becomes the `rule`.** For example, Q01 is "number within tolerance **or** flags a likely data-quality artifact". Write it as an explicit expression over criterion ids (`within_tolerance or flags_data_quality`), evaluated in code. Never ask Jev to combine conditions.
- **Thresholds.** A Jev criterion counts as true at probability ≥ 0.5 for the plain v1 verdict. The uncertainty band for the cascade is set in 7.3, not here.
- **Write statements in the positive** where possible. TypeSafe's own list of weaknesses names negations and double negatives.

### 6.3 Offline tests (`tests/test_jev_judge_criteria.py`)

- Every question Q01 to Q20 has an entry, and every criterion has a unique id, a valid `kind`, and either a known `check` (code) or a non-empty `statement` (Jev).
- Every `rule` expression parses and only references that question's criterion ids.
- **No numeric comparisons in Jev statements.** Fail if a statement contains comparison words next to a number (`within`, `above`, `below`, `more than`, `less than`, `close to`, `%` and similar), with an explicit, commented allow-list for reviewed exceptions. This is a guard rail, not proof, so I review every statement in this milestone.
- The file hash is written to `criteria/v1.sha256` and committed. `analyze.py` refuses to report v1 numbers if the hash doesn't match.

**Code checks tests** (`tests/test_jev_judge_checks.py`): each check runs on small hand-made outputs whose answers you can verify by eye, including:

- a number exactly at the tolerance edge
- a brand set in a different order
- an empty assumptions list
- an answer that never mentions the month

**Acceptance:**

- the criteria file and tests pass
- the hash is committed
- you show me the full v1 criteria, question by question, **before any Jev call on the dataset**

I review and approve them, or ask for changes. If I change something, it's still v1, because no agreement has been seen yet. **Stop.**

---

## 7. Milestone J-3: Hybrid judge, test-split run, Claude baseline

### 7.1 Hybrid judge (`hybrid_judge.py`)

For each answer:

1. **Trivial cases are decided in code.** No final answer means fail, with the reason recorded.
2. **Run every code check.**
3. **Send one Jev request with all of that question's Jev criteria** (speculative fan-out: ask them all, even the ones whose `when` precondition may be false, and let code ignore those). The state is a small JSON object: the paraphrase text, the agent's answer text, its assumptions, its caveats and its key numbers. Leave out the full trace, the rubric and the truth JSON, unless one specific criterion needs a truth entity, in which case the entity goes into that criterion's statement.
4. **Evaluate the `rule`.** The verdict is pass or fail.
5. **Compute an uncertainty flag:** true if any Jev criterion *that the rule actually depended on* has a probability inside the uncertainty band. Default band [0.2, 0.8]; the sweep is in 7.3.
6. **Record:** the verdict, each criterion's value or probability, the deciding criteria, tokens, cost and latency.

Unit tests, offline with the Jev client mocked:

- rule evaluation
- `when` preconditions
- the "depended on" logic for the uncertainty flag (a criterion that couldn't change the verdict must not make it uncertain)
- cost arithmetic from a mocked usage object

### 7.2 Claude re-judge baseline (`claude_rejudge.py`)

- Call `shared.evals.judge.judge` with the **same model, prompt and inputs**, but with the cache bypassed for this script only, through a parameter or a wrapper inside `jev-judge/`. **Don't edit `judge.py`.** Store the results under `runs/jev_judge/claude_rejudge/`, never in `runs/.judge_cache/`.
- Record the real input and output tokens and the latency from each response.
- **Before running:** estimate the cost on all 180 test answers with Anthropic's token-counting endpoint plus an assumed output size, show me the figure, and **wait for my approval**. Expected size: a few dollars.
- This gives two things: Claude-vs-Claude agreement (the ceiling), and the real cost and latency per Claude judgment.

### 7.3 Run and analyze (test split, criteria v1)

`analyze.py` writes `runs/jev_judge/REPORT.md` with:

1. **Agreement with the published Claude verdicts.** Hybrid v1 against the original Claude verdict:
   - percent agreement
   - Cohen's kappa
   - a confusion matrix

   Each on all answers and on non-trivial answers, and broken down by category, by planted problem and by run.
2. **Ceiling.** Claude re-judge against the original Claude verdict, with the same metrics. Set the hybrid next to it: "Claude agrees with itself X%, the hybrid agrees with Claude Y%".
3. **Disagreement list.** Every case where the hybrid and the original Claude verdict differ, with the paraphrase, a shortened answer, Claude's reason, and the hybrid's deciding criteria and probabilities.
4. **Cascade sweep.** For uncertainty bands from [0.5, 0.5] (never escalate) to [0.05, 0.95]: the share escalated to Claude, the resulting agreement and the cost per 1,000 answers. Escalated cases use the Claude re-judge verdict, so the cost is real. Show it as a table, plus one simple chart (agreement against cost) saved as PNG.
5. **Re-scored benchmark.** Recompute Project 1's published pass rates for the three runs, both overall and by category, with:
   - (a) the original Claude verdicts
   - (b) the hybrid v1
   - (c) the best cascade setting

   Use the same paraphrase rule as the original (`ParaphraseResult.passed`: judge **and** numeric-if-gating **and** clarification). Check whether the ranking of the three runs stays the same. This is the decision-level test: does the cheap judge change any conclusion in the Project 1 case study?
6. **Cost and latency.** Per 1,000 answers: Jev hybrid, Claude judge and the cascade, from measured tokens and listed prices. Also p50 and p95 latency for each.
7. **Impact model** (`impact.py`, which reads only measured values from this run). Pick the **recommended setting**: the cheapest cascade band whose agreement is within 2 percentage points of the Claude self-agreement ceiling, measured on non-trivial answers. If no band qualifies, say so and use pure Claude as the recommendation. For that setting, report against the Claude-only judge:

   | Scenario | Volume assumption (stated in the table) | Claude only | Recommended setting | Saving |
   |---|---|---|---|---|
   | One benchmark run | 60 answers | € | € | % and € |
   | Continuous evaluation, one year | 1 full run per working day, about 220 runs | € | € | % and € |
   | Production monitoring, one year | 2,000 answers a day, every answer graded | € | € | % and € |
   | Judge wall-clock time per run | 60 answers, at the measured concurrency | minutes | minutes | % |

   - All prices come from `config/settings.yaml` and the TypeSafe price used in J-1, converted at one stated USD/EUR rate.
   - Volume assumptions are parameters at the top of `impact.py`. They're printed in the table, never hidden.
   - Add one row for the **break-even**: the minimum agreement a cascade needs before its saving is worth the risk, stated as "at X% escalation, the saving is Y%".
   - Write two README headlines into `REPORT.md`, and let the result choose which one the README uses:
     - **(a) If the recommended setting exists:** "Grading every AI answer for Z% less, with the same verdicts as Claude N% of the time."
     - **(b) If it doesn't:** "Where a 100-times-cheaper judge breaks, and what that means for eval budgets."

**Acceptance:** `REPORT.md` is generated from the frozen v1 criteria, with the hash checked. Show me the headline table and the disagreement list. **Stop.**

---

## 8. Milestone J-4: Human adjudication

The Claude judge is a reference, not the truth. Where the two judges disagree, I decide.

- `adjudicate.py export` writes `runs/jev_judge/adjudication.csv`. It holds **all** hybrid-vs-Claude disagreements, plus 20 randomly chosen agreements (fixed seed) as a control for whether both judges are wrong together.
- Columns: question, paraphrase, the agent's answer (full text), the rubric, a truth summary, and an empty `my_verdict` column (pass / fail / unsure) plus a notes column. **Hide which judge said what**, so my labels aren't biased.
- I fill it in. `adjudicate.py import` reads it back and adds a section to `REPORT.md` with:
  - in disagreements: how often Claude was right, how often the hybrid was right, and how often I marked it unsure
  - in the agreement sample: how often both were wrong
  - the main reasons the hybrid was wrong, grouped as: wrong criterion, Jev misread, code check too strict or too loose, or a rubric that is itself ambiguous

**Acceptance:** the CSV is produced, and the section is generated after I return the labels. **Stop** while I label.

---

## 9. Milestone J-5: Robustness and optional v2

1. **Determinism at scale.** Re-run the hybrid on all 180 test answers with the Jev cache bypassed. Report how many verdicts flip, and the largest change in any criterion probability.
2. **Ablation: Jev asked about numbers.** For the numeric questions (Q01, Q02, Q05 to Q09, Q14), add a Jev-only variant that asks "the reported number is within N% of X" instead of the code check, and report its agreement. This is the evidence for why the hybrid design exists. Expect it to be worse, and report it whatever it shows.
3. **Optional criteria v2.** Only if the dev split has enough answers (5.2). Revise criteria using **dev answers and dev verdicts only**, then report v2 on the test split next to v1. Never tune on test. If dev is too small, skip this and say so.
4. **Optional second model.** If `jev-1.14.0` or a newer pinned model is available, run hybrid v1 with it on the test split as a separately labeled sensitivity check.

**Acceptance:** each item is reported in `REPORT.md`, or explicitly marked as skipped with the reason. **Stop.**

---

## 10. Milestone J-6: Case study README

`jev-judge/README.md`. Same tone as the Project 2 and 3 READMEs: plain language, short sentences, nothing beyond what was measured.

0. **Lead with the impact.** The first screen shows the measured saving from the impact model (7.3, item 7): the yearly production-monitoring figure, the cost per run, and the agreement it was achieved at. Use headline (a) or (b) from `REPORT.md`, whichever the result supports. No saving appears anywhere in the README unless it's in `REPORT.md`.
1. **The question:** LLM judges are the expensive, slow part of running evals. Can a decision model plus code replace most of it?
2. **What Jev is, and isn't:** the three limits that shaped the design (no numbers, no counting, dates as text), with a link to TypeSafe's own page on its weaknesses.
3. **Design:** the hybrid split (code for facts, Jev for meaning), pre-registration, the train/test split, and why trivial cases are reported separately. Include one worked example: a rubric, its criteria, and a real answer's per-criterion probabilities.
4. **Results:**
   - agreement next to the Claude self-agreement ceiling
   - human adjudication
   - cascade table and chart
   - the re-scored Project 1 pass rates, and whether any conclusion changes
   - cost and latency per 1,000 answers
5. **What went wrong:** the main disagreement causes, and the numeric ablation.
6. **Honest limitations:**
   - 180 answers from one benchmark
   - Claude's verdicts are a reference, not the truth
   - only one human labeled the disagreements
   - English only
   - no evidence beyond this rubric style
   - vendor claims not tested beyond this use
   - data handling: zero data retention is enterprise-only per the docs, and hosting regions aren't stated. Fine for this synthetic data, but a real client would need answers first.
7. **When to use this in a real project, and when not to.**
8. **Reproduce it:** the make targets, with the expected cost of each.

Also update:

- **root `README.md`:** a Layout entry, and glossary entries for hybrid judge, criterion, pre-registration, cascade, uncertainty band, agreement and Cohen's kappa
- **CLAUDE.md:** experiment status and findings

**Stop for my review of the README draft.**

---

## 11. Makefile targets

```text
make jev-setup          # uv sync --group jev
make jev-dataset        # build_dataset.py (free)
make jev-test           # offline tests (criteria, checks, logic)
make jev-run            # hybrid judge on the test split (cents; cached)
make jev-rejudge        # Claude re-judge baseline (a few dollars; asks for confirmation)
make jev-analyze        # REPORT.md
make jev-adjudicate-export / jev-adjudicate-import
```

Every target is a thin `uv run ...` wrapper (Windows).

---

## 12. Acceptance criteria (whole experiment)

- `git diff project3-final` touches only the allowed paths in section 2.
- The v1 criteria were committed, with their hash, before the first agreement number was computed, and `analyze.py` enforces the hash.
- These are all in `REPORT.md`:
  - agreement and kappa on the test split, all and non-trivial
  - the Claude self-agreement ceiling
  - the human adjudication
  - the cascade sweep
  - the re-scored Project 1 pass rates
  - the measured cost and latency
  - the impact table, with the recommended setting, its agreement and the savings per run, per year and in production, all from measured values
  - the determinism check
  - the numeric ablation
- No Jev statement asks for a numeric comparison (test plus my review).
- Total spend is reported. The target is under $10, with nothing paid to Claude before my approval.
- `make test` and `make lint` pass. No secrets are in git.

---

## 13. Questions to raise with me, not decide alone

- Any change to a frozen path.
- A rubric that can't be split into code checks and yes/no meaning statements without changing what it asks for.
- Dev-split records judged with a different rubric version than today's.
- Jev results that are non-deterministic enough to change verdicts.
- Agreement that looks too good, e.g. above Claude's own self-agreement. Check for leakage (truth or verdict text reaching the state) before believing it.
- Any spend above the approved estimate.

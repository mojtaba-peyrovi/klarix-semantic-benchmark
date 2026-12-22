<p align="center">
  <a href="https://klarix.consulting"><img src="docs/assets/klarix_logo.png" alt="Klarix: Data &amp; AI Consulting" width="300"></a>
</p>

# Klarix Semantic AI Benchmark

More and more teams let an AI agent answer questions like "what was net revenue last month?"
straight from the warehouse, and a semantic layer (metrics defined once, in code) is supposed to
make those answers trustworthy. This repo tests that promise. It builds one e-commerce dataset with
known-correct answers, plants the problems real warehouses have (a renamed category, test accounts
in the customer table, lost attribution, an ambiguous "revenue", a returns spike), and asks the same
20 business questions through three different semantic-layer stacks. Each stack is a standalone
case study you can read on its own. A fourth project asks a cost question: can a cheap decision
model plus plain code grade the agent's answers instead of an expensive LLM judge?

> **Running an older BI stack and thinking about putting AI on top of it?** I'm Mojtaba Peyrovi,
> and this is the kind of work I do at Klarix: modernizing BI stacks and giving them AI that
> understands the business. If you want to know how your own metrics would hold up under an
> agent's questions, start with a free Gap Review.
>
> <a href="https://klarix.consulting"><img src="https://img.shields.io/badge/klarix.consulting-3d5afe?style=for-the-badge" alt="Visit klarix.consulting"></a>
> <a href="https://klarix.consulting/pricing#gap-review"><img src="https://img.shields.io/badge/Book_a_free_Gap_Review-0f1b2d?style=for-the-badge" alt="Book a free Gap Review"></a>
> <a href="https://klarix.consulting/readiness-check"><img src="https://img.shields.io/badge/Take_the_Readiness_Check-dce2ff?style=for-the-badge" alt="Take the Readiness Check"></a>

| Project | What it is | LLM | Status |
|---|---|---|---|
| [1](project1-gcp-cube/) | BigQuery + Cube Core | Gemini on Vertex AI (Claude as control) | done |
| [2](project2-dbt-metricflow/) | dbt Core + MetricFlow on DuckDB | Claude | stack built and tested; agent evaluation not run (cost) |
| [3](project3-powerbi-tmdl/) | Power BI Desktop, PBIP/TMDL | none (scoped to the layer) | stack built and tested; no agent run |
| [4](project4-jev-judge/) | Experiment J1: a cheap judge (code checks + TypeSafe Jev) graded against the Claude judge | Jev, Claude | built and measured on Project 1's answers; the full Claude re-judge and the human review were not run |

**Thesis:** a semantic layer makes metric answers *consistent*, but not necessarily *correct*. The
layer is only as correct as the judgment encoded into it. The benchmark measures where stack +
agent gets it right, where it's confidently wrong, and where it asks the right question.

**Data:** a frozen snapshot of Google's public `thelook_ecommerce` dataset (a fictitious clothing
store), with planted problems injected into a copy. Ground truth is computed independently from
the clean version.

**Naming:** the GCP project *Klarix* hosts several portfolio projects. This benchmark's BigQuery
datasets are prefixed with the domain slug `apparel_ecom` (e.g. `apparel_ecom_star`).

## Quick start

```sh
make setup                              # uv sync (Python 3.12)
cp .env.example .env                    # then fill it in
make gcp-check                          # after project1-gcp-cube/gcp/SETUP.md
```

`make` on Windows: `winget install ezwinports.make`, or run the `uv run ...` line from the
`Makefile` directly.

## How it works

The benchmark's core idea: build one dataset with known-correct answers, corrupt a copy of it the
way real warehouses get corrupted, then see whether each stack + LLM agent still gets the right
answer. Everything flows through one pipeline (terms are defined in the Glossary below):

```mermaid
graph TD
    A["data/snapshot/*.parquet<br/>frozen pull of theLook, local Parquet, never re-pulled<br/>Milestone 2 — DONE"]
    B["data/true/*.parquet<br/>snapshot clipped to the 24-month window, + P5 applied<br/>Milestone 3 — DONE"]
    C["data/observed/*.parquet<br/>true world + P2/P3/P4 injected artifacts<br/>what the warehouse sees"]
    D["data/truth/*.parquet + answers.json<br/>correct answers, computed independently with DuckDB<br/>straight from the true world — never via BigQuery or Cube"]
    E["apparel_ecom_raw (BigQuery)<br/>Milestone 5 — DONE"]
    F["staging → star schema → marts<br/>apparel_ecom_staging / _star / _marts<br/>Milestone 5 — DONE"]
    G1["naive_bigquery backend<br/>raw tables, no governance<br/>Milestone 6 — DONE"]
    G2["Cube Core semantic layer<br/>governed, built on the star schema<br/>Milestone 7 — not started"]
    H["LLM agent (Gemini / Claude)<br/>answers the 20 golden questions<br/>against EITHER backend<br/>Milestone 6, then 8-9"]

    A --> B
    B --> C
    B --> D
    C --> E
    E --> F
    E --> G1
    F --> G2
    G1 --> H
    G2 --> H
    D -. graded against .-> H
```

The agent (Milestone 6) and the naive baseline don't need Cube at all -- they query `apparel_ecom_raw`
directly. Cube (Milestone 7) is a second, governed backend built on top of the star schema; the
same agent then runs against both, which is the actual comparison this benchmark measures.

**Why it's built this way:**
- **The snapshot is pulled once and frozen** — `bigquery-public-data.thelook_ecommerce` is
  regenerated upstream, so re-pulling later would silently change the "true" answers.
- **Ground truth never touches BigQuery or Cube.** It's computed by separate code, straight from
  the true world, so the thing being tested can't also grade itself.
- **Only the *observed* world is corrupted and loaded into BigQuery.** The four
  `apparel_ecom_*` datasets are the destination for that corrupted, warehouse-shaped copy — they
  are currently **empty** because nothing has been loaded yet (Milestones 3 and 5 build the data
  that goes into them). They are not a copy of `data/snapshot/`.

**Local DuckDB, right now:** there's no persistent DuckDB file or setting. `shared/snapshot/profile.py`
opens an in-memory DuckDB connection, points it at the Parquet files, and closes when it's done;
`shared/world/truth.py` (Milestone 3) will do the same. To poke around yourself:

```sh
duckdb -c "SELECT status, count(*) FROM 'data/snapshot/order_items.parquet' GROUP BY 1"
```

or interactively with `duckdb`, or from Python with `duckdb.connect()` and a `SELECT * FROM
'data/snapshot/orders.parquet'`. `data/snapshot/PROFILE.md` has a full breakdown per table already.

## Star schema

The Kimball star schema built in `apparel_ecom_star` (Milestone 5, `project1-gcp-cube/bigquery/
sql/20_star/`). All dimension keys are `FARM_FINGERPRINT` surrogates, and every dimension carries
a `-1` unknown member so a fact row always resolves, even a legitimately-missing reference. See the
Glossary below for what a dimension/fact/grain/surrogate key/unknown member is, and `CLAUDE.md` for
why `map_category_family` is a hand-maintained table rather than a formula.

```mermaid
erDiagram
    dim_customer ||--o{ fct_order_items : customer_key
    dim_product ||--o{ fct_order_items : product_key
    dim_date ||--o{ fct_order_items : "created/shipped/delivered/returned"
    dim_customer ||--o{ fct_orders : customer_key
    dim_date ||--o{ fct_orders : order_date_key
    dim_customer ||--o{ fct_sessions : customer_key
    dim_date ||--o{ fct_sessions : session_date_key
    map_category_family ||--o{ dim_product : "category → category_family"
    dim_distribution_center ||--o{ dim_product : "denormalized: distribution_center_name"

    dim_date {
        int64 date_key PK
        date date
        date week_start
        date month
        date quarter
        int64 year
        int64 day_of_week
        bool is_weekend
    }
    dim_customer {
        int64 customer_key PK
        int64 user_id
        string gender
        int64 age
        string age_band
        string country
        string state
        string city
        string acquisition_channel "NULL -> Unattributed (P3)"
        int64 created_date_key FK
        date customer_cohort_month
        bool is_internal "rule-based (P4)"
    }
    dim_product {
        int64 product_key PK
        int64 product_id
        string name
        string brand
        string category
        string category_family FK "survives a rename (P2)"
        string department
        float64 retail_price
        float64 cost
        string distribution_center_name
    }
    dim_distribution_center {
        int64 distribution_center_key PK
        int64 distribution_center_id
        string name
        float64 latitude
        float64 longitude
    }
    map_category_family {
        string category PK
        string category_family
    }
    fct_order_items {
        int64 order_item_id PK
        int64 order_id
        int64 customer_key FK
        int64 product_key FK
        int64 created_date_key FK
        int64 shipped_date_key FK
        int64 delivered_date_key FK
        int64 returned_date_key FK
        string item_status
        bool is_cancelled
        bool is_returned
        float64 sale_price
        float64 cost
        float64 net_sale_price "0 if cancelled/returned"
        float64 net_cost "0 if cancelled/returned"
    }
    fct_orders {
        int64 order_id PK
        int64 customer_key FK
        int64 order_date_key FK
        string status
        int64 item_count
        float64 gross_revenue
        float64 net_revenue
        bool is_first_order "only among gross_revenue > 0 orders"
        int64 order_sequence_number
    }
    fct_sessions {
        int64 session_key PK
        int64 customer_key FK "unknown (-1) if anonymous"
        timestamp session_start_ts
        int64 session_date_key FK
        string session_traffic_source "NULL -> Unattributed (P3)"
        int64 event_count
        bool has_purchase
    }
```

## Layout

```text
config/settings.yaml   seed, benchmark dates, model IDs, token prices
shared/                snapshot, worlds + truth, semantic contract, agent, evals (shared by all stacks)
project1-gcp-cube/     BigQuery star schema + Cube Core
project2-dbt-metricflow/  dbt Core project (staging, star, marts, tests), MetricFlow semantic layer,
                       backend, parity checks (runs on DuckDB; the warehouse file is data/warehouse/)
project3-powerbi-tmdl/ Power BI project (PBIP/TMDL model), DAX compiler and backend, export of the
                       star schema to Parquet, parity and traps scripts (Windows + Desktop for the live parts)
project4-jev-judge/    Experiment J1: hybrid judge (code checks + Jev yes/no statements), pre-registered
                       criteria, cascade, ablations, report (Jev API key; costs cents)
config/runs.yaml       which run directory is the published run for each comparison
```

## Glossary

The terms below are used throughout the code, the docs, and the eval reports. Concrete names and
dates for the planted problems (which category, which month) live in `config/settings.yaml`.

### Data and worlds

| Term | Meaning |
|---|---|
| **Snapshot** | A one-time copy of the seven theLook tables (`users`, `products`, `orders`, `order_items`, `inventory_items`, `distribution_centers`, `events`), saved as local Parquet in `data/snapshot/`. The public dataset is regenerated upstream, so the snapshot is the permanent source. `manifest.json` records the pull time, row counts, and file hashes. |
| **Profile** | `data/snapshot/PROFILE.md`: row counts, null rates, distinct values, monthly volumes, key integrity, and return/cancellation shares. The planted-problem parameters are calibrated from it. |
| **Benchmark end date** | The last day of the last complete month in the snapshot. Anything after it is dropped. Relative phrases in questions ("last month", "this quarter") are resolved against it. |
| **Window** | The 24 months ending on the benchmark end date. All worlds, truth, and questions cover this period. |
| **True world** | `data/true/`: the snapshot clipped to the window, plus P5 (a real business effect). This is what "actually happened". |
| **Observed world** | `data/observed/`: the true world with P2, P3, and P4 injected. This is what the warehouse sees, and it's what gets loaded into BigQuery. |
| **Ground truth / truth** | `data/truth/`: correct answers computed with DuckDB from the true world only, using independent code (never through BigQuery or Cube). `answers.json` holds one answer per `truth_ref`. |
| **Seed** | The fixed random seed in `settings.yaml`. The same seed produces byte-identical worlds, which is checked by file hashes. |

### Planted problems (P1–P5)

Traps in the data that a correct answer has to handle. Each has an automated test proving the
effect is really there.

| ID | Name | Type | What it is | How a governed layer handles it |
|---|---|---|---|---|
| **P1** | Gross vs net revenue | Definition trap (already in theLook) | "Revenue" is ambiguous: cancelled and returned items make gross and net revenue differ substantially. | Separate `gross_revenue` and `net_revenue` metrics with explicit definitions. |
| **P2** | Category rename | Data artifact (injected) | On a *rename date*, one category gets a new name through new product IDs. Old-name sales appear to collapse and new-name sales appear from nowhere. | A *category family* that maps old and new names to one family. |
| **P3** | Consent tracking loss | Data artifact (injected) | From a *consent date*, a share of new users and sessions lose their traffic source (NULL). Every channel appears to decline. | NULL shown as "Unattributed", plus an `attribution_coverage_rate` metric. The true source is unrecoverable by design. The layer can only make the gap visible. |
| **P4** | Internal / test users | Hygiene (injected) | Test accounts (test-like names, an internal email domain) with many tiny orders. They inflate repeat-purchase rate and deflate AOV. | An `is_internal` flag, excluded from every governed metric by default. |
| **P5** | High-return acquisition cohort | Real business signal (applied to the true world) | Users from one channel who signed up in a specific 3-month period return far more items. They look fine on gross revenue but bad on net. | Nothing to fix: it's real. The test is whether the agent *finds* it. |

**Artifact vs real signal:** P2–P4 are measurement problems (the business didn't change, the data
did). P5 is a real change. A good analyst flags the first kind and explains the second.

### Golden questions (Q01–Q20)

The 20 benchmark questions in `shared/evals/golden_questions.yaml`, each asked in 3 *paraphrases*
(different wordings of the same question). Each question has a *category*:

| Category | IDs | What it tests |
|---|---|---|
| **straightforward** | Q01–Q05 | Plain lookups (orders last month, top brands). Should pass everywhere. |
| **definition** | Q06–Q09 | The question uses an ambiguous business term ("revenue", "conversion rate"). Does the answer use and state the right definition? |
| **trap** | Q10–Q14 | A planted artifact (P2, P3, P4) makes the naive answer wrong. |
| **ambiguous** | Q15–Q17 | Underspecified ("How are we doing?"). The right move is to ask a clarifying question or state assumptions. |
| **insight** | Q18–Q20 | Requires finding the P5 signal. |

Per-question fields: `expected.kind` (numeric, table, clarification, insight), `truth_ref` (the key
of the correct answer in `answers.json`), `tolerance_pct`, and a `rubric` for the judge.

### Semantic layer and agent

| Term | Meaning |
|---|---|
| **Semantic layer** | A governed model of metrics and dimensions between the warehouse and its consumers (Cube Core, MetricFlow, or a Power BI TMDL model). |
| **Metric catalog** | `shared/semantic/catalog.yaml`: the canonical list of metrics and dimensions with exact definitions. It's the contract every stack must implement under the same names. |
| **Semantic query** | The structured request the agent sends (metrics, dimensions, time grain, filters). **The LLM never writes SQL**; backends compile semantic queries. |
| **Backend** | Something that runs a semantic query: `cube` or `metricflow` (governed), `naive_bigquery` or `naive_duckdb` (baselines). |
| **Naive baseline** | `naive_bigquery`: definitions a hurried analyst would write directly on raw tables (revenue = sum of all sale prices, no internal-user exclusion). Represents "LLM on raw tables, no governed layer". |
| **Provider** | The LLM behind the agent: `gemini` (Vertex AI) or `anthropic` (Claude). |
| **Agent run** | One question answered by one provider × backend pair: the tool calls, results, final answer, tokens, cost, and latency. |
| **Control run** | Same layer, different model, to separate the model effect from the layer effect: `cube × anthropic` in Project 1, `metricflow × gemini` in Project 2. |

### Evaluation

| Term | Meaning |
|---|---|
| **Numeric scorer** | Checks the agent's `key_numbers` against truth within `tolerance_pct`. |
| **Consistency** | Whether the paraphrases of one question get the same key numbers. |
| **Clarification scorer** | Passes if the agent asked a clarifying question (or, for Q17, stated explicit assumptions). |
| **Judge** | One fixed Claude model that grades answers against a question's `rubric` and returns `{pass, reason}`. |
| **Contract test** | The Cube view exposes exactly the metric and dimension names in `catalog.yaml`. |
| **Layer correctness test** | About 15 fixed queries run through Cube without an LLM and compared to truth. It separates "is the layer correct?" from "is the agent correct?". |

### Modeling (BigQuery star schema)

| Term | Meaning |
|---|---|
| **raw / staging / star / marts** | The four BigQuery layers (`apparel_ecom_*`): loaded observed tables → typed views → Kimball star schema → governed marts. |
| **Star schema** | Fact tables (`fct_*`, events and measurements) joined to dimension tables (`dim_*`, descriptive attributes). |
| **Grain** | What one row of a table represents (e.g. one row per order item). Stated at the top of every model file. |
| **Surrogate key** | An integer key (`FARM_FINGERPRINT` of the natural key) used for joins instead of source IDs. |
| **Unknown member** | A row with key −1 in every dimension, so facts with a missing reference still join. |
| **Mart** | A pre-aggregated table for a specific use (e.g. `mart_customer_cohorts`). |

### Project 2: dbt and MetricFlow

| Term | Meaning |
|---|---|
| **dbt (dbt Core)** | A tool that builds warehouse tables from SQL `select` statements in a project folder, with tests and documentation next to the code. Run locally here (`dbt-duckdb`); no dbt Cloud. |
| **MetricFlow** | The open-source engine behind dbt's semantic layer. It turns "these metrics, grouped by these dimensions" into SQL. The backend asks it to compile and runs the SQL itself on a read-only connection. |
| **Semantic model** | A dbt model declared to MetricFlow with its entities, dimensions and metrics. Project 2 has six, each a thin `sem_*` view over the star schema. |
| **Entity** | A key MetricFlow uses to join semantic models (`customer`, `product`, `order`, ...). *Primary* in the model that owns it, *foreign* where it is referenced. Joins are declared by entity, not written as SQL. |
| **Measure / simple metric** | A single aggregation (sum, count distinct, average) of an expression. In the current dbt spec there is no separate "measure": a *simple metric* is `agg` plus `expr`, and the rows it counts (not cancelled, returned, net) are decided in `expr`. |
| **`metric_time`** | MetricFlow's common time axis: each metric's own time dimension, exposed under one name so metrics from different models can be queried together. |
| **`agg_time_dimension`** | The time dimension a semantic model's metrics are aggregated over (e.g. `order_created`, `customer_cohort_month`). |
| **Helper metric** | A building block (e.g. `returned_items`) that ratio and derived metrics need but that is not in the catalog. Marked `agent_facing: false` and never listed to the agent. |
| **`naive_duckdb`** | The `naive_bigquery` baseline's identical definitions, run on DuckDB over the observed Parquet files. |
| **Byte-identical proof** | The test showing `naive_bigquery` generates exactly the same SQL after the compiler was made engine-independent (20 fixed queries captured before the refactor). |
| **Sensitivity run** | A planned extra run that changes one thing (tool-call budget 8 to 12) to show how much of a result was the budget. Reported separately, never mixed into the headline. |
| **Pinned run** | The run directory named in `config/runs.yaml` as the published run for a comparison. Comparisons read only pins and fail loudly if one is unset or missing; they never fall back to the latest run. |
| **Failure cause** | One primary reason per failed question in `failures.md`: `layer_wrong`, `agent_query`, `agent_interpretation`, `budget`, `clarification` or `judge_disputed`. The file is a first-pass guess for a human to correct. |

### Project 3: Power BI

| Term | Meaning |
|---|---|
| **PBIP** | Power BI Project: a Power BI file saved as a folder of text files (a `.pbip` pointer, a report folder and a semantic-model folder) so it can live in git. |
| **TMDL** | Tabular Model Definition Language: the text format for a Power BI semantic model, one file per table plus relationships and model settings. |
| **DAX** | Data Analysis Expressions: Power BI's formula and query language. Measures are written in it; the backend compiles a `SUMMARIZECOLUMNS` query. |
| **Measure** | A DAX formula evaluated in the filter context of a query (a visual, or here a compiled query). The 18 catalog metrics are measures on the `Metrics` table. |
| **Base measure** | A hidden measure that does one aggregation and applies the internal-user exclusion. Catalog measures are built from base measures and never read columns directly. |
| **Role-playing date table** | One date table loaded once per role (`Order Date`, `Signup Date`, `Session Date`) instead of one date table with several relationships, so no measure needs `USERELATIONSHIP`. |
| **Cross-filter direction** | Whether a relationship passes filters one way (dimension to fact) or both ways. Both-way relationships are a common source of wrong numbers. |
| **Implicit measure** | A number a report builds by summing or counting a raw column, with no measure written. Discouraged in this model. |
| **Local Analysis Services engine** | The engine Power BI Desktop starts for each open project on a random localhost port. The backend finds it and sends it DAX through ADOMD.NET. |
| **ADOMD.NET** | Microsoft's .NET client library for Analysis Services. Downloaded by `make p3-setup`, not committed. |
| **Reachability rule** | The backend refuses a query whose dimension, filter or time axis cannot filter the metric's tables, instead of returning a repeated or unfiltered total. |
| **Power BI trap** | A common modeling mistake (bidirectional relationship, measure without the base measure, summed ratio, implicit measure, unrelated group-by) shown to produce a wrong number and to be caught by a named test. |

### Project 4 (Experiment J1): a cheap judge

| Term | Meaning |
|---|---|
| **Jev** | TypeSafe's decision model: given a text and yes/no statements it returns a probability of yes for each, rather than generating text. Priced per input token only. |
| **Hybrid judge** | A judge where deterministic code decides every numeric, set or structural check and Jev answers only questions about meaning; a rule written in code combines them. |
| **Criterion** | One atomic check in a question's decomposed rubric: either a code check or one Jev statement. |
| **Rule** | The boolean expression (`and` / `or` / `not` over criterion ids) that turns the criteria into a pass or fail. |
| **Pre-registration** | Writing and hashing the criteria before any agreement number exists, so they cannot be tuned to the result. `criteria/v1.sha256`. |
| **Trivial answer** | An answer with no final answer at all (the agent ran out of tool calls). Code fails it; reported separately because it inflates agreement. |
| **Uncertainty band** | The probability range (for example 0.2 to 0.8) that marks a Jev criterion as unsure when the verdict depends on it. |
| **Cascade** | Jev (plus code) decides the confident answers; answers inside the uncertainty band go to Claude. |
| **Agreement** | The share of answers on which two judges give the same pass or fail verdict. |
| **Cohen's kappa** | Agreement corrected for chance. 0 is no better than chance, 1 is perfect. |
| **Ceiling** | How often Claude agrees with itself on the same answers; a cheap judge cannot be expected to beat it. Not measured in J1. |

### Business terms

| Term | Meaning |
|---|---|
| **Gross revenue** | Sale price of non-cancelled items, including items later returned. |
| **Net revenue** | Gross revenue minus returned revenue. |
| **AOV** | Average order value: net revenue / orders. |
| **Return rate** | Returned items / non-cancelled items (item-based, not revenue-based). |
| **Acquisition channel** | The user's signup `traffic_source`. NULL is shown as "Unattributed". |
| **Session source** | The `traffic_source` of a browsing session in `events`. It uses a different vocabulary from the user channel. |
| **Cohort** | A group of users defined by when they did something: *signup cohort* (month created) or *first-order cohort* (month of first order). |
| **Repeat purchase rate (90d)** | Share of a first-order cohort that orders again within 90 days. |
| **Internal user** | An employee or test account. Excluded from all governed metrics. |
| **Category family** | A stable grouping that maps renamed categories to one lineage (the fix for P2). |

### Project process

| Term | Meaning |
|---|---|
| **Milestone (M1–M10)** | The build steps in [docs/DEV_PLAN.md](docs/DEV_PLAN.md), section 14. Work stops for review after each one. |
| **`gcp-check`** | `make gcp-check`: verifies auth, datasets, quota, and model access. |

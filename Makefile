.PHONY: jev-setup jev-dataset jev-test jev-freeze jev-run jev-rejudge-estimate jev-analyze jev-robustness p2-setup p2-build p2-test p2-docs p2-mf-validate p2-layer-test p2-smoke p2-parity p2-naive-parity p3-setup p3-export p3-set-path p3-refresh p3-static-test p3-compiler-test p3-live-test p3-layer-test p3-parity p3-traps setup gcp-check snapshot world bq-load bq-build bq-test agent-smoke cube-up cube-test eval compare compare-cross failures test lint

BACKEND ?= cube
PROVIDER ?= gemini
QUESTIONS ?= all
REPEATS ?= 1
MAX_TOOL_CALLS ?= 8
PROJECT ?= 1

todo = @echo "'$@' is not implemented yet (milestone $(1))." && exit 1

setup:
	uv sync

gcp-check:
	uv run python project1-gcp-cube/gcp/check.py

snapshot:
	uv run python -m shared.snapshot.pull
	uv run python -m shared.snapshot.profile

world:
	uv run python -m shared.world.real_signal
	uv run python -m shared.world.observe
	uv run python -m shared.world.truth

bq-load:
	uv run python project1-gcp-cube/bigquery/load.py

bq-build:
	uv run python project1-gcp-cube/bigquery/apply_sql.py

bq-test:
	uv run python project1-gcp-cube/bigquery/run_tests.py

agent-smoke:
	uv run python -m shared.agent.smoke_test

cube-up:
	uv run python project1-gcp-cube/cube/up.py

cube-test:
	uv run pytest tests/layer -k cube

eval:
	uv run python -m shared.evals.runner --backend $(BACKEND) --provider $(PROVIDER) --questions $(QUESTIONS) --repeats $(REPEATS) --max-tool-calls $(MAX_TOOL_CALLS)

compare:
	uv run python -m shared.evals.compare --project $(PROJECT)

compare-cross:
	uv run python -m shared.evals.compare --cross-stack

failures:
	uv run python -m shared.evals.failures $(RUN)

test:
	uv run pytest

lint:
	uv run ruff check .
	uv run ruff format --check .

# --- Project 2: dbt Core + MetricFlow on DuckDB ---
p2-setup:
	uv sync --group project2

p2-build:
	uv run python project2-dbt-metricflow/run_dbt.py --fresh build

p2-test:
	uv run python project2-dbt-metricflow/run_dbt.py test

p2-docs:
	uv run python project2-dbt-metricflow/run_dbt.py docs generate

p2-mf-validate:
	uv run python project2-dbt-metricflow/run_mf.py validate-configs

p2-layer-test:
	uv run pytest tests/layer tests/test_metricflow_contract.py tests/test_metricflow_backend.py -k "not cube"

p2-parity:
	uv run python project2-dbt-metricflow/parity/compare_star.py

p2-smoke:
	uv run python project2-dbt-metricflow/smoke_test.py

p2-naive-parity:
	uv run python project2-dbt-metricflow/parity/compare_naive.py

p3-setup:
	uv sync --group project3
	uv run python project3-powerbi-tmdl/setup_adomd.py

p3-export:
	uv run python project3-powerbi-tmdl/export_star.py

p3-set-path:
	uv run python project3-powerbi-tmdl/set_data_path.py

p3-refresh:
	uv run python project3-powerbi-tmdl/refresh.py

p3-static-test:
	uv run pytest tests/test_powerbi_static.py tests/test_dax_compiler.py tests/test_powerbi_traps.py tests/test_powerbi_wiring.py

p3-compiler-test:
	uv run pytest tests/test_dax_compiler.py

p3-live-test:
	uv run pytest tests/test_powerbi_live.py tests/test_powerbi_contract.py -rs

p3-layer-test:
	uv run pytest tests/layer -k powerbi -rs

p3-parity:
	uv run python project3-powerbi-tmdl/parity.py

p3-traps:
	uv run python project3-powerbi-tmdl/traps.py

# Experiment J1: Jev as a cheap judge (project4-jev-judge)
jev-setup:
	uv sync --group jev

jev-dataset:
	uv run python project4-jev-judge/build_dataset.py

jev-test:
	uv run pytest tests/test_jev_judge_checks.py tests/test_jev_judge_criteria.py tests/test_jev_judge_logic.py -q

jev-freeze:
	uv run python project4-jev-judge/criteria.py

jev-run:
	uv run python project4-jev-judge/run.py judge

# Free (token counting only). The paid re-judge is `claude_rejudge.py run --max-usd N`, deliberately not a make target.
jev-rejudge-estimate:
	uv run python project4-jev-judge/claude_rejudge.py estimate

jev-analyze:
	uv run python project4-jev-judge/analyze.py

# J-5: two cache-bypassed re-runs, the numeric ablation, and jev-1.14.0 (all cents)
jev-robustness:
	uv run python project4-jev-judge/run.py judge --rerun-tag rerun1
	uv run python project4-jev-judge/run.py judge --rerun-tag rerun2
	uv run python project4-jev-judge/ablation.py run
	uv run python project4-jev-judge/run.py judge --model jev-1.14.0

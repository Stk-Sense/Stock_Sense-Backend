# Every package has its own "app"/tests namespace, so each suite runs from its own directory.
PY := $(abspath .venv/bin/python)
SUITES := libs/engine libs/strategy-dsl services/market-data-service services/strategy-service services/backtest-service

.PHONY: install test lint contracts

install:
	uv venv --allow-existing .venv
	uv pip install --python .venv/bin/python -e libs/common-py -e libs/engine -e libs/strategy-dsl ruff pyyaml \
		-r services/market-data-service/requirements.txt \
		-r services/strategy-service/requirements-dev.txt \
		-r services/backtest-service/requirements-dev.txt

test:
	@for suite in $(SUITES); do echo "== $$suite"; (cd $$suite && $(PY) -m pytest -q) || exit 1; done

lint:
	.venv/bin/ruff check .

contracts:
	$(PY) scripts/export_contracts.py

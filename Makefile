# make        install into .venv, then everything the CI runs
PY ?= python3
BIN = .venv/bin

all: .venv/ok lint types test check

.venv/ok: pyproject.toml
	$(PY) -m venv --clear .venv
	$(BIN)/pip install -q --upgrade pip
	$(BIN)/pip install -q -e ".[dev]"
	@touch $@

check: .venv/ok          ## the published ratios, computed again
	$(BIN)/saglama-engine check

test: .venv/ok
	$(BIN)/pytest

lint: .venv/ok
	$(BIN)/ruff check .

types: .venv/ok
	$(BIN)/mypy

clean:
	rm -rf .venv dist .mypy_cache .ruff_cache .pytest_cache

.PHONY: all check test lint types clean

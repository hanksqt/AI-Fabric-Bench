CLAB ?= containerlab
UV ?= uv

.DEFAULT_GOAL := help
.PHONY: help setup lint test check-all

help: ## show this list
	@grep -hE '^[a-zA-Z0-9%-]+:.*## ' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/' | expand -t 18

setup: ## install the pinned Python environment
	$(UV) sync

lint: ## ruff and mypy
	$(UV) run ruff check src tests
	$(UV) run mypy src/afb

test: ## unit tests (no Docker, no lab)
	$(UV) run pytest -q

check-p%: ## acceptance check of one phase, for example make check-p0
	@$(UV) run python -m afb.checks p$*

check-all: ## every phase check built so far
	@$(UV) run python -m afb.checks all

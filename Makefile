CLAB ?= containerlab
UV ?= uv

SWITCH_IMAGE := afb-switch:10.4.4-1
GPU_IMAGE := afb-gpu:3.14.11-1
BASE_IMAGES := quay.io/frrouting/frr:10.4.4 python:3.14.11-slim-trixie

.DEFAULT_GOAL := help
.PHONY: help setup lint test images gen check-gen deploy destroy calibrate sim sim-test \
	bench bench-quick report rerun ci-lab check-all

help: ## show this list
	@grep -hE '^[a-zA-Z0-9%-]+:.*## ' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/' | expand -t 18

setup: ## install the pinned Python environment
	$(UV) sync

lint: ## ruff and mypy
	$(UV) run ruff check src tests
	$(UV) run mypy src/afb

test: ## unit tests (no Docker, no lab)
	$(UV) run pytest -q

images: ## build both node images and record what is in them
	for i in $(BASE_IMAGES); do docker pull -q $$i; done
	docker build -q -t $(SWITCH_IMAGE) images/switch
	docker build -q -t $(GPU_IMAGE) images/gpu
	./images/lock.sh "$(BASE_IMAGES)" "$(SWITCH_IMAGE) $(GPU_IMAGE)" > images/images.lock
	@cat images/images.lock

gen: ## write the topology and FRR files from lab/fabric.yaml
	$(UV) run afb gen

check-gen: ## fail if the committed lab files are stale
	$(UV) run afb gen --check

deploy: ## start the lab
	$(CLAB) deploy -t lab/afb.clab.yml --reconfigure

destroy: ## stop the lab and remove its files
	$(CLAB) destroy -t lab/afb.clab.yml --cleanup

calibrate: ## find the link rate this machine can hold, into runs/calibration.json
	$(UV) run afb calibrate

sim: build/afbsim ## build the PFC simulator (needs only gcc)

build/afbsim: $(wildcard sim/src/*)
	@mkdir -p build
	gcc -std=c11 -O2 -Wall -Wextra -Werror -o $@ sim/src/*.c -lm

sim-test: sim ## the simulator against hand calculations
	./build/afbsim --selftest all

bench: sim ## run every scenario, about 4 hours (skips what this code already ran)
	$(UV) run afb bench --resume

bench-quick: ## the lab scenarios with 3 seeds and 10 iterations, about 40 minutes
	$(UV) run afb bench --resume --quick

report: ## write REPORT.md, docs/img and the README table from runs/
	$(UV) run afb report

rerun: ## run one stored run again, for example make rerun RUN=ring-rail-s1-20270101T120000
	$(UV) run afb rerun "$(RUN)"

ci-lab: ## correctness checks of a deployed lab at AFB_RATE_BPS, no KPI thresholds
	@$(UV) run python -m afb.checks ci

check-p%: ## acceptance check of one phase, for example make check-p0
	@$(UV) run python -m afb.checks p$*

check-all: ## every phase check built so far
	@$(UV) run python -m afb.checks all

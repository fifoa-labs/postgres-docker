.DEFAULT_GOAL := help
PYTHON ?= python3
PG_MAJOR ?= 18
VARIANT ?= postgres
ENV_FILE ?= .env
export RELEASE CONFIRM ENV_FILE
ifneq ($(strip $(IMAGE_REPOSITORY)),)
export IMAGE_REPOSITORY
endif
PLATFORM_ARG = $(if $(PLATFORM),--platform "$(PLATFORM)",)
IMAGE_ARG = $(if $(IMAGE),--image "$(IMAGE)",)

.PHONY: help check test matrix build test-image pg-up pg-down pg-logs
help: ## Show the workflow and commands.
	@printf '%s\n' \
	  'make check                         Structure, syntax, matrix and regression tests; no Docker required' \
	  'make build-postgres-18              Build/load a local :18.7-dev image; never publishes' \
	  'make test-postgres-18               Disposable Docker integration tests for that local image' \
	  'make build-postgres-15|16|17|18     Same interface for every supported major' \
	  'make build-timescaledb-18           Optional variant; compatibility-gated' \
	  'make matrix                        Print the authoritative version matrix' \
	  'make pg-up / pg-logs / pg-down      Optional persistent development stack; requires .env' \
	  'make candidate-postgres-18 RELEASE=YYYYMMDD.N CONFIRM=publish' \
	  'make verify-postgres-18 RELEASE=YYYYMMDD.N CONFIRM=verify' \
	  'make promote-postgres-18 RELEASE=YYYYMMDD.N CONFIRM=release' \
	  'Release operations require clean, reviewed main. See docs/RELEASING.md.'

check: ## Validate the repository and run fast tests.
	$(PYTHON) tools/check.py
	$(PYTHON) -m unittest discover -s tests -v

test: ## Run dependency-free unit/regression tests.
	$(PYTHON) -m unittest discover -s tests -v

matrix: ## Show pinned versions and optional-variant status.
	$(PYTHON) tools/images.py matrix

build: ## Build PG_MAJOR / VARIANT locally.
	$(PYTHON) tools/images.py build --major $(PG_MAJOR) --variant $(VARIANT) $(PLATFORM_ARG)

test-image: ## Test PG_MAJOR / VARIANT in disposable containers.
	$(PYTHON) tools/images.py test --major $(PG_MAJOR) --variant $(VARIANT) $(PLATFORM_ARG) $(IMAGE_ARG)

build-postgres-%:
	$(PYTHON) tools/images.py build --major $* --variant postgres $(PLATFORM_ARG)

test-postgres-%:
	$(PYTHON) tools/images.py test --major $* --variant postgres $(PLATFORM_ARG) $(IMAGE_ARG)

build-timescaledb-%:
	$(PYTHON) tools/images.py build --major $* --variant timescaledb $(PLATFORM_ARG)

test-timescaledb-%:
	$(PYTHON) tools/images.py test --major $* --variant timescaledb $(PLATFORM_ARG) $(IMAGE_ARG)

candidate-postgres-%:
	$(PYTHON) tools/images.py candidate --major $* --variant postgres

verify-postgres-%:
	$(PYTHON) tools/images.py verify --major $* --variant postgres

promote-postgres-%:
	$(PYTHON) tools/images.py promote --major $* --variant postgres

candidate-timescaledb-%:
	$(PYTHON) tools/images.py candidate --major $* --variant timescaledb

verify-timescaledb-%:
	$(PYTHON) tools/images.py verify --major $* --variant timescaledb

promote-timescaledb-%:
	$(PYTHON) tools/images.py promote --major $* --variant timescaledb

pg-up:
	$(PYTHON) tools/images.py up --major $(PG_MAJOR) --variant $(VARIANT)

pg-down:
	$(PYTHON) tools/images.py down --major $(PG_MAJOR) --variant $(VARIANT)

pg-logs:
	$(PYTHON) tools/images.py logs --major $(PG_MAJOR) --variant $(VARIANT)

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

.PHONY: help check test matrix build push publish test-image pg-up pg-down pg-logs
.PHONY: check-branch check-git-diff check-compose pre-push
help: ## Show the workflow and commands.
	@printf '%s\n' \
	  'make pre-push                      Branch, Git, fast tests and Compose checks; no builds or pushes' \
	  'make check                         Structure, syntax, matrix and regression tests; no Docker required' \
	  'make build-postgres-18              Build/load a local :18.7-dev image; never publishes' \
	  'make test-postgres-18               Disposable Docker integration tests for that local image' \
	  'make build-postgres-15|16|17|18     Same interface for every supported major' \
	  'make publish                      Publish all PostgreSQL majors directly to stable tags' \
	  'make publish-timescaledb          Publish all TimescaleDB variants directly to stable tags' \
	  'make publish-all                  Publish both plain and TimescaleDB variants' \
	  'make publish-postgres-16          Publish only PostgreSQL 16 directly to stable tags' \
	  'make build-timescaledb-18           Optional variant; compatibility-gated' \
	  'make check-branch / check-git-diff / check-compose  Individual safeguards' \
	  'make matrix                        Print the authoritative version matrix' \
	  'make pg-up / pg-logs / pg-down      Optional persistent development stack; requires .env' \
	  'make candidate-postgres-18 RELEASE=YYYYMMDD.N CONFIRM=publish' \
	  'make verify-postgres-18 RELEASE=YYYYMMDD.N CONFIRM=verify' \
	  'make promote-postgres-18 RELEASE=YYYYMMDD.N CONFIRM=release' \
	  'Release operations require clean, reviewed main. See docs/RELEASING.md.'

check: ## Validate the repository and run fast tests.
	$(PYTHON) -B tools/check.py
	$(PYTHON) -B -m unittest discover -s tests -v

test: ## Run dependency-free unit/regression tests.
	$(PYTHON) -B -m unittest discover -s tests -v

check-branch: ## Reject main and detached HEAD for development pushes.
	$(PYTHON) -B tools/pre_push.py branch

check-git-diff: ## Check working/index patches and branch changes against origin/main.
	$(PYTHON) -B tools/pre_push.py git

check-compose: ## Validate example configurations for all majors; no daemon needed.
	$(PYTHON) -B tools/pre_push.py compose

# Recursive recipes intentionally serialize safeguards even with make -j.
# The branch guard does not belong in check: main and detached CI must work.
pre-push: ## Validate before pushing; never modifies Git or runs database tests.
	@$(MAKE) --no-print-directory check-branch
	@$(MAKE) --no-print-directory check-git-diff
	@$(MAKE) --no-print-directory check
	@$(MAKE) --no-print-directory check-compose
	@printf '%s\n' \
	  '============================================' \
	  'POSTGRES PRE-PUSH CHECK PASSED' \
	  '============================================' \
	  'Docker integration tests were NOT run; use make test-postgres-<major> separately.' \
	  'No files staged, commits created, pushes, image builds or publications performed.'

publish: ## Publish all stable multi-arch images directly, without RC tags.
	$(PYTHON) tools/images.py push --all --variant postgres

publish-postgres-%: ## Publish a specific PostgreSQL major directly to stable tags.
	$(PYTHON) tools/images.py push --major $* --variant postgres

publish-timescaledb: ## Publish all TimescaleDB majors directly to stable multiarch tags.
	$(PYTHON) tools/images.py push --all --variant timescaledb

publish-timescaledb-%: ## Publish one TimescaleDB major directly to stable tags.
	$(PYTHON) tools/images.py push --major $* --variant timescaledb

publish-all: ## Publish plain and TimescaleDB images for all majors.
	$(PYTHON) tools/images.py push --all --variant postgres
	$(PYTHON) tools/images.py push --all --variant timescaledb

push: ## Backward-compatible alias for image publishing.
	$(PYTHON) tools/images.py push --major $(PG_MAJOR) --variant postgres $(if $(filter command line,$(origin PG_MAJOR)),,--all)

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

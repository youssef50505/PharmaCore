# PharmaCore — Developer Makefile
# Entry point for the "Software Factory" development workflow.
# Usage: make <target>  [or docker compose for the full stack]
#
# Targets:
#   make help              — print this help
#   make backend-setup     — create/activate venv, install deps
#   make backend-tests     — run all backend tests (per file on purpose)
#   make backend-tests-pg  — run backend tests against PostgreSQL
#   make backend-lint      — ruff check (syntax + undefined names)
#   make frontend-setup    — npm ci (frontend)
#   make frontend-dev      — vite dev server (port 5173)
#   make frontend-build    — tsc + vite build + bundle budget
#   make frontend-tests    — vitest run
#   make desktop-setup     — npm ci (desktop)
#   make desktop-build     — tsc -p tsconfig.json
#   make desktop-tests     — vitest run (desktop)
#   make desktop-dist-win  — build the Windows NSIS installer
#   make e2e               — Playwright smoke + Arabic + a11y
#   make e2e-visual        — Playwright visual regression
#   make verify            — full local merge gate (backend + frontend + desktop + e2e)
#   make verify-no-e2e     — full local merge gate minus Playwright
#   make pg-smoke          — run the PostgreSQL smoke test
#   make go-live           — run go_live_check.py on the current config
#   make logs              — print last 100 lines of desktop + backend logs
#   make clean             — remove build artifacts, caches, config files
#   make reset             — clean + reinstall dependencies (dev env reset)
#   make shell             — open a backend shell
#   make desktop-shell     — open a desktop shell
#
# Environment:
#   PHARMACORE_DATA_DIR        — SQLite data directory (default: ~/. PharmaCore/data)
#   PHARMACORE_BACKUP_DIR      — backup directory
#   PHARMACORE_SECRET_KEY      — session encryption key (auto-generated if unset)
#   PHARMACORE_DEMO_DATA       — 1 = demo data, 0 = production (default: 1 for dev)
#   PHARMACORE_STRICT_CONFIG=1 — refuse to start on unsafe settings
#   PHARMACORE_TZ              — timezone (default: Africa/Cairo)
#   PHARMACORE_TEST_PG         — DATABASE_URL for PostgreSQL test suite
#   PHARMACORE_UPDATE_FEED_URL — URL for desktop auto-update feed

SHELL := /bin/bash
.DEFAULT_GOAL := help

# ---- Paths ----
REPO_ROOT := $(abspath $(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
BACKEND ?= $(REPO_ROOT)/backend
FRONTEND ?= $(REPO_ROOT)/frontend
DESKTOP ?= $(REPO_ROOT)/desktop
SCRIPTS := $(REPO_ROOT)/scripts

# ---- Tooling paths ----
PY := $(BACKEND)/.venv/bin/python
PYBIN := $(BACKEND)/.venv/bin/
PIP := $(BACKEND)/.venv/bin/pip
RUFF := $(BACKEND)/.venv/bin/ruff

# ---- Colors ----
RED     := \033[31m
GREEN   := \033[32m
YELLOW  := \033[33m
BLUE    := \033[34m
CYAN    := \033[36m
BOLD    := \033[1m
RESET   := \033[0m

# ---- Help (auto-generated) ----
.PHONY: help
help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  $(CYAN)%-24s$(RESET) %s\n", $$1, $$2}'

# ---- Backend ----
.PHONY: backend-setup
backend-setup: ## Create/activate Python venv, install backend deps
	@echo "$(BLUE)==> backend-setup$(RESET)"
	@if [ ! -d "$(BACKEND)/.venv" ]; then \
		python3 -m venv $(BACKEND)/.venv; \
	fi
	$(PIP) install --upgrade pip
	$(PIP) install -r $(BACKEND)/requirements.txt -r $(BACKEND)/requirements-dev.txt
	@echo "$(GREEN)backend-setup done.$(RESET)"

.PHONY: backend-tests
backend-tests: ## Run all backend tests (one file per process, per TESTING.md)
	@echo "$(BLUE)==> backend-tests$(RESET)"
	@cd $(BACKEND) && for f in tests/test_*.py; do \
		$(PY) -m pytest "$$f" -q || exit 1; \
	done
	@echo "$(GREEN)backend-tests passed.$(RESET)"

.PHONY: backend-tests-pg
backend-tests-pg: ## Run backend tests against PostgreSQL (PHARMACORE_TEST_PG)
	@echo "$(BLUE)==> backend-tests-pg$(RESET)"
	@cd $(BACKEND) && PHARMACORE_TEST_PG=$(PHARMACORE_TEST_PG) $(PY) -m pytest tests -q
	@echo "$(GREEN)backend-tests-pg passed.$(RESET)"

.PHONY: backend-lint
backend-lint: ## ruff check (syntax + undefined names)
	@echo "$(BLUE)==> backend-lint$(RESET)"
	@$(RUFF) check backend
	@echo "$(GREEN)backend-lint passed.$(RESET)"

.PHONY: backend-format
backend-format: ## Format Python files (black --check)
	@echo "$(BLUE)==> backend-format$(RESET)"
	@$(PYBIN)black --check $(BACKEND)/app
	@$(PYBIN)black --check $(BACKEND)/scripts
	@echo "$(GREEN)backend-format passed.$(RESET)"

# ---- Frontend ----
.PHONY: frontend-setup
frontend-setup: ## npm ci (frontend)
	@echo "$(BLUE)==> frontend-setup$(RESET)"
	@cd $(FRONTEND) && npm ci
	@echo "$(GREEN)frontend-setup done.$(RESET)"

.PHONY: frontend-dev
frontend-dev: ## Vite dev server
	@echo "$(BLUE)==> frontend-dev$(RESET)"
	@cd $(FRONTEND) && npm run dev

.PHONY: frontend-build
frontend-build: ## tsc + vite build + bundle budget
	@echo "$(BLUE)==> frontend-build$(RESET)"
	@cd $(FRONTEND) && npm run build
	@cd $(REPO_ROOT) && node scripts/check-bundle-budget.mjs
	@echo "$(GREEN)frontend-build passed.$(RESET)"

.PHONY: frontend-tests
frontend-tests: ## Vitest run
	@echo "$(BLUE)==> frontend-tests$(RESET)"
	@cd $(FRONTEND) && npm run test
	@echo "$(GREEN)frontend-tests passed.$(RESET)"

# ---- Desktop ----
.PHONY: desktop-setup
desktop-setup: ## npm ci (desktop)
	@echo "$(BLUE)==> desktop-setup$(RESET)"
	@cd $(DESKTOP) && npm ci
	@echo "$(GREEN)desktop-setup done.$(RESET)"

.PHONY: desktop-build
desktop-build: ## tsc -p tsconfig.json
	@echo "$(BLUE)==> desktop-build$(RESET)"
	@cd $(DESKTOP) && npm run build
	@echo "$(GREEN)desktop-build passed.$(RESET)"

.PHONY: desktop-tests
desktop-tests: ## Vitest run
	@echo "$(BLUE)==> desktop-tests$(RESET)"
	@cd $(DESKTOP) && npm test
	@echo "$(GREEN)desktop-tests passed.$(RESET)"

.PHONY: desktop-dist-win
desktop-dist-win: ## Build Windows NSIS installer
	@echo "$(BLUE)==> desktop-dist-win$(RESET)"
	@cd $(DESKTOP) && npm run dist:win
	@echo "$(GREEN)desktop-dist-win done. Installers in desktop/release/.$(RESET)"

# ---- E2E ----
.PHONY: e2e
e2e: ## Playwright smoke + Arabic + a11y
	@echo "$(BLUE)==> e2e$(RESET)"
	@cd $(FRONTEND) && npx playwright test e2e/smoke.spec.ts e2e/arabic.spec.ts e2e/a11y.spec.ts
	@echo "$(GREEN)e2e passed.$(RESET)"

.PHONY: e2e-visual
e2e-visual: ## Playwright visual regression
	@echo "$(BLUE)==> e2e-visual$(RESET)"
	@cd $(FRONTEND) && npx playwright test e2e/visual.spec.ts
	@echo "$(GREEN)e2e-visual passed.$(RESET)"

# ---- Full verification ----
.PHONY: verify
verify: backend-tests frontend-build desktop-tests ## Run full local merge gate (except e2e, for speed)
	@echo "$(GREEN)All core gates passed.$(RESET)"

.PHONY: verify-full
verify-full: ## Run full local merge gate including e2e
	@echo "$(BLUE)==> verify-full$(RESET)"
	@$(MAKE) backend-tests
	@$(MAKE) frontend-build
	@$(MAKE) desktop-tests
	@$(MAKE) e2e
	@echo "$(GREEN)verify-full passed.$(RESET)"

.PHONY: verify-no-e2e
verify-no-e2e: ## Full local merge gate minus e2e
	@echo "$(BLUE)==> verify-no-e2e$(RESET)"
	@$(MAKE) verify
	@echo "$(GREEN)verify-no-e2e passed.$(RESET)"

# ---- PostgreSQL ----
.PHONY: pg-smoke
pg-smoke: ## Run PostgreSQL smoke test
	@echo "$(BLUE)==> pg-smoke$(RESET)"
	@cd $(BACKEND) && $(PY) -m pytest tests/test_smoke_postgres.py -v
	@echo "$(GREEN)pg-smoke passed.$(RESET)"

# ---- Production ----
.PHONY: go-live
go-live: ## Run go_live_check.py against current config
	@echo "$(BLUE)==> go-live$(RESET)"
	@cd $(BACKEND) && $(PY) -m scripts.go_live_check --config ../config.yaml
	@echo "$(GREEN)go-live check passed.$(RESET)"

# ---- Logs ----
.PHONY: logs
logs: ## Print last 100 lines of desktop + backend logs
	@echo "$(BLUE)==> logs$(RESET)"
	@for f in $(REPO_ROOT)/backend/data/desktop.log $(REPO_ROOT)/backend/data/backend.log; do \
		echo ""; echo "--- $$f ---"; \
		tail -n 100 "$$f" 2>/dev/null || echo "(no log)"; \
	done

# ---- Cleanup ----
.PHONY: clean
clean: ## Remove build artifacts, caches, and generated files
	@echo "$(BLUE)==> clean$(RESET)"
	@find $(REPO_ROOT) -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
	@find $(REPO_ROOT) -name "*.pyc" -delete 2>/dev/null || true
	@find $(REPO_ROOT) -name "*.pyo" -delete 2>/dev/null || true
	@find $(REPO_ROOT) -name "*.pyd" -delete 2>/dev/null || true
	@rm -rf $(BACKEND)/.pytest_cache $(BACKEND)/.ruff_cache 2>/dev/null || true
	@rm -rf $(FRONTEND)/node_modules $(FRONTEND)/dist $(FRONTEND)/test-results 2>/dev/null || true
	@rm -rf $(DESKTOP)/node_modules $(DESKTOP)/dist $(DESKTOP)/release $(DESKTOP)/sidecar-dist 2>/dev/null || true
	@rm -rf $(REPO_ROOT)/frontend/tsconfig.tsbuildinfo $(REPO_ROOT)/backend/data/*.db* 2>/dev/null || true
	@rm -rf $(REPO_ROOT)/backend/backups/*.db.gz 2>/dev/null || true
	@echo "$(GREEN)clean done.$(RESET)"

.PHONY: reset
reset: clean ## Clean + reinstall all dependencies
	@echo "$(BLUE)==> reset$(RESET)"
	@$(MAKE) backend-setup
	@$(MAKE) frontend-setup
	@$(MAKE) desktop-setup
	@echo "$(GREEN)reset done.$(RESET)"

# ---- Shells ----
.PHONY: shell
shell: ## Open a backend shell
	@echo "$(BLUE)==> shell$(RESET)"
	@$(PY) -c "import IPython; IPython.start_ipython(argv=[])" 2>/dev/null || \
		$(PY) -i -c "import os; os.system('echo Backend shell ready')"

.PHONY: desktop-shell
desktop-shell: ## Open a desktop shell
	@echo "$(BLUE)==> desktop-shell$(RESET)"
	@cd $(DESKTOP) && npm run shell 2>/dev/null || echo "(no shell script defined)"

# ---- Docker ----
.PHONY: docker-up
docker-up: ## Start the full stack with docker-compose
	@echo "$(BLUE)==> docker-up$(RESET)"
	@cd $(REPO_ROOT) && docker compose up -d
	@echo "$(GREEN)docker-up started. API: http://127.0.0.1:8080, UI: http://127.0.0.1:5173$(RESET)"

.PHONY: docker-down
docker-down: ## Stop the full stack
	@echo "$(BLUE)==> docker-down$(RESET)"
	@cd $(REPO_ROOT) && docker compose down
	@echo "$(GREEN)docker-down done.$(RESET)"

# ---- Helpers ----
.PHONY: install-run
install-run: ## Install all dependencies (backend + frontend + desktop)
	@echo "$(BLUE)==> install-run$(RESET)"
	@$(MAKE) backend-setup
	@$(MAKE) frontend-setup
	@$(MAKE) desktop-setup
	@echo "$(GREEN)install-run complete.$(RESET)"

# PharmaCore development & verification tasks

.PHONY: help setup dev-backend dev-frontend dev-desktop build lint test test-backend test-frontend test-desktop verify safe-upgrade

PYTHON ?= backend/.venv/bin/python

help:
	@echo "Targets:"
	@echo "  make setup          Install backend, frontend, and desktop dependencies"
	@echo "  make dev-backend    Run FastAPI backend with auto-reload (port 8000)"
	@echo "  make dev-frontend   Run Vite frontend dev server (port 5173)"
	@echo "  make dev-desktop    Build and launch Electron desktop app"
	@echo "  make build          Build frontend + desktop production bundles"
	@echo "  make lint           Run ruff + TypeScript checks"
	@echo "  make test           Run backend, frontend, and desktop unit tests"
	@echo "  make verify         Run full verification gates (scripts/verify.sh --skip-e2e)"
	@echo "  make safe-upgrade   Backup database and run Alembic migrations safely"

setup:
	cd backend && python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
	cd frontend && npm ci
	cd desktop && npm ci

dev-backend:
	cd backend && PHARMACORE_DEMO_DATA=$${PHARMACORE_DEMO_DATA:-1} $(CURDIR)/$(PYTHON) -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

dev-frontend:
	cd frontend && npm run dev

dev-desktop:
	cd desktop && npm start

build:
	cd frontend && npm run build
	node scripts/check-bundle-budget.mjs
	cd desktop && npm run build

lint:
	ruff check backend
	cd frontend && npx tsc --noEmit
	cd desktop && npx tsc --noEmit

test-backend:
	cd backend && $(CURDIR)/$(PYTHON) -m pytest tests -q

test-frontend:
	cd frontend && npm run test

test-desktop:
	cd desktop && npm test

test: test-backend test-frontend test-desktop

verify:
	./scripts/verify.sh --skip-e2e

safe-upgrade:
	cd backend && $(CURDIR)/$(PYTHON) -m app.modules.platform.safe_upgrade

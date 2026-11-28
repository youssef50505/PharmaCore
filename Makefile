# PharmaCore development tasks

## Quick start
.PHONY: all dev test clean

all: dev

dev:
	@echo "Backend:"; cd backend && . .venv/bin/activate && uvicorn app.main:app --reload --port 8000
	@echo "Frontend:"; cd frontend && npm run dev
	@echo "Desktop:"; cd desktop && npm run electron

test:
	cd backend && . .venv/bin/activate && pytest -xvs
	cd frontend && npx vitest run
	cd desktop && npx vitest run

db:
	cd backend && . .venv/bin/activate && alembic upgrade head

db-down:
	cd backend && . .venv/bin/activate && alembic downgrade base

lint:
	cd backend && . .venv/bin/activate && ruff check .
	cd frontend && npx eslint src
	cd desktop && npx eslint src

install-hooks:
	cd backend && . .venv/bin/activate && pre-commit install
	cd frontend && npx husky install
	cd desktop && npx husky install

lint-staged:
	cd backend && . .venv/bin/activate && pre-commit run --all-files
	cd frontend && npx lint-staged
	cd desktop && npx lint-staged

# Environment setup
setup:
	cd backend && python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
	cd frontend && npm install
	cd desktop && npm install

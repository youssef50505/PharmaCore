# Contributing

شغل الفريق بالـ Pull Requests بس. Work happens in small pull requests.

See [docs/FACTORY.md](docs/FACTORY.md) for how work moves from issue to release, and [AGENTS.md](AGENTS.md) for AI agents.

## Rules

1. Branch from the latest `main`. Never push to `main`, never force push.
2. One topic per PR. Small is better: easy to review and easy to revert.
3. CI must be green (backend tests, frontend build, vitest, e2e) before merging. The Vercel check can fail for commit-author permission reasons and is not a code problem, see [docs/deployment-vercel.md](docs/deployment-vercel.md).
4. Every behaviour change comes with a test. Bug fixes come with a test that fails without the fix.
5. Do not change repository settings, branch rules or automation as part of a code PR.
6. Money: money columns are `Numeric` (`Money`/`Price` in `app/models.py`) and money maths goes through the `Decimal` helpers in `app/services.py`. A schema change on money columns needs owner approval first.
7. Permissions: add rules in `app/permissions.py` only, never inline `if role == ...` in a router.
8. Every user-visible string needs Arabic and English. Check the Arabic page in a real browser (RTL, digits, signs).
9. Version: one number for the whole product. `backend/app/main.py` (`version=`), `frontend/package.json` and
   `desktop/package.json` move together, and `backend/tests/test_version_consistency.py` fails if they drift.
   The current version is 2.0.0.
10. `main` is protected on `youssef50505/PharmaCore`: a pull request is required, force pushes and deletions are
    blocked, and the checks `backend`, `frontend`, `frontend-tests` and `desktop` must pass. `postgres-smoke` and
    `e2e` run on every push but are not required yet.

## Branch names

`feat/<topic>`, `fix/<topic>`, `docs/<topic>`, `test/<topic>`, `ux/<topic>`.

## Commit messages

Short imperative sentence: `finance: add expense filters`. Prefix with the area.

## Run the checks locally

```bash
cd backend && python -m pytest tests -q   # or: ./scripts/verify.sh
cd ../frontend && npm run build && npm run test
```

Backend tests run in one pytest process, like CI. `backend/tests/conftest.py` binds one throwaway database and resets shared state before every module (see docs/TESTING.md).

## Pull request description

Say what changed, why, how you tested it, and attach an Arabic screenshot for UI changes. The template pre-fills this.

## Security

Do not open public issues for vulnerabilities and never commit secrets, `.env` files or database files. See [docs/security-production.md](docs/security-production.md).

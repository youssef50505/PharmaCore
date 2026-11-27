# Repo review and findings (مراجعة الريبو)

ملخص بالعربي: الريبو سليم في الأساس (CI شغال، اختبارات كتير، وثائق عربي كويسة). الناقص هو التشغيل الاحترافي حوالين الكود: ملف build متتبع بيعمل تعارضات، مفيش lint، مفيش حماية للـ main، مفيش ترحيلات قاعدة بيانات، والفلوس كانت Float في أماكن (اتحلّت: `0011` و`0012`). الجدول تحت مرتب بالأولوية، وكل بند فيه مين ينفذه.

Reviewed on `main` at the time of writing. Items marked **owner** need a decision or a setting only the repo owner can change. Items marked **PR** are small changes proposed as separate pull requests.

## P0: fix first

| # | Finding | Why it matters | Action |
| - | - | - | - |
| 1 | ~~`frontend/tsconfig.tsbuildinfo` is tracked in git~~ (done: untracked, already in `.gitignore`) | Changes on every build, causes merge conflicts between PRs and noisy diffs | **PR**: `git rm --cached` it once open PRs have merged (it is already in `.gitignore`) |
| 2 | `main` has no branch protection (cannot verify from here, we have no admin rights) | Direct pushes, red CI merges | **owner**: require a PR and green CI (backend, frontend, frontend-tests, e2e, postgres-smoke) before merge |
| 3 | Vercel check is red on every commit: commits are authored by `Instinct Agent <agent@instinct.com>`, which is not a member of the Vercel team | Hides real failures, blocks previews | **owner**: add the author to the Vercel team or disable the check on PRs |
| 4 | ~~Money columns are `Float` in several tables (for example `Expense.amount`) while logic uses `Decimal`~~ (done: `0011_money_numeric` and `0012_money_numeric_rest`) | Rounding drift in totals | **done** - the columns are `Numeric(14,2)` / `Numeric(14,4)` now, see [migrations.md](migrations.md) |
| 5 | Demo accounts and passwords are the default | A deployment that forgets `PHARMACORE_DEMO_DATA=0` ships known passwords | **PR**: log a loud warning at startup when demo data is on and `DATABASE_URL` is not SQLite |

## P1: should do soon

| # | Finding | Action |
| - | - | - |
| 6 | No migration tool. Schema upgrades are ad hoc code in `main.py` | Adopt Alembic with a baseline migration. Needed before the Decimal change. |
| 7 | No linter or formatter (no ruff, eslint, prettier) and no pre-commit | Add ruff and eslint to CI as non-blocking first, then block on new errors |
| 8 | Backend tests must run one file per process because each file sets its own database before importing the app. Slow and unusual | Move to a shared `conftest.py` with a per-test database fixture, then run `pytest backend/tests` once |
| 9 | No dependency automation or audit | Add Dependabot (pip, npm, actions) and `npm audit` / `pip-audit` as a weekly job |
| 10 | No LICENSE | **owner**: choose, tracked in [OWNER-DECISIONS.md](OWNER-DECISIONS.md) item 1. For a private commercial product, a proprietary "all rights reserved" notice is the usual choice |
| 11 | ~~Version drift: API reported 1.0.1, `package.json` 1.0.0, README said v1.0~~ | Done: everything is 2.0.0 and `backend/tests/test_version_consistency.py` fails on drift |
| 12 | ~~`docs/setup-local.md` told people to run `pytest tests/` as one command~~ | Done: now the per-file loop |
| 13 | ~~`frontend/screenshot*.mjs` hard-coded `/downloads` and the admin password~~ | Done: moved to `frontend/qa/`, output defaults to the current folder, password from `PHARMACORE_QA_PASSWORD` |
| 14 | Only a Windows start script | Add `start.sh` or a `Makefile` with `make dev`, `make test` |

## P2: nice to have

| # | Finding | Action |
| - | - | - |
| 16 | Large files: `routers/admin.py` (about 90 KB), `routers/core.py`, `pages/POSPage.tsx` | Split by feature, see the move plan below |
| 17 | No Docker setup | `docker-compose.yml` with PostgreSQL, API and UI for a one-command demo and for production parity |
| 18 | Two `vercel.json` files and a serverless entry (`backend/index.py`) | Document clearly that Vercel is preview only, hosted production needs PostgreSQL |
| 19 | Fonts (DejaVu, about 1.4 MB) are committed for PDF Arabic output | Fine, but add a `NOTICE` with the font license |
| 20 | `docs/` is Arabic only | Keep Arabic as the main language. Add `docs/README.md` as an index |
| 21 | No `SECURITY.md` | Add a short note on how to report a vulnerability privately |
| 22 | Frontend bundle is one large chunk (Vite warns) | Route-level code splitting with `React.lazy` |
| 23 | CORS default includes `localhost:3000` | Remove if nothing uses it |
| 24 | No error tracking or structured logs | Add request id logging, optionally Sentry |

## Added in this PR (docs and tooling only)

README rewrite (Arabic and English quick start, configuration, architecture, tests, screenshots), `CONTRIBUTING.md`, pull request and issue templates, `CODEOWNERS`, `.env.example`, `.editorconfig`, `backend/requirements-dev.txt`, stronger `.gitignore`, and this document.

`CODEOWNERS` has an effect only when branch protection requires code owner review (finding 2).

## Proposed file moves (not done, they would conflict with open PRs)

Do these one at a time, each as its own PR, only when no open PR touches the files:

1. `git rm --cached frontend/tsconfig.tsbuildinfo` (finding 1).
2. `frontend/screenshot*.mjs` to `frontend/qa/` (finding 13).
3. Split `routers/admin.py` into `finance.py`, `reports.py`, `backup.py`, `settings.py`, `employees.py`, keeping URLs identical so the tests do not change.
4. Split `routers/core.py` into `auth.py`, `medicines.py`, `sales.py`. Medicines and POS belong to the teammate, so coordinate first.
5. Split `POSPage.tsx` into components (cart, payment, receipt). Same owner rule.

Each split is a pure move with no behaviour change; run the full CI and compare the OpenAPI schema before and after (`/openapi.json` must be identical).

# QA test plan and release gate

Owner: QA lead. Independent of the area lanes by design: QA finds, judges and reports; the lanes fix.
This document is the contract for what "tested" means on PharmaCore and the checklist that has to pass
before the product is put in front of a real pharmacy.

Related: the CRUD matrix (#1448), the coverage matrix (#1461), `docs/TESTING.md`
(how to run each gate), `docs/qa/*-test-cases.md` (page-level manual cases).

## 1. What "tested" means here

A test proves a behaviour when breaking the behaviour makes the test fail. Four shapes look green and
prove nothing. Every one of them has already cost this repo a defect:

1. **A tie between two views of the same number.** Two report builders reading the same rows always agree.
   `tests/test_daily_profit_ledger_tie.py` compares the export to the analytics summary and never reads the
   ledger. A report only counts as tied when it is compared to the books (`/api/ledger/trial-balance`).
2. **A fixture that avoids the case that breaks.** `test_accounting_rules.py:104` ties the P&L to the trial
   balance on a month built from sales rows only: no expense, no cash-out, no drawer variance. The tie holds
   in the test and broke in production (#1416: P&L 75.00 vs trial balance 72.00).
3. **A wait that can return before the thing it waits for exists.** PR #1446: the test waited for the
   "pending price" mark to disappear, which is true before the mark is ever painted, so it pressed F9 on an
   unpriced line. Green alone, red under load. Any wait must be on the event the stub or the server actually
   sent, not on the absence of a marker.
4. **A client that re-implements the server's arithmetic and is only compared to hand-computed numbers.**
   `frontend/src/modules/pos/lib/posMath.ts` rounds money in floating point next to the server's Decimal
   rules. Three divergence defects in two days (#1410, #1411, #1415) came from exactly this seam.

## 2. How to run everything

```bash
make verify                                  # backend pytest, frontend tsc+vitest+build, desktop tests
./scripts/verify.sh                          # every gate incl. e2e smoke/arabic/a11y and visual baselines
PHARMACORE_TEST_PG=postgresql+psycopg2://postgres@localhost:55432/pharmacore_suite \
  ./scripts/verify.sh                        # the whole suite on PostgreSQL as well
cd frontend && CI=true E2E_DATABASE_URL=sqlite:////tmp/pharmacore-e2e.db npx playwright test
```

CI runs the same set: eighteen jobs on a pull request and on main (`ci.yml`): tip-guard, superseded,
secret-scan, migration-head, dependency-audit, backend-312, backend-313, backend-py312, frontend,
frontend-tests, desktop, desktop-resilience, e2e, postgres-suite, postgres-migration-drill,
postgres-api-soak, compose-smoke, nightly-report, plus nightly (restore drill with ledger totals,
pip-audit, npm audit).

## 3. Coverage by module

The module-by-module matrix is kept as an issue (linked above) so the lanes can comment on it. Summary:
every one of the 293 API routes is referenced by at least one test; about 690 backend test files, 259 frontend
test files, 33 Playwright specs and 39 desktop unit files exist. Breadth is good. What is thin is proof:
the money ties, the client/server seam, the Arabic text of refusals, and the Windows install and upgrade
path.

## 4. Rules a new test must follow

- A bug fix ships with a test that fails without the fix. Show that failure in the PR.
- A money test asserts exact piaster amounts, never `> 0` or `almost equal` with a wide tolerance.
- A test that needs a document type (invoice, PO, return) asserts the money totals on both sides of the
  document, not only the status code.
- Never assert "one of (200, 400)": that hides a missing gate. Assert the one status the rule allows.
- A UI test waits for the event (request sent, element rendered from data), never `waitForTimeout`, and never
  wraps the assertion in `if (await ...isVisible())` - that turns the assertion into an optional step.
- A test may mock the outside world (subprocess, clock, network), never the function under test.
- A new error code ships with its Arabic and English sentence in the same PR, or the build fails.

## 5. The release gate

Run once per release candidate, in this order. `A` = automated (CI or one command), `M` = manual,
`N` = not covered today (a gap, listed with the issue that owns it).

### 5.1 Build and suites

| # | Item | How | Status |
|---|---|---|---|
| RG-01 | Backend suite on SQLite, py3.12 and py3.13 | CI `backend-312`, `backend-313` | A |
| RG-02 | Backend suite on PostgreSQL, every shard | CI `postgres-suite` on main | A |
| RG-03 | Alembic: fresh build, populated upgrade, v2.0.1 -> head | CI `postgres-migration-drill` | A |
| RG-04 | Frontend typecheck, vitest, production build, bundle budget | `cd frontend && npx tsc -b && npm run test && npm run build` | A |
| RG-05 | Desktop build, unit tests, packaging assets | CI `desktop` | A |
| RG-06 | Desktop resilience: upgrade drill, engine kill/restart, single instance | CI `desktop-resilience` (Electron under xvfb) | A |
| RG-07 | e2e: smoke EN, Arabic/RTL core flow, keyboard a11y, visual baselines | `./scripts/verify.sh` | A |
| RG-08 | Restore drill with ledger totals | nightly `Restore drill with ledger totals` | A |
| RG-09 | Secrets scan, dependency audit, image scan and SBOM | CI `secret-scan`, `dependency-audit`, and the separate `image-scan.yml` workflow | A |
| RG-10 | Go-live configuration check | `python backend/scripts/go_live_check.py` | A |

### 5.2 Windows machine (the product ships as an .exe)

| # | Item | Status |
|---|---|---|
| RG-11 | Installer on a clean Windows 11 PC: install, first run, wizard, login | N (#200) |
| RG-12 | Thermal printer: Arabic receipt, correct totals, no cut-off lines | N (#200) |
| RG-13 | Barcode scanner: scan into the till, GS1 and plain codes | N (#200) |
| RG-14 | Cash drawer opens from the till and the shift close | N (#200) |
| RG-15 | Auto-update: install v2.0.x, publish a new version, update in place, data intact | N (#200) |
| RG-16 | Rollback: reinstall the older version over the newer one with data (`docs/reinstall-old-version.md`) | N (#200) |

### 5.3 A full day at the counter (manual, one sitting, ~2 hours)

| # | Item | Status |
|---|---|---|
| RG-17 | Open shift -> cash, card, wallet, split sale -> credit sale -> hold/resume -> return (cash and credit) -> close shift -> daily closing -> drawer handover | M |
| RG-18 | Purchasing: PO -> full and partial receipt -> supplier payment -> aging | M |
| RG-19 | Stock count -> variance approval -> expiry disposal -> recall | M |
| RG-20 | Insurance: policy -> insured sale -> claim -> settlement into a named drawer | M |
| RG-21 | Payroll: attendance -> month run -> payslip -> advance | M |
| RG-22 | Exports: Arabic PDF and Excel open with correct RTL and piaster amounts | M |
| RG-23 | Roles: owner, pharmacist, assistant, delivery each walk their menu and are refused the rest | M |

### 5.4 Money reconciliations (the numbers must agree across the product)

| # | Item | Status |
|---|---|---|
| RG-24 | P&L vs trial balance for a month that contains a drawer variance and an expense (P&L net -30.00 against ledger -30.00, drawer_variance 8.00 as its own line, difference 0.00, at `c42e9ddd`) | A + M (#1565) |
| RG-25 | Shift drawer: expected vs counted, variance booked exactly once | A + M |
| RG-26 | Customer debt: card balance = statement total = ledger receivable | A + M |
| RG-27 | Supplier payable = aging total = ledger payable | A + M |
| RG-28 | VAT return = P&L tax line = ledger 2100 | A |
| RG-29 | Insurance outstanding = claims - settlements = ledger | A + M |
| RG-30 | Till total = server total for the same basket (every discount, tax and wallet-fee case) | N (#1410, #1411, #1415) |

### 5.5 Arabic and RTL

| # | Item | Status |
|---|---|---|
| RG-31 | Every screen in Arabic at 1280x800 and 390x844, no clipped text, no mixed direction | M |
| RG-32 | No refusal reaches the counter in English (101 codes, 42 reachable, per #1420) | N (#1420) |
| RG-33 | Arabic-Indic digits accepted in search and money inputs; Arabic decimal mark in imports | A + M |
| RG-34 | Visual baselines regenerated and reviewed after any intentional UI change | A |

### 5.6 Backup and restore (owner-driven, on the pharmacy machine)

| # | Item | Status |
|---|---|---|
| RG-35 | Nightly backup lands off-machine, encrypted, and the owner can list it | A + M |
| RG-36 | Restore into a clean install: data back, old passwords work, sessions dead | M |

### 5.7 Production mode (what a customer's install actually runs)

| # | Item | How | Status |
|---|---|---|---|
| RG-37 | Built frontend served as built, backend under uvicorn without reload, PostgreSQL, no `PHARMACORE_DEMO_DATA`, `PHARMACORE_STRICT_CONFIG=1` | CI `compose-smoke` - not a required check yet (#1539) | N (#1539) |
| RG-38 | Migrations from empty to head, then the app boots against the migrated database | `alembic upgrade head` on a clean PostgreSQL, then `/api/health` and one login | A |
| RG-39 | Arabic PDF and Excel export open with real data, piaster amounts intact, on the production configuration | day sheet export, both formats, after a real sale and return | A + M |
| RG-40 | A full write day on the production stack: login, medicine, batch, sale, return, drawer cash-out, close short, day sheet, trial balance, P&L | scripted against the production configuration (#1539) | A (#1539) |

A page that renders is not a page that works. RG-37 and RG-40 prove the write path - a sale that
reaches the ledger, a return that reverses it, a drawer that closes short and books the shortage -
not a 200 on a GET.

## 6. Defect severity

- **P0** stops a release: money wrong or lost, a sale impossible, data loss, a security hole.
- **P1** money or stock wrong in a real scenario, or a whole flow unusable with no workaround.
- **P2** a flow broken with a workaround, or a wrong number on a report the owner reads.
- **P3** cosmetic, wording, docs, or a test-quality gap with no user-visible effect yet.

A defect report carries: steps, expected, actual, the evidence (request/response, screenshot, test name),
severity, and the module. Test-quality defects name the test file and line and say what breaks the test.

## 7. Cadence

- The gate is re-run for every release candidate; the result is posted with the release.
- The coverage matrix is updated when a module's tests change materially, and reviewed weekly.
- QA reports a scorecard: modules covered, defects open by severity, and the three weakest places.

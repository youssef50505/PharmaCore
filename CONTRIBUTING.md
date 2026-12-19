# Contributing

شغل الفريق بالـ Pull Requests بس. Work happens in small pull requests.

See [docs/FACTORY.md](docs/FACTORY.md) for how work moves from issue to release, and [AGENTS.md](AGENTS.md) for AI agents.

## Rules

1. Branch from the latest `main`. Never push to `main`, never force push.
2. One topic per PR. Small is better: easy to review and easy to revert.
3. CI must be green (backend tests, frontend build, vitest, e2e) before merging. The Vercel check can fail for commit-author permission reasons and is not a code problem, see [docs/deployment-vercel.md](docs/deployment-vercel.md).
4. Every behaviour change comes with a test. Bug fixes come with a test that fails without the fix.
5. Do not change repository settings, branch rules or automation as part of a code PR.
6. Money: money columns are `Numeric` (`Money`/`Price` in `backend/app/models/base.py`) and money maths goes through the `Decimal` helpers in `backend/app/shared/services.py`. A schema change on money columns needs owner approval first.
7. Permissions: add rules in `backend/app/core/permissions.py` only, never inline `if role == ...` in a router.
8. Every user-visible string needs Arabic and English. Check the Arabic page in a real browser (RTL, digits, signs).
9. Version: one number for the whole product. `backend/app/main.py` (`version=`), `frontend/package.json` and
   `desktop/package.json` move together, and `backend/tests/test_version_consistency.py` fails if they drift.
   The current version is 2.0.13 (check `frontend/package.json`; the three files move together).
   An **API-contract change** - a field that becomes required, a renamed field, a changed response shape - bumps
   `minor`, never `patch`. A LAN terminal compares `major.minor` with the server's `/api/health` `version` and
   refuses the till's writes across a minor difference (`desktop/src/server/versionGate.ts`). A `patch` release is
   contract-free by that rule, which is why a 2.0.10 terminal may sell against a 2.0.11 server.
10. `main` is protected on `youssef50505/PharmaCore`: a pull request is required, force pushes and deletions are
    blocked, and the checks `backend (py3.12)`, `frontend`, `frontend-tests` and `desktop` must
    pass. `backend (py3.12)` is a fan-in over the suite shards, so a failing shard leaves that check skipped. The
    Python 3.13 shards run on `main` and nightly and report their own results; there is no py3.13 fan-in. The
    PostgreSQL jobs (`postgres-suite`, `postgres-migration-drill`, `postgres-api-soak`) and `e2e` run on every push
    but are not required yet.

11. A guard on a money path covers **every** route that does the same thing, not the one whose name is obvious.
    To a cashier, `POST /api/sales` and `POST /api/sales/{id}/returns` are the same act - money and stock move in one
    direction or the other - and so are `POST /api/returns`, `.../refund`, `.../delivery/remit` and
    `/api/customers/{id}/payments`. Both guards are built that way: the LAN version gate
    (`desktop/src/server/loopback.ts`) and the idempotency list (`backend/app/core/idempotency.py`). The version gate
    missed the return-against-an-invoice path until 2026-12-12, so a terminal on an incompatible build could not sell
    but could still refund money out of the drawer. A new route that moves money, stock or the document behind them
    goes into both lists in the same PR, and `backend/tests/test_idempotency_route_coverage.py` fails when it is
    missing from the second one.

## Arabic message register

Error messages and screen copy are **Egyptian colloquial**, not Modern Standard Arabic. That is the product's voice,
and it is deliberate: measured on main (2026-12-08) the colloquial markers dominate the catalogue by an order of
magnitude - «مش» 253, «مفيش» 156, «اللي» 91, «حاجة» 29, «دلوقتي» 28, «عشان» 25, «كده» 23 - against «يجب» 13,
«لا يمكن» 21, «يرجى» 3, «يتطلب» 1, across `frontend/src` and `backend/app`.

Headings, labels and document titles are formal («إيصال مرتجع»); sentences a person reads at the counter are
colloquial («الإيصال الإلكتروني مقبول من الإعدادات، الورقة دي مش فاتورة إلكترونية»). That split is the rule, not a
contradiction. Write a new message in the register of the screen it appears on, and do not start a rewrite of the
catalogue: it is 400+ lines in two trees, and a half-finished pass leaves the product in two registers at once.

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

`conftest.py` loads under **pytest only**, and it is what sets `PHARMACORE_DEMO_DATA=1`. A module that is also run with `python -m unittest` - a single file, a shard, a `-k` selection - must set that flag itself (`os.environ["PHARMACORE_DEMO_DATA"] = "1"` before the app is imported), or it runs against an empty database and passes or fails for a reason that has nothing to do with the code. A test written for pytest (module-level fixtures, plain functions) also collects **zero** tests under unittest instead of failing loudly.

## Pull request description

Say what changed, why, how you tested it, and attach an Arabic screenshot for UI changes. The template pre-fills this.

## Moving code between modules

A pure move keeps behaviour identical: the function bodies move unchanged, and the old module re-exports every public
name (`# noqa: F401`) so callers keep importing from where they always did.

Before pushing a move, grep for every string that names the old module, not only its imports:

```bash
grep -rn "app\.shared\.services\." backend/tests backend/app
```

A test that does `mock.patch("app.shared.services.IS_SQLITE", False)`, or that replaces a class on the module
(`services.RtlParagraph = Probe`), reaches the old module only. Once the moved code reads that name from its new
module, the patch silently misses, and the test either fails or passes while testing nothing. Repoint exactly those
strings at the new module, leave every assertion as it is, and list each one in the PR body so a reviewer can see the
move prove itself.

## Security

Do not open public issues for vulnerabilities and never commit secrets, `.env` files or database files. See [docs/security-production.md](docs/security-production.md).

## Release gates

Three rules decide whether a release may go out. They are gates, not preferences: a release that breaks one is
held, however small the change looks.

1. **A new error code ships in all three tabs at once.** `backend/app/core/error_codes.py` (the diagnostic),
   `frontend/src/shared/api/errorMessages.ts` (the line the cashier reads) and `docs/architecture/api-overview.md`
   (the contract). A code in the first and third but not the second reaches the counter as an English wall, and
   the person at the counter cannot tell the customer what is wrong.
2. **The terminal's version gate and the server's `version` field ship together, the server first.** `/api/health`
   announces `version` (and does so in the 503 as well). A gate that reaches a terminal before the servers it talks
   to announce a version stops every LAN terminal, because a missing version reads as "blocked" by design - the
   outage the gate exists to prevent, inverted.
3. **The client and the engine are built from the same commit.** `backend/tests/test_version_consistency.py`
   refuses drift (backend equal to frontend, the desktop may carry `X.Y.Z-rcN`), `auto-release.yml` tags from
   `desktop/package.json`, and `desktop-release.yml` refuses a tag that does not match. A LAN terminal must also
   run the same release as the server it is pointed at.

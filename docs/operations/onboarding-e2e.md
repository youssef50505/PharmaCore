# First-customer onboarding path (Arabic, fresh PostgreSQL, no demo data)

`frontend/e2e/onboarding-journey.spec.ts` walks what a new pharmacy owner does on an empty install, in the Arabic UI:

1. Setup wizard step 1: pharmacy and first branch. Step 2: owner account. Step 3: currency, tax, working hours.
2. Owner dashboard with the "ابدأ من هنا" card (0 of 5 done).
3. Employees page: add a pharmacist and an assistant, each with a role, salary and the one branch.
4. Shifts page: open the first shift with 500 as opening cash.
5. Server-side checks: roles and branch are what was typed, the shift's opening cash is 500, and an assistant gets 403 on
   owner-only endpoints (data-integrity, creating an admin).

Screenshots of every step are in `docs/screenshots/onboarding-ar/` (01 to 09).

## Run it

The spec skips itself unless the backend has an empty database and demo data off.

```
cd frontend
E2E_DATABASE_URL='postgresql+psycopg2://user@host/fresh_db' E2E_DEMO_DATA=0 \
E2E_SHOTS_DIR=/tmp/onb-shots CI=true npx playwright test e2e/onboarding-journey.spec.ts
```

`E2E_DEMO_DATA` defaults to 1 (the demo suite), so the other specs are unchanged. Use a database that has never been
started, because the first user row ends setup for good.

## Result (Nov 2026, PostgreSQL 16, fresh database)

Passes. No owner-side bug found. Notes for the owner-side polish list, none blocking:

* Money uses Arabic-Indic digits (٥٠٠٫٠٠ ج.م) but counts and step numbers use Western digits (0, 5 من 5, 1-5). Pick one style.
* The branch picker shows "جميع الفروع" even when the pharmacy has a single branch.
* The wizard does not ask for opening cash; it is entered when the first shift is opened (step 4), which is where the
  "ابدأ من هنا" card sends the owner.
* Gaps in the medicines, stock, POS and customers areas found on the same walk are in docs/teammate-handoff.md.

# Teammate handoff (found in the first-time owner walk on a fresh Postgres DB)

Items in other lanes. Nothing here was changed in code.

## 1. Medicines page: empty pharmacy looks like a search miss
- `frontend/src/pages/MedicinesPage.tsx:463` shows "لا توجد أدوية مطابقة للبحث" even when the pharmacy has zero medicines and no filter is set.
- Suggested fix: when there is no search text, no filter and the list is empty, show "لسه مفيش أدوية. ضيف أول دوا أو استورد ملف CSV" (EN: "No medicines yet. Add your first one or import a CSV.") with the Add and CSV import buttons. Keep the current text for a real search miss.

## 2. First invoice is INV-<year>-1061
- `backend/app/routers/core.py:1090`: `next_sequence_number(db, "invoice", start_at=1060)`. The 1060 matches the demo data. A real new pharmacy gets 1061 as its first invoice, which looks odd and reveals the demo offset.
- `backend/app/services.py:56`: the counter starts at `start_at` and then adds 1.
- Suggested fix: use `start_at=1060` only when demo data is on (`seed_mod._demo_enabled()` or invoices already exist), else `start_at=0` so the first number is 1. Existing databases keep their counter row, so nothing changes for them.

## 3. `POST /api/users` without `branch_id` returns 400
- The UI always sends `branch_id`, so only API callers hit it. Suggested fix: default to the creator's branch when the pharmacy has one branch. Low priority.

## 4. Sales are accepted with no open shift, so they miss every shift closing (bigger, POS/shifts owners)
- Reproduced on fresh Postgres: with no open shift, an assistant posted `POST /api/sales` and got INV-2026-1064. Shift figures (`GET /api/shifts/current`, close, handover) come from the shift time window, so a sale outside any shift is in no drawer count and no daily closing. The cash is real but nobody counts it.
- The POS page shows no "no open shift" warning (nothing found by searching `frontend/src` for it).
- Suggested fix, owner's choice: (a) POS shows a clear banner "مفيش شيفت مفتوح" with an Open shift button, or (b) the server rejects cash sales without an open shift in that branch (409 `no_open_shift`), or (c) both. (a) is safe and small.

## 5. Stale error text when opening a shift
- `backend/app/routers/shifts.py:253` says only the owner, shift manager or pharmacist opens a shift, but `close_shift`/open is allowed for every working role since #120 (`backend/app/permissions.py:75`). The message is only reached when an owner override denies it, so say "you do not have permission to open a shift" instead.

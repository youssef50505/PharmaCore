# Review: sales, POS, returns, shifts, cash-out

Slice: `routers/core.py` sales section (create_sale, serialize, list, refund, receipt PDF), `routers/returns.py`,
`routers/shifts.py` (shifts, handover, close, cash-out and cash-out requests), `permissions.py`, and the parts of
`services.py` these flows call. `sessions.py`, `session_hours.py` and the rest of `services.py` are in `backend-core.md`.
Status: reviewed = read in full. Left = reason given.

| File / area | Reviewed | Findings | Fixed / left |
|---|---|---|---|
| core.py `create_sale` | yes | any `payment_method` text was accepted; a credit sale with no customer booked revenue with no cash and no debt; `amount_paid`, discounts and quantity had no upper bound (1e15 passed); box-line discount split rounded per batch, so item lines could differ from the invoice by a cent; expiry checks used `date.today()` | fixed: method whitelist, credit needs a customer, `MAX_MONEY` and quantity caps, last batch takes the rounding rest, `clock.today()` (tests: `test_sales_validation.py`) |
| core.py receipt PDF | yes | another branch's sale could be opened by id | fixed on main by the core review (404 through `in_own_branch`) |
| core.py list / serialize / refund | yes | clean | - |
| core.py invoice numbers | yes | numbering starts at INV-year-1061 | left: already in `teammate-handoff.md` item 2 |
| core.py wallet fee on returns | yes | the wallet fee is not refunded | left: business rule, owner decision |
| returns.py | yes | return invoice: `unit_price` and `quantity` unbounded; expiry used `date.today()` | fixed: caps (`test_drawer_by_person_edges.py`); `clock.today()` and return helpers landed on main from teammates |
| shifts.py `_by_person` | yes | counted other branches' cash supplier payments; left out cash returns, so per-person net did not match expected cash | fixed on main by a teammate (8ae3796); this branch adds a regression test (`test_drawer_by_person_edges.py`) |
| shifts.py open / close / handover / current | yes | shift branch checks answer 403, `docs/branch-scoping.md` says 404; `db.query(User).get` is legacy | left: changing the status code breaks the frontend messages; no data risk |
| shifts.py cash-out, void, requests, approve, reject, cancel | yes | clean: limit counts paid and pending, duplicate clicks return the first record, approve and reject lock the row | - |
| permissions.py | yes | `manage_drawer` and `see_shift_figures` are not in `CAPABILITIES`, so per-employee overrides for them are dropped when read; role names hard-coded as `"admin"` | left: needs the role migration (on hold) |
| services.py (money, FEFO, tablets) | yes | `date.today()` fixed by the core review (PR #461); rest clean | - |

Refactors: none. The sales section of `core.py` is one long function (`create_sale`); splitting it is a larger
change than this review window allows, and its behavior is now pinned by tests, so it is safe for a later PR.

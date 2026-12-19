# Authorization of every write route that has no role gate at the route

Measured on `b7114e3f` with `tests/test_route_gate_lint.py`, which is the machine-readable copy of this page.

## The result

**48 write routes (POST/PUT/PATCH/DELETE) carry no role gate where they are declared. None of them is open.** Of the 48:
**39 keep their gate in the service layer** (`is_owner`, `has_role`, `_require_staff`, `_owner_write`, `can_close_shift`,
`can_manage_drawer`, a scoped query), **6 are protected by a state rather than by a gate**, and **3 are pre-auth by
definition** (login, logout, change-password).

So the headline number is misleading in both directions. It is not 48 holes: this codebase puts its authorization one
layer down, consistently, using the same handful of helpers. And it is not safe either: nothing stopped a 49th route
from being added without a guard, because the guard normally lives where a new route's author is not looking.

## The table

| Route | Where | Gate | Verdict | Why it is safe |
| --- | --- | --- | --- | --- |
| `POST /api/auth/change-password` | `app/modules/auth/api/auth_api.py:26` | `requires` | pre-auth | requires the current password, so it cannot be used on someone else's session |
| `POST /api/auth/login` | `app/modules/auth/api/auth_api.py:21` | `pre-auth` | pre-auth | pre-auth by definition: it is how a caller gets a token (rate limited in core/security) |
| `POST /api/auth/logout` | `app/modules/auth/api/sessions_api.py:26` | `acts` | pre-auth | acts on the caller's own token |
| `DELETE /api/cash-out-requests/{request_id}` | `app/modules/pos/api/shifts.py:153` | `the` | gated | the requester or the owner (cash_out.cancel_cash_out_request) |
| `POST /api/cash-out-requests/{request_id}/approve` | `app/modules/pos/api/shifts.py:141` | `is_owner` | emergent | is_owner in cash_out.approve_cash_out; a request exists only for a non-owner (test_cashout_request_never_owner_1868) |
| `POST /api/cash-out-requests/{request_id}/reject` | `app/modules/pos/api/shifts.py:147` | `is_owner` | gated | is_owner in cash_out.reject_cash_out |
| `POST /api/customers` | `app/modules/customers/api/customers_api.py:42` | `has_role(admin` | gated | has_role(admin, pharmacist, cashier) in customers_service.create_customer |
| `POST /api/customers/merge` | `app/modules/customers/api/customers_api.py:58` | `_require_admin` | gated | _require_admin in customers_merge.merge |
| `POST /api/customers/merge/preview` | `app/modules/customers/api/customers_api.py:51` | `_require_admin` | gated | _require_admin in customers_merge.preview |
| `PUT /api/customers/{customer_id}` | `app/modules/customers/api/customers_api.py:65` | `has_role(admin` | gated | has_role(admin, pharmacist, cashier) in customers_service.update_customer |
| `DELETE /api/customers/{customer_id}` | `app/modules/customers/api/customers_api.py:76` | `has_role(admin` | gated | has_role(admin, pharmacist) in customers_service.delete_customer |
| `POST /api/customers/{customer_id}/payments` | `app/modules/customers/api/customers_api.py:101` | `_require_staff` | gated | _require_staff + own branch + open shift in account_service.record_payment |
| `POST /api/customers/{customer_id}/policies` | `app/modules/pos/api/insurance_api.py:50` | `_require_owner` | gated | _require_owner in insurance_service.create_policy |
| `POST /api/customers/{customer_id}/write-off` | `app/modules/customers/api/customers_api.py:111` | `is_owner` | gated | is_owner in account_service.write_off_debt |
| `POST /api/drivers` | `app/modules/customers/api/customers_api.py:160` | `has_role(admin` | gated | has_role(admin, pharmacist) in customers_service.create_driver |
| `POST /api/drivers/sync` | `app/modules/customers/api/customers_api.py:155` | `has_role(admin` | gated | has_role(admin, pharmacist, cashier) in customers_service.sync_drivers (the till refreshes on load) |
| `PUT /api/drivers/{driver_id}` | `app/modules/customers/api/customers_api.py:165` | `has_role(admin` | gated | has_role(admin, pharmacist) in customers_service.update_driver |
| `POST /api/insurance/companies` | `app/modules/pos/api/insurance_api.py:23` | `_require_owner` | gated | _require_owner in insurance_service.create_company |
| `PUT /api/insurance/companies/{company_id}` | `app/modules/pos/api/insurance_api.py:28` | `_require_owner` | gated | _require_owner in insurance_service.update_company |
| `POST /api/insurance/companies/{company_id}/settlements` | `app/modules/pos/api/insurance_api.py:40` | `_require_owner` | gated | _require_owner in insurance_service.settle |
| `PUT /api/ledger/opening-balances` | `app/modules/finance/api/ledger_api.py:66` | `_owner_write` | gated | _owner_write in ledger_service.set_opening_balances_flow |
| `POST /api/ledger/opening-balances/parties` | `app/modules/finance/api/ledger_api.py:78` | `_owner_write` | gated | _owner_write in ledger_service.post_party_openings_flow |
| `POST /api/ledger/opening-balances/parties/correct` | `app/modules/finance/api/ledger_api.py:86` | `_owner_write` | gated | _owner_write in ledger_service.correct_party_opening_flow |
| `POST /api/ledger/periods/{month}/close` | `app/modules/finance/api/ledger_api.py:105` | `_owner_write` | gated | _owner_write in ledger_service.close_period_flow |
| `POST /api/ledger/periods/{month}/reopen` | `app/modules/finance/api/ledger_api.py:112` | `_owner_write` | gated | _owner_write in ledger_service.reopen_period_flow |
| `POST /api/ledger/statutory-dues/settlements` | `app/modules/finance/api/ledger_api.py:125` | `_owner_write` | gated | _owner_write in ledger_service.record_settlement_flow |
| `POST /api/notifications/read-all` | `app/modules/platform/api/notifications.py:69` | `scoped` | emergent | scoped to _visible_notifications(current_user): only the caller's own rows |
| `POST /api/notifications/{notif_id}/read` | `app/modules/platform/api/notifications.py:60` | `scoped` | emergent | scoped to _visible_notifications(current_user): only the caller's own rows |
| `PUT /api/policies/{policy_id}` | `app/modules/pos/api/insurance_api.py:55` | `_require_owner` | gated | _require_owner in insurance_service.update_policy |
| `POST /api/registers` | `app/modules/pos/api/shifts.py:166` | `is_owner` | gated | is_owner in shift_lifecycle.create_register |
| `POST /api/sales/{sale_id}/delivery/assign` | `app/modules/pos/api/delivery.py:36` | `_staff` | gated | _staff in delivery_service.assign |
| `POST /api/sales/{sale_id}/delivery/cancel` | `app/modules/pos/api/delivery.py:87` | `_staff` | gated | _staff in delivery_service.cancel |
| `POST /api/sales/{sale_id}/delivery/deliver` | `app/modules/pos/api/delivery.py:55` | `staff` | gated | staff or the assigned driver, same branch (delivery_service.deliver) |
| `POST /api/sales/{sale_id}/delivery/fail` | `app/modules/pos/api/delivery.py:77` | `staff` | gated | staff or the assigned driver, same branch (delivery_service.fail) |
| `POST /api/sales/{sale_id}/delivery/remit` | `app/modules/pos/api/delivery.py:65` | `staff` | gated | staff, cashier or assistant (delivery_service.remit) |
| `POST /api/sales/{sale_id}/delivery/start` | `app/modules/pos/api/delivery.py:46` | `staff` | gated | staff or the assigned driver, same branch (delivery_service.start) |
| `POST /api/sessions/heartbeat` | `app/modules/auth/api/sessions_api.py:32` | `extends` | gated | extends the caller's own session |
| `POST /api/sessions/lock` | `app/modules/auth/api/sessions_api.py:37` | `locks` | gated | locks the caller's own session |
| `POST /api/sessions/unlock` | `app/modules/auth/api/sessions_api.py:42` | `needs` | emergent | needs the locked session's token AND its password/PIN: a credential, not a role |
| `POST /api/setup/restore-upload` | `app/modules/auth/api/setup.py:61` | `only` | emergent | only while setup is open (_setup_open refuses once an account exists) |
| `POST /api/setup/restore/{filename}` | `app/modules/auth/api/setup.py:67` | `only` | emergent | only while setup is open, plus a typed filename confirmation |
| `POST /api/shifts/open` | `app/modules/pos/api/shifts.py:36` | `can_close_shift` | gated | can_close_shift in shift_lifecycle.open_shift |
| `POST /api/shifts/{shift_id}/cash-out` | `app/modules/pos/api/shifts.py:114` | `can_manage_drawer` | gated | can_manage_drawer + the person must hold the drawer + branch + limit |
| `DELETE /api/shifts/{shift_id}/cash-out/{expense_id}` | `app/modules/pos/api/shifts.py:125` | `the` | gated | the recorder or the owner; an owner-approved payout only the owner can void |
| `POST /api/shifts/{shift_id}/close` | `app/modules/pos/api/shifts.py:45` | `can_close_shift` | gated | can_close_shift in shift_lifecycle.close_shift |
| `POST /api/shifts/{shift_id}/corrections` | `app/modules/pos/api/shifts.py:67` | `is_owner` | gated | is_owner in shift_lifecycle.add_shift_correction |
| `POST /api/shifts/{shift_id}/handover` | `app/modules/pos/api/shifts.py:103` | `can_close_shift` | gated | can_close_shift in shift_lifecycle.handover_shift |
| `POST /api/shifts/{shift_id}/reopen` | `app/modules/pos/api/shifts.py:92` | `is_owner` | gated | is_owner in shift_lifecycle.reopen_shift |

## The six that are protected by a state, not by a gate

These are the ones worth re-reading whenever the surrounding code moves. Each is safe today for a reason that lives somewhere else, and each would fail silently if that reason changed.

| Route | Why it is safe today | What would drop it |
| --- | --- | --- |
| `POST /api/cash-out-requests/{id}/approve` | A `CashOutRequest` is only written for a non-owner, so the owner can never be the requester. `approve_cash_out` therefore needs no requester/approver comparison. | Letting the owner file a request, or applying the cash-out limit to them. Pinned by `tests/test_cashout_request_never_owner_1868.py` and by a comment at the condition in `cash_out.py`. |
| `POST /api/setup/restore-upload` | `_setup_open` refuses once an account exists, so the route only exists during first run. | A deployment that leaves setup reachable: on a LAN-exposed server, anyone inside the window can replace the database. Needs the localhost/token mitigation in the setup issue. |
| `POST /api/setup/restore/{filename}` | Same state check, plus a typed filename confirmation. | Same as above. |
| `POST /api/sessions/unlock` | Takes the locked session's token **and** its password/PIN: a credential, not a role. | Weakening the password check, or accepting an unlocked token. |
| `POST /api/notifications/{id}/read` | The lookup is `_visible_notifications(current_user)`: another person's notification does not exist for this caller. | Replacing the scoped query with a plain `db.get(Notification, id)`. |
| `POST /api/notifications/read-all` | Same scoped query drives the id list. | Same as above. |

## What keeps this true

`tests/test_route_gate_lint.py` walks the routers, collects every write route without a route-level gate, and fails if one of them is missing from a written allowlist. It fails in the other direction too: an allowlist entry whose route no longer exists is stale and must be deleted, so the list cannot quietly rot.

Proved by adding a throwaway route:

```
E  AssertionError: {('POST', '/api/probe/ungated-write'): 'app/zz_tmp_probe.py:7'} != {}
E    POST /api/probe/ungated-write  (app/zz_tmp_probe.py:7)
```

and it passes again the moment the route is removed.

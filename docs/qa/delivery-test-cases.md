# Delivery: test cases

Page under test: **Delivery** (`/delivery`, `frontend/src/modules/delivery/pages/DeliveryPage.tsx`), backed by
`backend/app/modules/pos/api/delivery.py` and `delivery_service.py`.

- **Run backend:** `cd backend && python -m pytest tests/test_delivery_lifecycle.py tests/test_delivery_cash.py tests/test_delivery_edge_cases.py -q`
- **Run page tests:** `cd frontend && npx vitest run src/modules/delivery`
- Roles: `admin` owner, `pharmacist`, `assistant` (= cashier), `delivery` driver. Money is EGP.
- A case is retired, never renumbered.

| ID | Case | Type | Automated | State |
| --- | --- | --- | --- | --- |
| TC-DL-001 | A delivery sale starts `assigned` with one `assigned` event | API | `test_delivery_lifecycle.py::test_new_delivery_sale_starts_assigned_with_an_event` | pass |
| TC-DL-002 | assigned > out_for_delivery > delivered; repeating a step is safe | API | `test_delivery_lifecycle.py::test_happy_path_and_retries_are_idempotent` | pass |
| TC-DL-003 | Cannot deliver before start; cannot restart after delivery | API | `test_delivery_lifecycle.py::test_cannot_deliver_before_start_or_restart_after_delivery` | pass |
| TC-DL-004 | failed > reassigned > cancelled | API | `test_delivery_lifecycle.py::test_failed_then_reassigned_then_cancelled` | pass |
| TC-DL-005 | A driver touches only his own orders and cannot assign or cancel | API | `test_delivery_lifecycle.py::test_a_driver_only_touches_his_own_orders_and_cannot_assign_or_cancel` | pass |
| TC-DL-006 | The queue shows a driver only his own orders | API | `test_delivery_lifecycle.py::test_queue_is_scoped_to_the_driver` | pass |
| TC-DL-007 | Pay-at-the-door order takes no cash at the till; cash enters a drawer only on remit | API | `test_delivery_cash.py` | pass |
| TC-DL-008 | Remit more than collected is `409 remittance_exceeds_collected` | API | `test_delivery_cash.py::test_handing_over_more_than_the_driver_collected_is_refused` | pass |
| TC-DL-009 | Short collection becomes the customer's debt; with no customer it is refused | API | `test_delivery_cash.py` | pass |
| TC-DL-010 | A delivered door order stays on the queue until all cash is handed over | API | `test_delivery_cash.py` | pass |
| TC-DL-011 | A retried remit with the same Idempotency-Key is not taken twice | API | `test_delivery_cash.py::test_a_retried_handover_is_not_taken_twice` | pass |
| TC-DL-012 | A driver cannot read the history of another driver's order | API | covered by #416 | tracked |
| TC-DL-013 | An order out for delivery cannot be reassigned (`409`); the driver stays | API | covered by #418 | tracked |
| TC-DL-014 | A driver cannot take remittance cash or cancel | API | `test_delivery_edge_cases.py::test_a_driver_cannot_take_remittance_cash_or_cancel` | pass |
| TC-DL-015 | A delivered order cannot be cancelled or reassigned | API | `test_delivery_edge_cases.py::test_a_delivered_order_cannot_be_cancelled_or_reassigned` | pass |
| TC-DL-016 | A remit key reused on another order is `422` | API | `test_delivery_edge_cases.py::test_a_remittance_key_used_on_another_order_is_422` | pass |
| TC-DL-017 | Remit needs a positive amount and an open drawer (`shift_required`) | API | `test_delivery_edge_cases.py::test_a_remittance_needs_a_positive_amount_and_an_open_drawer` | pass |
| TC-DL-018 | A failed delivery takes no cash and can be retried by another driver | API | `test_delivery_edge_cases.py::test_a_failed_delivery_takes_no_cash_and_can_be_retried` | pass |
| TC-DL-019 | Negative or over-limit collected amount is `422` | API | `test_delivery_edge_cases.py::test_a_negative_or_huge_collected_amount_is_rejected` | pass |
| TC-DL-020 | A register-paid order records no door cash and refuses a remit (`delivery_no_cash_due`) | API | `test_delivery_edge_cases.py::test_a_register_paid_order_records_no_door_cash` | pass |
| TC-DL-021 | An inactive driver cannot be assigned (`delivery_driver_invalid`) | API | `test_delivery_edge_cases.py::test_an_inactive_driver_cannot_take_a_new_assignment` | pass |
| TC-DL-022 | Reassign only lists active drivers; a driver sees no assign/cancel buttons | UI | `DeliveryPage.test.tsx` | pass |
| TC-DL-023 | Failing a delivery asks for a reason | UI | `DeliveryPage.test.tsx` | pass |
| TC-DL-024 | Door order: the driver types the cash collected (default = full bill); a shortfall shows a debt warning; Arabic digits accepted | UI | `DeliveryPage.test.tsx` (cash at delivery time) | pass (added here) |
| TC-DL-025 | Register-paid order: no door cash input, Delivered sends no amount | UI | `DeliveryPage.test.tsx` | pass |
| TC-DL-026 | Collect cash: default is what the driver holds, refuses more, sends Idempotency-Key, no button for drivers | UI | `DeliveryPage.test.tsx` | pass |
| TC-DL-027 | Drivers carry no branch. A driver login of branch B assigned to branch A's order is accepted at assign and then refused at start (`branch_forbidden`), leaving the order stuck until reassigned. Owner decision: should assign refuse a driver whose login is in another branch? | API | gap: needs the owner's answer | open |
| TC-DL-028 | Delivery list and cash flow in Arabic RTL and English, no clipped text at 360 px | UI | manual screenshots | open |
| TC-DL-029 | A register-paid order stores no door cash even when the client sends a collected amount, so it leaves the queue instead of sitting on it for cash the remit step refuses | API | `test_delivery_paid_order_collected.py::test_a_register_paid_order_stores_no_door_cash_whatever_the_client_sends` | pass |
| TC-DL-029 | The driver cannot record more cash than the bill | API | covered by #424 | tracked |

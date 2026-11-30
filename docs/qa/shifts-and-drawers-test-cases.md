# Shifts and drawers: test cases

The page under test is **Shifts** (`/shifts`, `frontend/src/modules/shifts/pages/ShiftsPage.tsx`), backed by
`backend/app/modules/pos/api/shifts.py` and the rules in `shift_lifecycle.py`, `shift_read_model.py` and
`cash_out.py`. The business rules the cases check are the ones written down in
`docs/architecture/shifts-and-drawer.md`; a case that contradicts that document is a defect in one of the two.

- **Owner of this document:** QA (test-case writer). Keep the ID stable: a case is retired, never renumbered.
- **Run everything:** `cd backend && python -m pytest tests -q -k "shift or cashout or drawer or register or delivery_cash"`
- **Run one area:** `python -m pytest tests/test_shift_reopen_rules.py -q`
- **Roles used by the cases** (seeded demo data): `admin` = owner, `shift` = shift manager, `pharmacist`,
  `assistant`, `cashier`, `delivery`.
- **Money is EGP.** Every case that closes a drawer compares the expected cash to the counted cash to the cent.

## 1. Cash drawers (registers)

| ID | Case | Type | Automated | State |
| --- | --- | --- | --- | --- |
| TC-SH-001 | A branch that never added a drawer gets one called "Main" on first use, and nothing else changes | API | `test_registers_edges.py::test_the_drawer_list_creates_main_and_shows_the_open_shift`, `test_registers.py::test_single_drawer_branch_works_as_before` | pass |
| TC-SH-002 | The drawer list shows each drawer with the id of the shift open on it, and only this branch's drawers | API | `test_registers_edges.py::test_the_drawer_list_creates_main_and_shows_the_open_shift` | pass |
| TC-SH-003 | A branch with two drawers refuses to open a shift until the drawer is named (`register_required`), then opens on the chosen one | API | `test_registers_edges.py::test_a_branch_with_two_drawers_must_name_the_one_it_opens` | pass |
| TC-SH-004 | Naming a drawer of another branch is `404 register_not_found`, never a silent fallback to this branch | API | `test_registers_edges.py::test_a_drawer_of_another_branch_cannot_take_a_shift` | pass |
| TC-SH-005 | A deactivated drawer refuses a shift (`register_inactive`) and still shows in the list flagged inactive | API | `test_registers_edges.py::test_a_deactivated_drawer_refuses_a_shift` | pass |
| TC-SH-006 | A blank drawer name is `400 register_name_required`; 61 characters is `422`; 60 is accepted; a duplicate is `409`, including a duplicate that only differs in case | API | `test_registers_edges.py::test_a_drawer_needs_a_real_name_and_the_name_is_capped` | pass |
| TC-SH-007 | Only the owner adds a drawer; every other role gets `403 register_forbidden` | API | `test_registers_edges.py::test_only_the_owner_adds_a_drawer`, `test_registers.py::test_only_the_owner_adds_a_drawer_and_names_are_unique` | pass |
| TC-SH-008 | Two drawers open at once never share a cash count; each closes on its own count | API | `test_registers.py::test_two_drawers_keep_their_own_money`, `test_refund_drawer.py::test_second_drawer_closes_on_its_own_count` | pass |
| TC-SH-009 | A cash expense of one drawer never moves the other drawer's expected cash | API | `test_registers.py::test_cash_expense_leaves_one_drawer_only` | pass |
| TC-SH-010 | A sale by somebody who is not a member of any open drawer is `409 shift_ambiguous` | API | `test_registers.py::test_sale_without_a_drawer_of_his_own_is_refused` | pass |

## 2. Opening a shift

| ID | Case | Type | Automated | State |
| --- | --- | --- | --- | --- |
| TC-SH-011 | Opening records the opening cash, the responsible person and the members; the opener is responsible | API | `test_shift_controls.py::test_flow` | pass |
| TC-SH-012 | A second open shift on the same drawer is refused (`shift_already_open`) | API | `test_shift_controls.py::test_flow` | pass |
| TC-SH-013 | A person cannot be in two open shifts at once (`staff_in_open_shift`) | API | `test_shift_controls.py::test_overlap_and_deactivation` | pass |
| TC-SH-014 | A deactivated account cannot be a member and cannot log in with an old token | API | `test_shift_controls.py::test_overlap_and_deactivation` | pass |
| TC-SH-015 | A member from another branch is refused (`staff_wrong_branch`); an unknown id is `staff_not_found` | API | gap: only the deactivated case is automated | open |
| TC-SH-016 | Opening writes `SHIFT_OPENED` to the audit log with the drawer and the opening cash | API | gap: the action is not asserted directly | open |
| TC-SH-017 | Every role that works a shift can open one; a role denied `close_shift` by an override cannot | API | `test_shifts_permission_matrix.py::test_every_role_that_works_a_shift_can_open_one` (the override half is open) | partial |

## 3. Expected cash

| ID | Case | Type | Automated | State |
| --- | --- | --- | --- | --- |
| TC-SH-021 | Expected = opening + cash sales − cash refunds − cash expenses − cash supplier payments + delivery remittances | API | `test_shifts.py::test_full_drawer_flow` | pass |
| TC-SH-022 | Card, wallet, InstaPay and credit sales do not enter the drawer; a credit sale enters only the money handed over | API | `test_credit_down_payment_drawer.py` (both cases) | pass |
| TC-SH-023 | A split-tender sale puts only its cash legs in the drawer, net of the change handed back | API | `test_shifts.py::test_full_drawer_flow`, `test_shift_summary.py::test_owner_summary` | pass |
| TC-SH-024 | A refund comes out of the drawer that paid it; both drawers together still add up to the opening cash | API | `test_refund_drawer.py` (4 cases) | pass |
| TC-SH-025 | A return on a credit sale hands back only the money the customer had paid, not the unpaid debt | API | `test_drawer_by_person_edges.py`, `test_credit_down_payment_drawer.py` | pass |
| TC-SH-026 | A pay-at-the-door delivery takes no cash at the till; the money enters one drawer when the driver hands it over, and a short collection becomes the customer's debt | API | `test_delivery_cash.py` (11 cases), `test_ledger_door_cash.py` (3 cases) | pass |
| TC-SH-027 | A refund or return of a delivery the driver has not handed over yet is refused (`delivery_cash_not_remitted`) | API | `test_delivery_cash.py::test_no_refund_while_the_driver_still_holds_the_cash` | pass |
| TC-SH-028 | Rows written before drawers existed (`shift_id` NULL) keep counting by branch and window, so an old shift reports the figures it was closed on | API | `test_refund_drawer.py::test_refund_without_a_drawer_tag_still_counts_in_the_sale_drawer` | pass |
| TC-SH-029 | A row tagged to a shift never leaks into a later shift that reuses the id, and a return of another drawer stays out of this drawer's breakdown | API | `test_drawer_by_person_drawer_scope.py::test_a_return_of_another_drawer_stays_out_of_this_drawers_breakdown` | pass (fixed 2026-11-30) |

## 4. Handing the drawer over

| ID | Case | Type | Automated | State |
| --- | --- | --- | --- | --- |
| TC-SH-031 | The owner can hand over a drawer they are not responsible for, and the log names them as the giver | API | `test_shift_handover_edges.py::test_the_owner_can_hand_over_a_drawer_they_are_not_responsible_for` | pass |
| TC-SH-032 | An unknown id and a deactivated account both answer `staff_not_found` | API | `test_shift_handover_edges.py::test_unknown_or_deactivated_people_cannot_take_the_drawer` | pass |
| TC-SH-033 | A person already in another open shift cannot take the drawer (`staff_in_open_shift`) | API | `test_shift_handover_edges.py::test_a_person_in_another_open_shift_cannot_take_the_drawer` | pass |
| TC-SH-034 | A person denied `close_shift` by an override cannot take the drawer (`staff_cannot_hold_drawer`) | API | `test_shift_handover_edges.py::test_a_person_denied_the_close_permission_cannot_take_the_drawer` | pass |
| TC-SH-035 | The person taking over becomes a member, sees who holds the drawer, never sees the expected amount, and can hand it on again | API | `test_shift_handover_edges.py::test_the_person_taking_over_joins_the_members_and_counts_blind` | pass |
| TC-SH-036 | Only the responsible person (or the owner) hands over; handing to yourself is `handover_same_user`; a closed shift is `shift_closed` | API | `test_shift_handover.py::test_handover_flow` | pass |
| TC-SH-037 | A handover with a difference needs a reason and the message never reveals the amount (`reason_required`) | API | `test_shift_handover.py::test_handover_flow` | pass |
| TC-SH-038 | The expected cash restarts from the counted amount, so the difference is never charged to the person taking over | API | `test_shift_handover.py::test_handover_flow` | pass |
| TC-SH-039 | Every handover is in the audit log, a warning when there was a difference | API | `test_shift_handover.py::test_handover_flow` (count), severity only in `test_shift_reopen_rules.py` style | partial |

## 5. Closing, the blind count and reopen

| ID | Case | Type | Automated | State |
| --- | --- | --- | --- | --- |
| TC-SH-041 | A reopen clears expected/counted/difference, keeps who and why, and writes a warning to the audit log with the old figures | API | `test_shift_reopen_rules.py::test_reopen_clears_the_close_figures_and_is_audited` | pass |
| TC-SH-042 | A reopen is refused while another shift is open on the same drawer (`shift_already_open`) | API | `test_shift_reopen_rules.py::test_reopen_is_refused_while_another_shift_is_open_on_the_same_drawer` | pass |
| TC-SH-043 | A reopen is refused when a member of the shift is in another open shift (`staff_in_open_shift`) | API | `test_shift_reopen_rules.py::test_reopen_is_refused_when_a_member_is_in_another_open_shift` | pass |
| TC-SH-044 | A reopened shift counts again from its opening cash, and a wrong count still needs a reason | API | `test_shift_reopen_rules.py::test_a_reopened_shift_counts_again_from_its_opening_cash` | pass |
| TC-SH-045 | A difference of 0.01 or more refuses the close until a reason of 3+ characters is written; below 0.01 closes with no reason | API | `test_close_shift_edges.py` (both reason cases) | pass |
| TC-SH-046 | The closer counts blind: the server never sends the expected amount, the difference or the opening cash, and the refusal message carries no figure | API | `test_close_shift_edges.py::test_closer_never_sees_the_difference`, `test_shift_controls.py::test_flow` | pass |
| TC-SH-047 | A negative, NaN or absurd count is refused (422) | API | `test_close_shift_edges.py::test_negative_nan_and_huge_counts_are_rejected` | pass |
| TC-SH-048 | A second close is refused unless it is the same closer repeating the same count within the double-click window | API | `test_close_shift_edges.py::test_second_close_is_refused_unless_it_is_the_same_double_click` | pass |
| TC-SH-049 | Closing in shared mode ends the other members' sessions with reason `shift_close`; the closer keeps theirs; mode off touches nothing | API | `test_shift_close_sessions.py` (both cases) | pass |
| TC-SH-050 | Pending cash-out requests expire when the shift closes, are logged, and never count as paid out | API | `test_cashout_approval.py` | pass |
| TC-SH-057 | The printable summary is owner only, is `shift_not_closed` on an open shift, and carries per-person rows and every request | API | `test_shift_summary.py::test_owner_summary`, `test_shifts_permission_matrix.py::test_the_shift_summary_is_owner_only` | pass |
| TC-SH-058 | Corrections: owner only, closed shifts only, type and reason validated, figures never rewritten, net adds up | API | `test_shift_corrections.py` (7 cases) | pass |

## 6. Drawer payments (cash-out) and approvals

| ID | Case | Type | Automated | State |
| --- | --- | --- | --- | --- |
| TC-SH-061 | A cash-out lowers the expected cash so the close shows no shortage | API | `test_shift_cashout.py::test_cash_out_keeps_variance_zero` | pass |
| TC-SH-062 | Above the threshold a non-owner's payment becomes a pending request that does not touch the expected cash; approve records it, reject needs a note | API | `test_cashout_approval.py::test_threshold_pending_approve_reject` | pass |
| TC-SH-063 | The threshold is cumulative per person per shift: splitting a big amount into small ones still asks the owner | API | `test_cashout_cumulative.py::test_splitting_does_not_get_around_the_limit` | pass |
| TC-SH-064 | The owner is never limited; a double click returns the first payment; voiding a payment or cancelling a request frees the allowance | API | `test_cashout_cumulative.py` (4 cases) | pass |
| TC-SH-065 | Threshold 0 switches the approval off; a payment that rounds to 0.00 is refused; the limit compares the rounded amount | API | `test_cashout_approval.py::test_threshold_zero_is_off`, `test_drawer_edge_cases.py` (2 cases) | pass |
| TC-SH-066 | Only the person who recorded a payment or the owner can void it, and only while the shift is open | API | `test_drawer_by_person.py::test_void_only_removes_cash_drawer_payments` | pass |

## 7. Who sees and who does what

| ID | Case | Type | Automated | State |
| --- | --- | --- | --- | --- |
| TC-SH-051 | The open shift card answers every role; `expected_cash` and the per-person breakdown only to the owner; `figures` to the owner, shift manager and pharmacist | API | `test_shifts_permission_matrix.py::test_current_shift_hides_the_expected_cash_from_everyone_but_the_owner` | pass |
| TC-SH-052 | A drawer payment is refused to the selling roles and to delivery with `403 drawer_forbidden` | API | `test_shifts_permission_matrix.py::test_drawer_payments_need_the_manage_drawer_permission` | pass |
| TC-SH-053 | The printable summary is the owner's (`shift_owner_only`) | API | `test_shifts_permission_matrix.py::test_the_shift_summary_is_owner_only` | pass |
| TC-SH-054 | Reading corrections follows the shift-figures permission; writing them is the owner's | API | `test_shifts_permission_matrix.py::test_corrections_follow_the_shift_figures_permission` | pass |
| TC-SH-055 | Adding a drawer is the owner's (`register_forbidden`) | API | `test_shifts_permission_matrix.py::test_only_the_owner_adds_a_drawer` | pass |
| TC-SH-056 | Every role passes the open gate (`close_shift` defaults to on) | API | `test_shifts_permission_matrix.py::test_every_role_that_works_a_shift_can_open_one` | pass, decision open (see below) |

## 8. The screen (component tests, `frontend/src/modules/shifts/pages/`)

| ID | Case | Automated | State |
| --- | --- | --- | --- |
| TC-SH-071 | A cashier's screen never calls `/api/users` (it would be 403); the shift manager's does | `ShiftsPage.test.tsx` | pass |
| TC-SH-072 | The blind handover panel shows no expected amount to a shift manager | `ShiftsPage.test.tsx` | pass |
| TC-SH-073 | The owner sees who moved cash, with session numbers; a shift manager sees nothing of the kind | `ShiftsPage.test.tsx` | pass |
| TC-SH-074 | The owner approves or rejects a waiting cash-out; the requester only sees the limit hint and can cancel | `ShiftsPage.test.tsx` | pass |
| TC-SH-075 | A rapid double click sends one `POST /api/shifts/open` | `ShiftsPage.test.tsx` | pass |
| TC-SH-076 | With more than one drawer the opener must choose one; with one drawer the request leaves it out | `ShiftsPage.registers.test.tsx` | pass |
| TC-SH-077 | The drawer list shows every open drawer and the drawer name on the open shift card; the owner adds a drawer from the screen | `ShiftsPage.registers.test.tsx` | pass |
| TC-SH-078 | Reopen and the corrections panel: the owner reopens with a reason and records a correction | no component test | **gap** |
| TC-SH-079 | A blind close with a difference: the form asks for a reason and shows no figure | no component test | **gap** |

## 9. End to end (`frontend/e2e/`)

| ID | Case | Automated | State |
| --- | --- | --- | --- |
| TC-SH-081 | The shared-cashier flow (open, sell, close) runs on the real app | `shared-cashier-flow.spec.ts` | pass |
| TC-SH-082 | The shifts page renders in Arabic desktop and mobile widths | `visual.spec.ts` snapshots `shifts-*-ar` | pass |
| TC-SH-083 | Two drawers: open on "Window 2", sell, close, and the other drawer's numbers never move | none | **gap** |
| TC-SH-084 | Handover through the screen: the panel is blind, the next person's card shows them as responsible | none | **gap** |
| TC-SH-085 | A cash-out above the threshold asks the owner, and the owner approves it from the same screen | none | **gap** |

## Open decisions (need the owner, not a test)

1. **No API switches a drawer off or renames it.** `register_inactive` can only be reached by editing the database.
   Either add `PATCH /api/registers/{id}` (rename, deactivate) or drop the branch. TC-SH-005 documents the current state.
2. **The delivery role passes the open/close gate** (`close_shift` defaults to on for every role) although the
   delivery role has no shifts page. Should a delivery account be able to open a cash drawer?
3. **A drawer payment list is on the card for every role**, including the amounts of the payments. That matches
   "the person counting the drawer sees what left it"; confirm it is intended for the selling roles too.

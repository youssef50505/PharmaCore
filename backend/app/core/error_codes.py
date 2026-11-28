"""Stable machine-readable API error codes (the `code` field of the error envelope, see app/core/errors.py).

Rules
-----
* A code is lowercase snake_case and never changes once released; clients branch on it.
* Wording lives in `detail` and may change; the code may not.
* Specific business codes (`shift_already_open`) are raised with `ApiError`. When a route still raises a plain
  `HTTPException`, the code falls back to (1) the detail itself if it is already a machine token, then (2) the
  generic code for the HTTP status below.
* `docs/architecture/api-overview.md` lists the codes; `tests/test_error_envelope.py` keeps this table and the
  document in step.
"""
import re

# Generic fallback per HTTP status.
STATUS_CODES: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    402: "payment_required",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    406: "not_acceptable",
    408: "request_timeout",
    409: "conflict",
    410: "gone",
    412: "precondition_failed",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "validation_error",
    423: "locked",
    428: "precondition_required",
    429: "rate_limited",
    500: "internal_error",
    501: "not_implemented",
    503: "service_unavailable",
}

# Specific codes, grouped by domain. Add a code here first, then raise it with ApiError.
SPECIFIC_CODES: dict[str, str] = {
    # envelope
    "validation_error": "Request body, query or path failed validation (see `errors`).",
    "conflict_concurrent_change": "A unique/foreign-key conflict from two racing requests (409).",
    "database_unavailable": "The database cannot be reached (503, Retry-After set).",
    "internal_error": "Unhandled server error (500). The traceback stays in the server log.",
    "idempotency_key_invalid": "Idempotency-Key header is malformed (422).",
    "idempotency_key_reused": "Idempotency-Key reused with a different request body (422).",
    "idempotency_request_in_progress": "Another request with the same Idempotency-Key is still running (409).",
    "active_user_mismatch": "The screen belongs to a different signed-in user than the session header (409).",
    "page_forbidden": "The role has no access to this menu page (403).",
    "branch_forbidden": "The user may only work in their own branch (403).",
    "branch_invalid": "Branch is unknown or inactive (400).",
    "branch_not_found": "No such branch.",
    "branch_code_taken": "The branch code is already used (400).",
    "branch_changed_elsewhere": "The branch was edited by someone else (412, ETag mismatch).",
    "branch_main_cannot_deactivate": "The main branch cannot be deactivated (400).",
    "branch_last_active": "The last active branch cannot be deactivated (400).",
    "branch_has_staff": "The branch still has active staff (400).",
    "branch_has_stock": "The branch still has stock (400).",
    "transfer_same_branch": "A transfer needs two different branches (400).",
    "transfer_branch_inactive": "A transfer cannot start or end at a deactivated branch (400).",
    "record_not_found": "The record does not exist or does not belong to this shift/branch (404).",
    "amount_too_small": "Amount is below 0.01 (400).",
    "reason_required": "A written reason is required, for example when the drawer count differs (409).",
    # shifts and drawer
    "shift_not_found": "No such shift (404).",
    "shift_closed": "The shift is already closed (400).",
    "shift_not_closed": "The operation needs a closed shift (400).",
    "shift_wrong_branch": "The shift belongs to another branch (403).",
    "shift_already_open": "The branch already has an open shift (400).",
    "shift_open_forbidden": "The role may not open a shift (403).",
    "shift_close_forbidden": "The user may not close the shift (403).",
    "shift_owner_only": "Only the owner may do this on a shift (403).",
    "shift_corrections_forbidden": "The user may not see shift corrections (403).",
    "correction_type_invalid": "Unknown correction type (400).",
    "correction_reason_required": "A correction needs a reason of at least 3 characters (400).",
    "drawer_forbidden": "The user may not hand over the drawer or record drawer payments (403).",
    "drawer_not_responsible": "Only the person responsible for the drawer can hand it over (403).",
    "handover_same_user": "A drawer cannot be handed to the same person (400).",
    "staff_not_found": "Unknown or unavailable staff member (400).",
    "staff_inactive": "Staff member is deactivated (400).",
    "staff_wrong_branch": "Staff member belongs to another branch (400).",
    "staff_in_open_shift": "Staff member is already in another open shift (400).",
    "staff_cannot_hold_drawer": "Staff member's role cannot be responsible for a drawer (400).",
    "cash_out_category_invalid": "Unknown cash-out category (400).",
    "cash_out_not_in_shift": "The payment does not belong to the open shift (400).",
    "cash_out_cancel_forbidden": "Only the requester or the owner can cancel (403).",
    "cash_out_decide_forbidden": "Only the owner approves or rejects drawer payments (403).",
    "cash_out_request_decided": "The cash-out request was already decided (400).",
    "cash_out_request_not_found": "No such cash-out request (404).",
    # purchasing and suppliers
    "purchasing_forbidden": "The user may not create or receive purchase orders (403).",
    "purchase_order_not_found": "No such purchase order (404).",
    "po_empty": "A purchase order needs at least one item (400).",
    "po_receive_empty": "Receiving needs at least one item (400).",
    "po_status_invalid": "The order status does not allow receiving (400).",
    "po_item_not_found": "No such purchase order item (404).",
    "po_receive_exceeds_remaining": "Received quantity is more than what is still on order (400).",
    "po_already_cancelled": "The order is already cancelled (400).",
    "po_has_payments": "The order has payments, return the goods instead (409).",
    "po_stock_moved": "Received stock was already sold or moved (400).",
    "po_wrong_supplier": "The order belongs to a different supplier (400).",
    "po_nothing_received": "Nothing was received on the order, so it cannot be paid (400).",
    "batch_expired": "The batch is already expired (400).",
    "batch_dates_invalid": "Expiry date must be after manufacture date (400).",
    "batch_number_required": "Batch number is empty (400).",
    "batch_duplicate": "The batch number already exists for this medicine and branch (400).",
    "batch_not_found": "No such batch (404).",
    "batch_mismatch": "The batch does not belong to that medicine and branch (400).",
    "batch_not_active": "The batch is expired, disposed or returned (400).",
    "batch_empty": "The batch has no stock (400).",
    "batch_wrong_supplier": "The batch was not supplied by this supplier (400).",
    "batch_not_returnable": "Only active batches can be returned to a supplier (400).",
    "batch_quantity_insufficient": "Fewer units in stock than the return asks for (400).",
    "supplier_not_found": "No such supplier (404).",
    "supplier_already_active": "The supplier is already active (400).",
    "supplier_already_inactive": "The supplier is already deactivated (400).",
    "supplier_has_balance": "Settle the outstanding balance before deactivating (400).",
    "supplier_no_balance": "The supplier has no outstanding balance to pay (400).",
    "supplier_changed_elsewhere": "The supplier was edited by someone else (412, ETag mismatch).",
    "payment_amount_too_small": "Supplier payment is below 0.01 EGP (400).",
    "payment_exceeds_balance": "Payment is more than the supplier balance due (400).",
    "payment_exceeds_po_balance": "Payment is more than what is still owed on the order (400).",
    # stock
    "movement_type_invalid": "Unsupported stock movement type (400).",
    "stock_insufficient": "Not enough stock for the request (400).",
    "stock_conflict": "A concurrent sale took the stock first (409).",
    # sales
    "sale_cart_empty": "The cart is empty (400).",
    "sale_duplicate_line": "A medicine appears twice in the same unit on the invoice (400).",
    "payment_method_invalid": "Unsupported payment method (400).",
    "payment_insufficient": "Amount paid is less than the total (400).",
    "credit_needs_customer": "A credit sale needs a registered customer (400).",
    "customer_not_found": "No such customer (404).",
    "customer_phone_taken": "A customer with this phone number already exists (400).",
    "customer_changed_elsewhere": "The customer was edited by someone else (412, ETag mismatch).",
    "customer_debt_forbidden": "Only the owner or a pharmacist may change a customer debt balance (403).",
    "driver_forbidden": "Only the owner or a pharmacist may manage drivers (403).",
    "driver_name_required": "A driver needs a name of at least 2 characters (400).",
    "driver_not_found": "No such driver (404).",
    "loyalty_insufficient": "The customer has too few loyalty points (400).",
    "medicine_not_found": "No such medicine (404).",
    "quantity_invalid": "Quantity or unit is not valid for the medicine (400).",
    "discount_exceeds_line": "Item discount is more than the line subtotal (400).",
    "discount_exceeds_total": "Total discount is more than the invoice value (400).",
    "discount_cap_cashier": "Cashier discount cap (10%) exceeded (403).",
    "discount_needs_admin": "Discounts above the pharmacist cap (20%) need the owner (403).",
    "delivery_driver_required": "A delivery sale needs a driver (400).",
    "delivery_driver_invalid": "Driver is unknown or inactive (400).",
    "delivery_address_required": "A delivery sale needs an address (400).",
    "sale_not_found": "No such sale (404).",
    "sale_has_returns": "The invoice already has returns, use a return for the rest (400).",
    "sale_not_completed": "Only completed sales can be refunded (400).",
    "return_item_not_on_invoice": "The item does not belong to the invoice being returned (400).",
    "return_quantity_exceeds": "The quantity is more than what is left to return (400).",
    "refund_method_invalid": "Refund method is not cash, card, instapay or wallet (400).",
    "branch_required": "The request needs a branch and none was given (400).",
    "refund_price_forbidden": "Only the owner or a pharmacist may change the refund price (403).",
    "return_batch_required": "The medicine has no batch in the branch, give a batch number and expiry date (400).",
    # hr and analytics
    "attendance_managed_by_sessions": "The row is mirrored from a work session, correct the session instead (409).",
    "branch_missing": "No branch exists yet (400).",
    "attendance_not_found": "No such attendance record (404).",
    "check_in_required": "A check-in time is required (400).",
    "attendance_time_future": "Attendance times cannot be in the future (400).",
    "check_out_before_check_in": "Check-out must be after check-in (400).",
    "attendance_day_mismatch": "Times must belong to the record's day (400).",
    "attendance_report_forbidden": "The user may not use the attendance report or payroll action (403).",
    "payroll_month_locked": "The payroll month is locked (409).",
    "month_not_finished": "The month is not over yet (409).",
    "not_locked": "The payroll month is not locked (404).",
    "employee_not_found": "No such employee (404).",
    "month_invalid": "Month is not YYYY-MM (422).",
    "permission_required": "A named permission is required (403).",
    "report_forbidden": "The role may not view this report (403).",
    "report_owner_only": "Owner-only report (403).",
    "expense_category_invalid": "Unknown expense category (400).",
    "expense_date_future": "Expense date is in the future (400).",
    "expense_not_found": "No such expense (404).",
    "expense_changed_elsewhere": "The expense was edited by someone else (412, ETag mismatch).",
    "expense_cash_over_limit": "Cash expense is above the approval limit, send it as a shift cash-out request (403).",
    "branch_inactive": "The branch is deactivated and takes no new expenses (400).",
    "branch_unlinked": "The account is not linked to a branch (403).",
    "shortage_status_invalid": "Unknown shortage status (400).",
    "shortage_item_required": "A shortage needs an item name or a medicine (400).",
    "shortage_not_found": "No such shortage request (404).",
}

_MACHINE_TOKEN = re.compile(r"^[a-z][a-z0-9_]*$")


def code_for(status_code: int, detail) -> str:
    """Resolve the envelope code for an error that did not name one."""
    if isinstance(detail, dict) and isinstance(detail.get("code"), str) and detail["code"]:
        return detail["code"]  # catalog import already answers {"code", "message"}
    if isinstance(detail, str):
        token = detail.split(":", 1)[0].strip()  # 'reason_required: ...' style
        if _MACHINE_TOKEN.match(token):
            return token
    return STATUS_CODES.get(status_code) or ("client_error" if 400 <= status_code < 500 else "server_error")

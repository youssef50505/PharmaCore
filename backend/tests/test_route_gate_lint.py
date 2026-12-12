"""Every write route carries a gate, or says in writing why it does not need one at the route (#1868).

An audit on b7114e3f read all 48 write routes (POST/PUT/PATCH/DELETE) that have no role gate at the route level and
found none open: 38 keep their gate in the service, 6 are protected by a state rather than by a gate (setup mode,
ownership scoping, a credential), and the rest are pre-auth by definition. The number "48 routes with no route-level
gate" is therefore not 48 holes - but it is also not self-sustaining. The danger is the 49th: a route added tomorrow
whose author forgets the guard, in a codebase where the guard normally lives one layer down where nobody looks.

This test is that guard. It fails when a write route has no route-level gate and no entry in `SERVICE_GATED`, and it
fails the other way too: an entry whose route no longer exists is stale, and a stale allowlist slowly stops meaning
anything. Adding a route here is a decision, made once, in writing, next to the reason it is safe.

The audit itself: docs/route-authorization-audit.md.
"""
import re
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")

# Dependencies that gate a route where it is declared. A route carrying one of these is covered by the route matrix
# (tests/test_route_gate_matrix.py proves what they let through); this test only watches the ones that carry none.
ROUTE_LEVEL_GATES = (
    "require_roles", "require_page_roles", "require_capability", "require_page", "require_purchase_access",
    "owner_only", "get_current_user_even_if_locked", "employee_sales_guard", "require_admin", "require_manager",
    "require_permission",
)

# (method, path) -> why this route is safe without a route-level gate. The gate is named by the service function that
# holds it, so a reader can go and read it. Keep the reason specific: "handled in the service" is not a reason.
SERVICE_GATED = {
    ("POST", "/api/auth/change-password"): "requires the current password, so it cannot be used on someone else's session",
    ("POST", "/api/auth/login"): "pre-auth by definition: it is how a caller gets a token (rate limited in core/security)",
    ("POST", "/api/auth/logout"): "acts on the caller's own token",
    ("DELETE", "/api/cash-out-requests/{request_id}"): "the requester or the owner (cash_out.cancel_cash_out_request)",
    ("POST", "/api/cash-out-requests/{request_id}/approve"): "is_owner in cash_out.approve_cash_out; a request exists only for a non-owner (test_cashout_request_never_owner_1868)",
    ("POST", "/api/cash-out-requests/{request_id}/reject"): "is_owner in cash_out.reject_cash_out",
    ("POST", "/api/customers"): "has_role(admin, pharmacist, cashier) in customers_service.create_customer",
    ("POST", "/api/customers/merge"): "_require_admin in customers_merge.merge",
    ("POST", "/api/customers/merge/preview"): "_require_admin in customers_merge.preview",
    ("PUT", "/api/customers/{customer_id}"): "has_role(admin, pharmacist, cashier) in customers_service.update_customer",
    ("DELETE", "/api/customers/{customer_id}"): "has_role(admin, pharmacist) in customers_service.delete_customer",
    ("POST", "/api/customers/{customer_id}/payments"): "_require_staff + own branch + open shift in account_service.record_payment",
    ("POST", "/api/customers/{customer_id}/policies"): "_require_owner in insurance_service.create_policy",
    ("POST", "/api/customers/{customer_id}/write-off"): "is_owner in account_service.write_off_debt",
    ("POST", "/api/drivers"): "has_role(admin, pharmacist) in customers_service.create_driver",
    ("POST", "/api/drivers/sync"): "has_role(admin, pharmacist, cashier) in customers_service.sync_drivers (the till refreshes on load)",
    ("PUT", "/api/drivers/{driver_id}"): "has_role(admin, pharmacist) in customers_service.update_driver",
    ("POST", "/api/insurance/companies"): "_require_owner in insurance_service.create_company",
    ("PUT", "/api/insurance/companies/{company_id}"): "_require_owner in insurance_service.update_company",
    ("POST", "/api/insurance/companies/{company_id}/settlements"): "_require_owner in insurance_service.settle",
    ("POST", "/api/insurance/companies/{company_id}/settlements/{settlement_id}/reverse"):
        "_require_owner in insurance_service.reverse_settlement; the settlement is looked up by id AND company_id, and one already reversed is refused",
    ("PUT", "/api/ledger/opening-balances"): "_owner_write in ledger_service.set_opening_balances_flow",
    ("POST", "/api/ledger/opening-balances/parties"): "_owner_write in ledger_service.post_party_openings_flow",
    ("POST", "/api/ledger/opening-balances/parties/correct"): "_owner_write in ledger_service.correct_party_opening_flow",
    ("POST", "/api/ledger/periods/{month}/close"): "_owner_write in ledger_service.close_period_flow",
    ("POST", "/api/ledger/periods/{month}/reopen"): "_owner_write in ledger_service.reopen_period_flow",
    ("POST", "/api/ledger/statutory-dues/settlements"): "_owner_write in ledger_service.record_settlement_flow",
    ("POST", "/api/notifications/read-all"): "scoped to _visible_notifications(current_user): only the caller's own rows",
    ("POST", "/api/notifications/{notif_id}/read"): "scoped to _visible_notifications(current_user): only the caller's own rows",
    ("PUT", "/api/policies/{policy_id}"): "_require_owner in insurance_service.update_policy",
    ("POST", "/api/registers"): "is_owner in shift_lifecycle.create_register",
    ("POST", "/api/sales/{sale_id}/delivery/assign"): "_staff in delivery_service.assign",
    ("POST", "/api/sales/{sale_id}/delivery/cancel"): "_staff in delivery_service.cancel",
    ("POST", "/api/sales/{sale_id}/delivery/deliver"): "staff or the assigned driver, same branch (delivery_service.deliver)",
    ("POST", "/api/sales/{sale_id}/delivery/fail"): "staff or the assigned driver, same branch (delivery_service.fail)",
    ("POST", "/api/sales/{sale_id}/delivery/remit"): "staff, cashier or assistant (delivery_service.remit)",
    ("POST", "/api/sales/{sale_id}/delivery/start"): "staff or the assigned driver, same branch (delivery_service.start)",
    ("POST", "/api/sessions/heartbeat"): "extends the caller's own session",
    ("POST", "/api/sessions/lock"): "locks the caller's own session",
    ("POST", "/api/sessions/unlock"): "needs the locked session's token AND its password/PIN: a credential, not a role",
    ("POST", "/api/setup/restore-upload"): "only while setup is open (_setup_open refuses once an account exists)",
    ("POST", "/api/setup/restore/{filename}"): "only while setup is open, plus a typed filename confirmation",
    ("POST", "/api/shifts/open"): "can_close_shift in shift_lifecycle.open_shift",
    ("POST", "/api/shifts/{shift_id}/cash-out"): "can_manage_drawer + the person must hold the drawer + branch + limit",
    ("DELETE", "/api/shifts/{shift_id}/cash-out/{expense_id}"): "the recorder or the owner; an owner-approved payout only the owner can void",
    ("POST", "/api/shifts/{shift_id}/close"): "can_close_shift in shift_lifecycle.close_shift",
    ("POST", "/api/shifts/{shift_id}/corrections"): "is_owner in shift_lifecycle.add_shift_correction",
    ("POST", "/api/shifts/{shift_id}/handover"): "can_close_shift in shift_lifecycle.handover_shift",
    ("POST", "/api/shifts/{shift_id}/reopen"): "is_owner in shift_lifecycle.reopen_shift",
}


def scan() -> dict:
    """Every write route in app/, as (method, path) -> "file:line", with the gate it carries at the route."""
    routes = {}
    for path in sorted(APP.rglob("*.py")):
        lines = path.read_text(encoding="utf-8").split("\n")
        for i, line in enumerate(lines):
            m = re.match(r'\s*@router\.(get|post|put|patch|delete)\(\s*"([^"]+)"', line)
            if not m or m.group(1).upper() not in WRITE_METHODS:
                continue
            j = i + 1
            while j < len(lines) and not re.match(r"\s*(async )?def ", lines[j]):
                j += 1
            block = "\n".join(lines[i:j + 30]).split("\n)\n")[0]
            if any(gate in block for gate in ROUTE_LEVEL_GATES):
                continue
            routes[(m.group(1).upper(), m.group(2))] = f"{path.relative_to(APP.parent)}:{j + 1}"
    return routes


class WriteRoutesCarryAGateTests(unittest.TestCase):
    def test_a_write_route_without_a_route_gate_has_a_written_reason(self):
        routes = scan()
        self.assertTrue(routes, "the scan found no write routes at all: the pattern or the path is wrong")
        unknown = {key: where for key, where in routes.items() if key not in SERVICE_GATED}
        self.assertEqual(unknown, {}, (
            "These write routes have no role gate where they are declared and no entry in SERVICE_GATED.\n"
            "Add the gate at the route, or add the route here with the service function that protects it:\n"
            + "\n".join(f"  {m} {p}  ({where})" for (m, p), where in sorted(unknown.items()))
        ))

    def test_the_allowlist_does_not_name_routes_that_no_longer_exist(self):
        routes = scan()
        stale = sorted(key for key in SERVICE_GATED if key not in routes)
        self.assertEqual(stale, [], (
            "SERVICE_GATED names routes that no longer exist (renamed, removed, or now gated at the route).\n"
            "A stale allowlist stops meaning anything: delete the entry.\n"
            + "\n".join(f"  {m} {p}" for m, p in stale)
        ))


if __name__ == "__main__":
    unittest.main()

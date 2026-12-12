"""Every route that keeps its authorization in the service layer, proved by a request (#1868 audit).

The audit of the API found 97 routes whose only route-level dependency is `get_current_user`: the rule that decides who
may call them lives one layer down, in the service. Reading that code proves what it says today; a request proves what
it does. Each row below is one route, called twice - once as the person the rule should refuse, once as the person it
should allow - so a guard that is removed later fails a test instead of waiting for an incident.
"""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import clock  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}

MONTH = clock.today().strftime("%Y-%m")
FROM = (clock.today() - timedelta(days=30)).isoformat()
TO = clock.today().isoformat()

# (expectation, method, path) - "owner" means a cashier must be refused with 403, "staff" means a cashier is allowed
ROUTES = [
    ("owner", "GET", "/api/ledger/accounts"),
    ("owner", "GET", f"/api/ledger/journal?date_from={FROM}&date_to={TO}"),
    ("owner", "GET", f"/api/ledger/trial-balance?date_from={FROM}&date_to={TO}"),
    ("owner", "GET", f"/api/ledger/cash-flow?date_from={FROM}&date_to={TO}"),
    ("owner", "GET", "/api/ledger/opening-balances"),
    ("owner", "GET", "/api/ledger/opening-balances/parties"),
    ("owner", "GET", "/api/ledger/balance-sheet"),
    ("owner", "GET", "/api/ledger/periods"),
    ("owner", "GET", "/api/ledger/statutory-dues"),
    ("owner", "GET", "/api/ledger/reconciliation"),
    ("owner", "GET", f"/api/reports/profit-loss?month={MONTH}"),
    ("owner", "GET", f"/api/reports/vat?month={MONTH}"),
    ("owner", "GET", "/api/finance/daily-closing"),
    ("staff", "GET", "/api/auth/me"),
    ("staff", "GET", "/api/settings"),
    ("staff", "GET", "/api/license/status"),
    ("staff", "GET", "/api/branches"),
    ("staff", "GET", "/api/registers"),
    ("staff", "GET", "/api/customers"),
    ("staff", "GET", "/api/held-invoices"),
    ("staff", "GET", "/api/shifts/current"),
    ("staff", "GET", "/api/dashboard/summary"),
]

# routes that refuse a role but answer 404 on a made-up id once the gate opens: the owner side proves the gate, not the record
GATED_READS = [
    ("GET", "/api/shifts/999999/summary"),
    ("GET", "/api/shifts/999999/corrections"),
]


# (expectation, method, path, body) - the money movers. The guard is the first statement in each service, so a role
# that must be refused is refused before any record is looked up; the owner side may still answer 404 on a missing id,
# which is why that side asserts "not refused" rather than "200".
POST_ROUTES = [
    ("owner", "POST", "/api/cash-out-requests/999999/approve", None),
    ("owner", "POST", "/api/cash-out-requests/999999/reject", {"note": "not approved"}),
    ("owner", "POST", "/api/customers/999999/write-off", {"amount": 1, "reason": "gate test"}),
    ("owner", "POST", "/api/insurance/companies/999999/settlements", {"amount": 1, "method": "bank"}),
    # deleting a customer card is the pharmacist's, not the cashier's (#1484), and the role check runs first
    ("owner", "DELETE", "/api/customers/999999", None),
    # a driver is the pharmacist's, a policy is the owner's: the cashier is refused before anything is looked up
    ("owner", "POST", "/api/drivers", {"name": "Gate Driver"}),
    ("owner", "POST", "/api/customers/999999/policies", {"company_id": 1}),
    # The packaging question (#1868) is not here: `POST /api/medicines/{id}/confirm-packaging` does not exist on
    # current main - the re-root took the route with it, and no path in the app answers to it. A row for a route that
    # is gone proves nothing and can only fail, so it comes out with the route, and back in when the route is back.
    # a new insurance company, a drawer, a month's books and a voided drawer payment: owner only
    ("owner", "POST", "/api/insurance/companies", {"name_en": "Gate Insurance", "name_ar": "تأمين البوابة",
                                                   "default_coverage_pct": 80}),
    ("owner", "POST", "/api/registers", {"branch_id": 1, "name": "Gate Drawer"}),
    ("owner", "POST", f"/api/ledger/periods/{MONTH}/reopen", {"reason": "gate test"}),
    # `DELETE /api/shifts/{id}/cash-out/{expense_id}` is not here on purpose: its guard sits after the record lookup,
    # so a made-up id answers 404 before the role is ever read and the row would prove nothing. The real case (a cashier
    # voiding somebody else's drawer payment) is tests/test_cashout_void_owner_or_recorder.py.
]


def _route_test(expect, method, path, body=None, strict_owner=True):
    def test(self):
        refused = self.call("cashier", method, path, body)
        if expect == "owner":
            self.assertEqual(refused.status_code, 403, f"{method} {path} let a cashier through: "
                                                       f"{refused.status_code} {refused.text[:160]}")
        else:
            self.assertEqual(refused.status_code, 200, f"{method} {path} refused a cashier who needs it: "
                                                       f"{refused.status_code} {refused.text[:160]}")
        allowed = self.call("admin", method, path, body)
        if strict_owner:
            self.assertEqual(allowed.status_code, 200, f"{method} {path} refused the owner: "
                                                       f"{allowed.status_code} {allowed.text[:160]}")
        else:
            # the id in the path is a made-up one, so the owner reaches the record lookup and gets 404: what this side
            # proves is that the gate opens for the owner, not what the record turns out to be
            self.assertNotIn(allowed.status_code, (401, 403), f"{method} {path} refused the owner: "
                                                             f"{allowed.status_code} {allowed.text[:160]}")
    return test


class RouteGateMatrixTests(_Base):
    locals().update(_INHERITED)


for _i, (_expect, _method, _path) in enumerate(ROUTES):
    _name = "test_gate_%02d_%s" % (_i, _path.split("?")[0].strip("/").replace("/", "_"))
    setattr(RouteGateMatrixTests, _name, _route_test(_expect, _method, _path))

for _i, (_method, _path) in enumerate(GATED_READS):
    _name = "test_gated_read_%02d_%s" % (_i, _path.strip("/").replace("/", "_"))
    setattr(RouteGateMatrixTests, _name, _route_test("owner", _method, _path, None, strict_owner=False))

for _i, (_expect, _method, _path, _body) in enumerate(POST_ROUTES):
    _name = "test_money_gate_%02d_%s" % (_i, _path.strip("/").replace("/", "_"))
    setattr(RouteGateMatrixTests, _name, _route_test(_expect, _method, _path, _body, strict_owner=False))


def _cashier_payment_test(self):
    """Taking money against a debt is the cashier's job, so the gate must open: the refusal that comes back is about the
    debt, never about the role. A cashier who is refused here cannot close a sale on credit at all."""
    made = self.call("cashier", "POST", "/api/customers",
                     {"name_en": "Gate Customer", "phone": "01000000199", "address": "Ismailia"})
    self.assertEqual(made.status_code, 200, made.text)
    paid = self.call("cashier", "POST", f"/api/customers/{made.json()['id']}/payments",
                     {"amount": 1, "method": "cash", "branch_id": self.branch_id})
    self.assertNotEqual(paid.status_code, 403, f"a cashier was refused a customer payment: {paid.text[:160]}")
    if paid.status_code != 200:
        # the debt rule and the open-drawer rule both sit behind the role gate, so either one is proof the gate opened
        self.assertIn(paid.json().get("code"), ("payment_exceeds_debt", "shift_required"),
                      f"a cashier hit something other than a money rule: {paid.text[:160]}")


RouteGateMatrixTests.test_a_cashier_can_take_a_customer_payment = _cashier_payment_test

def _shift_permission_test(self):
    """Opening and closing a drawer follows the permission the screen itself reads.

    `open_shift` refuses with 403 when can_close_shift is false, and every role that works a drawer has it. The test
    reads the flag from /api/auth/me and then asks the server: the role the flag says may open must get a shift, and
    the role it says may not must be refused. Each role closes the drawer it opened, so the next one finds it free.
    """
    for role in ("admin", "pharmacist", "assistant", "cashier"):
        me = self.call(role, "GET", "/api/auth/me").json()
        allowed = bool((me.get("permissions") or {}).get("close_shift"))
        regs = self.call(role, "GET", f"/api/registers?branch_id={self.branch_id}").json()
        opened = self.call(role, "POST", "/api/shifts/open",
                           {"branch_id": self.branch_id, "register_id": regs[0]["id"], "opening_cash": 100})
        if not allowed:
            self.assertEqual(opened.status_code, 403,
                             f"{role} has no close_shift but opened a shift: {opened.status_code} {opened.text[:160]}")
            continue
        self.assertEqual(opened.status_code, 200, f"{role} has close_shift but was refused: {opened.text[:160]}")
        closed = self.call(role, "POST", f"/api/shifts/{opened.json()['id']}/close", {"counted_cash": 100})
        self.assertEqual(closed.status_code, 200, f"{role} could not close the drawer it opened: {closed.text[:160]}")


RouteGateMatrixTests.test_shift_open_and_close_follow_the_permission = _shift_permission_test

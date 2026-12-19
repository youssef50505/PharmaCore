"""The write day: the paths a pharmacy actually uses, run against a running stack.

    python3 deploy/write_day.py [BASE_URL] [ADMIN_PASSWORD]

`deploy/smoke.sh` runs this as its last step, so a production stack is proven to do more than render
and log in. Every fixture is created here - a supplier, a medicine, a customer, a purchase order -
because a production stack runs with PHARMACORE_DEMO_DATA=0. Each fixture is named SMOKE-<tag>, so an
operator can find and remove them.

What it proves: stock arrives through a received purchase order, a cash sale goes out of an open
drawer, one line comes back, the day's closing counts that invoice and its money, the closing exports, the
ledger trial balance moved and still balances, and the drawer closes. A 500 anywhere fails it.

On a live pharmacy this writes real rows. Run `SMOKE_WRITE_DAY=0 ./deploy/smoke.sh ...` there.

Exit code 0 only when every step passed; the first failure prints FAIL and exits 1.
"""
import datetime
import json
import os
import sys
import urllib.error
import urllib.request

import harness_day

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080").rstrip("/")
PASSWORD = sys.argv[2] if len(sys.argv) > 2 else os.getenv("PHARMACORE_ADMIN_PASSWORD", "")
TAG = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
OPENING_CASH = 1000.0


def call(method, path, body=None, token=None):
    """One request. Returns (status, json-or-text, content-type, byte length)."""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read()
            ctype = r.headers.get("Content-Type", "")
            if "application/json" in ctype:
                return r.status, json.loads(raw or b"null"), ctype, len(raw)
            return r.status, raw, ctype, len(raw)
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, raw[:400].decode("utf-8", "replace"), e.headers.get("Content-Type", ""), len(raw)


def step(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))
    if not ok:
        sys.exit(1)


if not PASSWORD:
    step("an admin password is available", False, "pass it as the second argument or set PHARMACORE_ADMIN_PASSWORD")

st, login, _, _ = call("POST", "/api/auth/login", {"username": "admin", "password": PASSWORD})
step("admin login", st == 200 and "access_token" in login, login)
token = login["access_token"]
branch_id = (login.get("user") or {}).get("branch_id")
if not branch_id:
    st, branches, _, _ = call("GET", "/api/branches", None, token)
    step("a branch to write in", st == 200 and branches, branches)
    branch_id = branches[0]["id"]
print(f"branch {branch_id}, fixtures tagged SMOKE-{TAG}")

# 1) stock arrives: a supplier, a medicine, a customer, a purchase order, a receipt
st, supplier, _, _ = call("POST", "/api/suppliers", {
    "name_en": f"SMOKE Supplier {TAG}", "name_ar": "مورد اختبار", "phone": "01000000000",
    "contact_person": "write day", "payment_terms": "Net 30",
}, token)
step("create supplier", st == 200 and supplier.get("id"), supplier)

st, medicine, _, _ = call("POST", "/api/medicines", {
    "name_en": f"SMOKE Medicine {TAG}", "name_ar": "دواء اختبار", "barcode": f"SMOKE{TAG}",
    "category": "General", "purchase_price": 10, "selling_price": 15,
    "initial_quantity": 0, "branch_id": branch_id,
}, token)
step("create medicine", st == 200 and medicine.get("id"), medicine)

st, customer, _, _ = call("POST", "/api/customers", {
    "name_en": f"SMOKE Customer {TAG}", "phone": "0109" + TAG[-8:], "address": "write day address",
}, token)
step("create customer", st == 200 and customer.get("id"), customer)

st, po, _, _ = call("POST", "/api/purchases", {
    "supplier_id": supplier["id"], "branch_id": branch_id,
    "items": [{"medicine_id": medicine["id"], "quantity_ordered": 10, "unit_cost": 10, "unit": "box"}],
    "notes": f"write day SMOKE-{TAG}",
}, token)
step("create purchase order", st == 200 and po.get("id"), po)
if po.get("approval_status") == "awaiting_approval":
    st, approved, _, _ = call("POST", f"/api/purchases/{po['id']}/approve", None, token)
    step("approve the purchase order", st == 200, approved)

st, orders, _, _ = call("GET", f"/api/purchases?branch_id={branch_id}&limit=20", None, token)
order = next((o for o in orders if o.get("id") == po["id"]), None) if st == 200 and isinstance(orders, list) else None
step("read the purchase order back", order is not None and order.get("items"), orders if order is None else order)
item_id = order["items"][0]["id"]

expiry = (datetime.date.today() + datetime.timedelta(days=540)).isoformat()
st, received, _, _ = call("POST", f"/api/purchases/{po['id']}/receive", {
    "items": [{"item_id": item_id, "quantity_received": 10, "batch_number": f"SMOKE-{TAG}",
               "expiry_date": expiry, "batch_selling_price": 15}],
}, token)
step("receive 10 boxes into stock", st == 200, received)

# 2) the drawer opens, a cash sale goes through it, one line comes back
st, shift, _, _ = call("POST", "/api/shifts/open", {"branch_id": branch_id, "opening_cash": OPENING_CASH}, token)
step("open the drawer", st == 200 and shift.get("id"), shift)
shift_id = shift["id"]

st, sale, _, _ = call("POST", "/api/sales", {
    "branch_id": branch_id, "customer_id": customer["id"],
    "items": [{"medicine_id": medicine["id"], "quantity": 2, "unit": "box"}],
    "payment_method": "cash", "amount_paid": 1000,
}, token)
step("ring a cash sale of 2 boxes", st == 200 and sale.get("id") and sale.get("total_amount"), sale)
total = float(sale["total_amount"])
step("the sale is priced from the received batch", total > 0, total)

st, refund, _, _ = call("POST", f"/api/sales/{sale['id']}/returns", {
    # the goods came back sellable: a return line has to say so, the API refuses one that does not (#2014)
    "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1, "condition": "sellable"}], "reason": "write day",
}, token)
step("return one box", st == 200 and refund.get("id"), refund)
refunded = float(refund.get("refund_amount") or 0)
step("the return refunded money", refunded > 0, refund)

# 3) the report the owner reads, and an export of it
# The day the app put the invoice on, not the runner's calendar: the backend stamps and groups every sale in the
# pharmacy's timezone (Africa/Cairo), so a UTC runner between 00:00 and 02:00 Cairo is still on yesterday and would
# ask the closing about a day that has no invoice in it. If the sale does not say, ask the app for its own today.
def _closing_page(path):
    st, page, _ctype, _size = call("GET", path, None, token)
    return page if isinstance(page, dict) else {}


today = harness_day.day_of(sale) or harness_day.app_day(_closing_page)
st, closing, _, _ = call("GET", f"/api/finance/daily-closing?branch_id={branch_id}&day={today}", None, token)
step("read the day's closing", st == 200 and isinstance(closing, dict), closing)
day_sales = (closing or {}).get("sales") or {}
day_returns = (closing or {}).get("returns") or {}
step("the closing counts today's invoice and its money", day_sales.get("invoices", 0) >= 1 and float(day_sales.get("gross") or 0) >= total, day_sales)
step("the closing counts the return", day_returns.get("count", 0) >= 1 and float(day_returns.get("total") or 0) >= refunded, day_returns)

st, exported, ctype, size = call("GET", f"/api/finance/daily-closing/export?branch_id={branch_id}&day={today}&fmt=xlsx", None, token)
step("export the closing as a workbook", st == 200 and size > 1000, f"{st} {ctype} {size} bytes")

st, tb, _, _ = call("GET", f"/api/ledger/trial-balance?date_from={today}&date_to={today}&branch_id={branch_id}", None, token)
step("read the trial balance", st == 200, tb)
step("the books moved and still balance", st == 200 and tb.get("balanced") and float(tb.get("total_debit") or 0) > 0, tb)

# 4) the drawer closes at what it should hold: opening cash, plus the sale, minus the refund
expected = round(OPENING_CASH + total - refunded, 2)
st, closed, _, _ = call("POST", f"/api/shifts/{shift_id}/close", {"counted_cash": expected, "close_reason": "write day"}, token)
step(f"close the drawer at {expected:.2f}", st == 200, closed)
print(f"WRITE-DAY-OK sale {sale['invoice_number']} total {total:.2f}, refund {refunded:.2f}, drawer closed at {expected:.2f}")

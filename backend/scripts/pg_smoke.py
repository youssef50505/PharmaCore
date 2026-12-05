"""Smoke test against a running API on PostgreSQL (see the postgres-smoke job in .github/workflows/ci.yml).

Usage: python scripts/pg_smoke.py http://127.0.0.1:8001
The API must run with demo data, so the demo accounts exist. Exits 1 on the first failed step.
"""
import json
import sys
import urllib.error
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8001").rstrip("/")


def call(method, path, body=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:300].decode("utf-8", "replace")


def step(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))
    if not ok:
        sys.exit(1)


st, h = call("GET", "/api/health")
step("health ok with database", st == 200 and h.get("database") == "ok", h)


def login(u, p):
    st, r = call("POST", "/api/auth/login", {"username": u, "password": p})
    step(f"login {u}", st == 200, r)
    return r


adm = login("admin", "admin123")["access_token"]
sm = login("shift", "shift123")["access_token"]
cashier = login("cashier", "cash123")
ca = cashier["access_token"]

for path in ("/api/medicines?limit=5", "/api/customers", "/api/suppliers", "/api/finance/summary"):
    st, r = call("GET", path, None, adm)
    step("GET " + path, st == 200, r)

st, s = call("POST", "/api/shifts/open", {"opening_cash": 500}, sm)
step("open shift", st == 200, s)
sid = s["id"]
st, meds = call("GET", "/api/medicines?limit=50", None, ca)
sale = None
for m in meds:
    if m.get("requires_prescription"):
        continue
    st, sale = call("POST", "/api/sales", {"branch_id": cashier["user"]["branch_id"], "items": [{"medicine_id": m["id"], "quantity": 1, "unit": "box"}],
                                           "payment_method": "cash", "amount_paid": 100000}, ca)
    if st == 200:
        break
step("cash sale", st == 200, sale)
st, r = call("POST", f"/api/shifts/{sid}/cash-out", {"description": "Electricity", "amount": 10, "reference_no": "E1"}, sm)
step("drawer cash-out", st == 200, r)
st, r = call("POST", f"/api/sales/{sale['id']}/refund", None, adm)
step("refund", st == 200, r)
st, r = call("POST", f"/api/shifts/{sid}/close", {"counted_cash": 490, "close_reason": "smoke run"}, sm)
step("close shift blind (counted equals expected after refund and cash-out)", st == 200, r)
st, r = call("POST", "/api/finance/expenses", {"branch_id": 1, "category": "rent", "description": "rent", "amount": 100, "payment_method": "cash"}, adm)
step("record expense", st == 200, r)
print("ALL PASS")

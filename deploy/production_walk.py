#!/usr/bin/env python3
"""Production walk: the write paths a pharmacy uses on its first day, through the real stack.

    python3 deploy/production_walk.py [BASE_URL] [ADMIN_PASSWORD]

`deploy/smoke.sh` answers "is this stack serving": health, the web page, a login. This answers the next
question, which is the one that matters on day one: with no demo data at all, do the pages a pharmacist
opens first answer, and does a sale actually write?

Everything goes through nginx exactly as the browser does (one origin, /api proxied), so a proxy, header
or body-size mistake shows up here and not in the shop. Stdlib only: it has to run on a bare runner.

Exit code 0 only when every step passed; the first failure prints what was called, what came back and
what was expected.
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8080").rstrip("/")
PASSWORD = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("PHARMACORE_ADMIN_PASSWORD", "")
API = BASE + "/api"

_token = None


def call(method, path, body=None, token=True, expect=(200, 201)):
    """One request through the web origin. Returns the decoded JSON body."""
    url = API + path
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token and _token:
        headers["Authorization"] = "Bearer " + _token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as res:
            status, raw = res.status, res.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except urllib.error.URLError as exc:
        fail(f"{method} {url} unreachable: {exc}")
    text = raw.decode("utf-8", "replace")
    if "Traceback (most recent call last)" in text:
        fail(f"{method} {url} leaked a stack trace to the client: {text[:400]}")
    if status not in expect:
        fail(f"{method} {url} -> {status}, wanted {expect}: {text[:400]}")
    try:
        return json.loads(text) if text.strip() else None
    except json.JSONDecodeError:
        fail(f"{method} {url} -> {status} but the body is not JSON: {text[:200]}")


def page(path):
    """A page through the web origin: the SPA shell, not an API answer."""
    url = BASE + path
    try:
        with urllib.request.urlopen(url, timeout=30) as res:
            return res.status, res.headers.get("content-type", ""), res.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("content-type", ""), exc.read().decode("utf-8", "replace")
    except urllib.error.URLError as exc:
        fail(f"GET {url} unreachable: {exc}")


def fail(message):
    print("PRODUCTION-WALK-FAIL: " + message, file=sys.stderr)
    raise SystemExit(1)


def ok(message):
    print("ok: " + message)


def main():
    global _token

    # 1) the stack is up and the database is really reachable
    health = call("GET", "/health", token=False)
    if not isinstance(health, dict) or health.get("status") not in ("ok", "degraded"):
        fail(f"/api/health body is not the documented shape: {health}")
    ok("health answers with the database attached")

    # 2) the owner signs in with the password the deploy set
    login = call("POST", "/auth/login", {"username": "admin", "password": PASSWORD}, token=False)
    _token = (login or {}).get("access_token")
    if not _token:
        fail("login answered without an access_token")
    ok("owner login")

    # 3) day one has no demo rows: every page a pharmacist opens first must answer with an empty list,
    #    not a 500 from code that assumes a row exists
    month = date.today().strftime("%Y-%m")
    for path in (
        "/medicines",
        "/customers",
        "/sales",
        "/branches",
        "/users",
        "/settings",
        "/security/backups",
        "/attendance/report?month=" + urllib.parse.quote(month),
    ):
        call("GET", path)
    ok("every first-day page answers on an empty database")

    # 3b) the till is a single page app served by nginx: a bookmark or a refresh on a deep link must come back
    #     with the app shell, and that shell must be the built bundle. A 404 here is a pharmacist locked out of
    #     the till on Monday morning; an index pointing at /src/ is a dev server, not a production build.
    for deep in ("/", "/pos", "/medicines"):
        status, ctype, body = page(deep)
        if status != 200:
            fail(f"GET {deep} -> {status}, wanted 200 (the SPA fallback is what makes a bookmark work)")
        if "text/html" not in ctype:
            fail(f"GET {deep} answered {ctype!r}, wanted text/html: nginx is not serving the app shell")
        if '<div id="root"' not in body:
            fail(f"GET {deep} served a page without the app root element")
        if "/assets/" not in body:
            fail(f"GET {deep} served an index that does not load the built bundle (/assets/): a dev index in production")
        if "/src/main" in body:
            fail(f"GET {deep} served the dev entry (/src/main): this is not a production build")
    ok("deep links (/pos, /medicines) and / all serve the built app shell")

    # 4) a medicine with its opening stock: the form a new pharmacy fills in first
    expiry = (date.today() + timedelta(days=365)).isoformat()
    medicine = call("POST", "/medicines", {
        "name_en": "Production walk paracetamol",
        "name_ar": "باراسيتامول تجربة الإنتاج",
        "barcode": "PW-0001",
        "category": "General",
        "dosage_form": "Tablet",
        "purchase_price": 5.0,
        "selling_price": 10.0,
        "min_stock": 2,
        "initial_quantity": 10,
        "batch_number": "PW-B1",
        "expiry_date": expiry,
        "branch_id": 1,
    })
    medicine_id = medicine.get("id") if isinstance(medicine, dict) else None
    if not medicine_id:
        fail(f"the medicine was created but the answer has no id: {medicine}")
    ok(f"medicine created with opening stock (id {medicine_id})")

    # 5) a customer, the second thing the till asks for
    customer = call("POST", "/customers", {
        "name_en": "Production walk customer",
        "name_ar": "عميل تجربة الإنتاج",
        "phone": "01000000001",
        "address": "Production walk address",
    })
    ok("customer created")

    # 6) the drawer, the sale, and the close: the money path end to end
    shift = call("POST", "/shifts/open", {"branch_id": 1, "opening_cash": 100})
    shift_id = shift.get("id") if isinstance(shift, dict) else None
    if not shift_id:
        fail(f"the shift opened but the answer has no id: {shift}")
    sale = call("POST", "/sales", {
        "branch_id": 1,
        "items": [{"medicine_id": medicine_id, "quantity": 1}],
        "payment_method": "cash",
        "amount_paid": 10.0,
    })
    total = float(sale.get("total_amount") or 0)
    if abs(total - 10.0) > 0.001:
        fail(f"the sale totalled {total}, wanted 10.0: the catalogue price was not used")
    call("POST", f"/shifts/{shift_id}/close", {"counted_cash": 110.0})
    ok("shift opened, one cash sale written, shift closed")

    # 7) the stock really moved: the sale must have taken the unit off the batch. Read it back from the catalogue
    #    list, which is the shape a screen actually uses; /api/medicines/{id} is a PUT-only route, so a GET there is
    #    a 405 and proves nothing about stock.
    rows = call("GET", "/medicines?search=PW-0001&branch_id=1")
    row = next((r for r in rows if r.get("barcode") == "PW-0001"), None) if isinstance(rows, list) else None
    if row is None:
        fail(f"the medicine is missing from its own search: {rows}")
    left = row.get("available_quantity")
    if left is None:
        fail(f"the catalogue row does not say what is available, so the stock move cannot be proven: {row}")
    if int(left) != 9:
        fail(f"stock after one sale is {left}, wanted 9")
    ok("stock went from 10 to 9, read back from the catalogue")

    # 8) a setting saves and reads back: the settings page is the first thing an owner changes
    call("PUT", "/settings", {"settings": {"near_expiry_days": "45"}})
    settings = call("GET", "/settings")
    if str(settings.get("near_expiry_days")) != "45":
        fail(f"near_expiry_days read back as {settings.get('near_expiry_days')}, wanted 45")
    ok("a setting saved and read back")

    # 9) a real backup on the production database, and it is listed
    call("POST", "/security/backup")
    backups = call("GET", "/security/backups")
    rows = backups if isinstance(backups, list) else (backups or {}).get("backups", [])
    if not rows:
        fail("a backup was taken but the listing is empty")
    ok(f"backup written and listed ({len(rows)} file(s))")

    # 10) a bad request is a named refusal, not a 500 and not a stack trace
    bad = call("POST", "/medicines", {"name_en": "no barcode"}, expect=(400, 422))
    if not (isinstance(bad, dict) and (bad.get("detail") or bad.get("code"))):
        fail(f"an invalid medicine answered {bad}, wanted a detail or a code")
    call("GET", "/suppliers/999999/statement", expect=(404,))
    ok("an invalid write and a missing row are both named refusals")

    print("PRODUCTION-WALK-OK")


if __name__ == "__main__":
    main()

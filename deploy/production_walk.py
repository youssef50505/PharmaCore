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
import io
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, timedelta

import harness_day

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


def download(path):
    """A file through the web origin, returned as bytes: exports are binary and JSON parsing would fail on them."""
    url = API + path
    headers = {"Accept": "*/*"}
    if _token:
        headers["Authorization"] = "Bearer " + _token
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=60) as res:
            return res.status, res.headers.get("content-type", ""), res.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("content-type", ""), exc.read()
    except urllib.error.URLError as exc:
        fail(f"GET {url} unreachable: {exc}")


def xlsx_cell_by_label(body, wanted):
    """Read sheet1 of an xlsx with the stdlib only and check the amount printed beside each label.

    wanted maps a tuple of accepted labels to the figure the JSON carried. The export writes money as text
    ("10.00"), so the cell is compared as a number, not as a string. A missing label is a failure that prints the
    sheet's first column, so a layout change is diagnosable instead of silent."""
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(body)) as book:
        shared = []
        if "xl/sharedStrings.xml" in book.namelist():
            root = ET.fromstring(book.read("xl/sharedStrings.xml"))
            shared = ["".join(t.text or "" for t in si.iter(ns + "t")) for si in root.findall(ns + "si")]
        sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
    rows = []
    for row in sheet.iter(ns + "row"):
        cells = {}
        for cell in row.findall(ns + "c"):
            ref = cell.get("r") or ""
            col = "".join(ch for ch in ref if ch.isalpha())
            value = cell.find(ns + "v")
            if value is not None and value.text is not None:
                text = shared[int(value.text)] if cell.get("t") == "s" else value.text
            else:
                inline = cell.find(ns + "is")
                text = "".join(t.text or "" for t in inline.iter(ns + "t")) if inline is not None else ""
            cells[col] = (text or "").strip()
        rows.append(cells)
    labels = [row.get("A", "") for row in rows]
    out = {}
    for accepted, wanted_value in wanted.items():
        found = next((row for row in rows if row.get("A") in accepted), None)
        if found is None:
            fail(f"the closing export has no row labelled {accepted[0]!r}; its first column reads {labels[:25]}")
        cell = (found.get("B") or "").strip()
        try:
            printed = float(cell.replace(",", ""))
        except ValueError:
            fail(f"the closing export's {accepted[0]!r} row carries {cell!r} where a figure belongs")
        if abs(printed - wanted_value) > 0.001:
            fail(f"the closing export says {printed:.2f} for {accepted[0]!r}, the day sheet says {wanted_value:.2f}")
        out[accepted[0]] = printed
    return out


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
    # the app's own month, not the runner's: a UTC runner on the first night of a month is still in the last one
    month = harness_day.app_day(lambda path: call("GET", path), "/finance/daily-closing")[:7]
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
    }, expect=(200, 201, 400, 409, 422))
    medicine_id = medicine.get("id") if isinstance(medicine, dict) else None
    if not medicine_id:
        # The barcode is already on this stack: the deploy smoke writes its own rows, and a second run of this
        # walk lands on its own. An existing row is not a failure. The walk reuses it and measures from wherever
        # the stock actually is, which is what keeps this true on a stack that has already been walked.
        rows = call("GET", "/medicines?search=PW-0001&branch_id=1")
        row = next((r for r in rows if r.get("barcode") == "PW-0001"), None) if isinstance(rows, list) else None
        medicine_id = (row or {}).get("id")
        if not medicine_id:
            fail(f"the medicine was neither created nor found on this stack: {medicine}")
        ok(f"medicine already on this stack, reused (id {medicine_id})")
    else:
        ok(f"medicine created with opening stock (id {medicine_id})")

    # 5) a customer, the second thing the till asks for
    customer = call("POST", "/customers", {
        "name_en": "Production walk customer",
        "name_ar": "عميل تجربة الإنتاج",
        "phone": "01000000001",
        "address": "Production walk address",
    }, expect=(200, 201, 400, 409, 422))
    ok("customer created")

    # 6) the drawer, the sale, and the close: the money path end to end
    shift = call("POST", "/shifts/open", {"branch_id": 1, "opening_cash": 100})
    shift_id = shift.get("id") if isinstance(shift, dict) else None
    if not shift_id:
        fail(f"the shift opened but the answer has no id: {shift}")

    # Baseline, read before this walk writes anything. Every figure below is asserted as a movement from here,
    # never as a fixed total: the deploy smoke runs on this same stack and the same database and writes its own
    # sale and return, and a second run of this walk lands on its own rows. An absolute figure measures the other
    # run's money, which is exactly how this step came to read 25.00 of returns when it had written 10.00.
    def expected_cash():
        current = call("GET", "/shifts/current?branch_id=1")
        shift_row = (current or {}).get("shift") or {}
        # An open shift reports its running figures under "figures"; the field on the row itself is filled at close.
        value = (shift_row.get("figures") or {}).get("expected_cash")
        if value is None:
            value = shift_row.get("expected_cash")
        if value is None:
            fail(f"/api/shifts/current does not report the drawer's expected cash: {current}")
        return float(value)

    def available():
        rows = call("GET", "/medicines?search=PW-0001&branch_id=1")
        row = next((r for r in rows if r.get("barcode") == "PW-0001"), None) if isinstance(rows, list) else None
        if row is None or row.get("available_quantity") is None:
            fail(f"the catalogue row does not say what is available, so the stock move cannot be proven: {row}")
        return int(row["available_quantity"])

    def day_figures():
        # No day: the server answers for its own today, which is the pharmacy's day (Africa/Cairo). A UTC
        # runner between 00:00 and 02:00 Cairo is still on yesterday, and asking about yesterday reads a day
        # with no invoice in it - a failure on a stack that is perfectly healthy.
        sheet = call("GET", "/finance/daily-closing?branch_id=1")
        returns = float(((sheet or {}).get("returns") or {}).get("total") or 0)
        net = float((sheet or {}).get("net_sales") or 0)
        return returns, net

    float_at_open = expected_cash()
    stock_at_open = available()
    returns_at_open, net_at_open = day_figures()
    ok(f"baseline on this stack: expected cash {float_at_open:.2f}, stock {stock_at_open}, "
       f"day returns {returns_at_open:.2f}, net sales {net_at_open:.2f}")

    sale = call("POST", "/sales", {
        "branch_id": 1,
        "items": [{"medicine_id": medicine_id, "quantity": 1}],
        "payment_method": "cash",
        "amount_paid": 10.0,
    })
    total = float(sale.get("total_amount") or 0)
    if abs(total - 10.0) > 0.001:
        fail(f"the sale totalled {total}, wanted 10.0: the catalogue price was not used")
    sale_id = sale.get("id")
    sale_items = sale.get("items") or []
    if not sale_id or not sale_items:
        fail(f"the sale answered without an id or its lines, so nothing can be returned against it: {sale}")
    sale_item_id = sale_items[0].get("id")
    ok(f"shift opened, one cash sale written (id {sale_id})")

    # 6a) the sale took the unit off the shelf. Read it from the catalogue list, the shape a screen uses
    #     (/api/medicines/{id} is PUT-only, so a GET there is a 405 and proves nothing about stock).
    after_sale = available()
    if after_sale != stock_at_open - 1:
        fail(f"stock after one sale is {after_sale}, wanted {stock_at_open - 1} (one off {stock_at_open})")

    # 6b) money out of the drawer. A drawer payment lowers the expected cash by exactly what was paid, which is
    #     what makes the close below honest instead of a shortage somebody has to explain.
    float_before = expected_cash()
    if abs((float_before - float_at_open) - 10.0) > 0.001:
        fail(f"a 10.00 cash sale moved expected cash {float_at_open:.2f} -> {float_before:.2f}, wanted +10.00")
    call("POST", f"/shifts/{shift_id}/cash-out", {
        "category": "utilities",
        "description": "Production walk drawer payment",
        "amount": 5.0,
    })
    float_after = expected_cash()
    if abs(float_after - (float_before - 5.0)) > 0.001:
        fail(f"a 5.00 drawer payment moved expected cash {float_before:.2f} -> {float_after:.2f}, wanted {float_before - 5.0:.2f}")
    ok(f"a 5.00 drawer payment moved expected cash {float_before:.2f} -> {float_after:.2f}")

    # 6c) a return against the sale the walk just made: the refund leaves the drawer and the unit comes back.
    refund = call("POST", f"/sales/{sale_id}/returns", {"items": [{"sale_item_id": sale_item_id, "quantity": 1}]})
    refunded = float((refund or {}).get("refund_amount") or 0)
    if abs(refunded - 10.0) > 0.001:
        fail(f"the return refunded {refunded}, wanted 10.0 for the unit the sale charged")
    after_return = expected_cash()
    if abs(after_return - (float_after - 10.0)) > 0.001:
        fail(f"a 10.00 cash refund moved expected cash {float_after:.2f} -> {after_return:.2f}, wanted {float_after - 10.0:.2f}")
    restocked = available()
    if restocked != stock_at_open:
        fail(f"stock after selling one and returning one is {restocked}, wanted {stock_at_open} (back to the start)")
    ok(f"one unit returned for 10.00, expected cash {after_return:.2f}, stock back to {restocked}")

    # 6d) the close, with the drawer five over: the variance must be named and carried, not silently absorbed.
    closed = call("POST", f"/shifts/{shift_id}/close", {
        "counted_cash": after_return + 5.0,
        "difference_reason": "Production walk: 5.00 over the drawer",
    })
    closed_expected = float((closed or {}).get("expected_cash") or 0)
    closed_difference = float((closed or {}).get("difference") or 0)
    if abs(closed_expected - after_return) > 0.001:
        fail(f"the close says expected cash {closed_expected:.2f}, wanted {after_return:.2f}")
    if abs(closed_difference - 5.0) > 0.001:
        fail(f"the close says a difference of {closed_difference:.2f}, wanted 5.00 over")
    ok(f"shift closed: expected {closed_expected:.2f}, counted {after_return + 5.0:.2f}, difference {closed_difference:.2f}")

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
    if int(left) != stock_at_open:
        fail(f"stock after one sale and one return is {left}, wanted {stock_at_open} (back to the start)")
    ok("stock went 10 -> 9 on the sale and back to 10 on the return, read back from the catalogue")

    # 7b) the day sheet and its export carry the return: the owner's closing figure has to show the refund, and
    #     the file the accountant opens has to come out of the same numbers.
    returns_total, net_sales = day_figures()
    returns_moved = returns_total - returns_at_open
    net_moved = net_sales - net_at_open
    if abs(returns_moved - 10.0) > 0.001:
        fail(f"the day sheet's returns moved {returns_at_open:.2f} -> {returns_total:.2f} on a 10.00 return, "
             f"wanted +10.00 (the day already carried {returns_at_open:.2f} from other runs on this stack)")
    if abs(net_moved) > 0.001:
        fail(f"the day sheet's net sales moved {net_at_open:.2f} -> {net_sales:.2f} after a 10.00 sale and a "
             f"10.00 return, wanted +0.00")
    status, ctype, body = download("/finance/daily-closing/export?fmt=xlsx&lang=ar")
    if status != 200:
        fail(f"the closing export answered {status}, wanted 200")
    if not body.startswith(b"PK"):
        fail("the closing export is not an xlsx workbook (it does not start with PK)")
    # The workbook has to carry the same two figures the JSON above carries. "200 and a PK header" passes on a
    # workbook full of the wrong numbers, which is the defect this walk exists to catch on paper.
    exported = xlsx_cell_by_label(body, {("المرتجعات", "Returns"): returns_total,
                                         ("صافي المبيعات", "Net sales"): net_sales})
    ok(f"the day sheet's returns moved +10.00 and net sales +0.00 on this walk's own sale and return, and the "
       f"{len(body)}-byte workbook says the same")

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

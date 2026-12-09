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
import calendar
import io
import json
import os
import sys
import time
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


def call(method, path, body=None, token=True, expect=(200, 201), soft=False):
    """One request through the web origin. Returns the decoded JSON body.

    `soft` answers None instead of ending the walk when the status is not in `expect`. It exists for the one place
    that has to poll a stack which is deliberately restarting under it (the restore), not as a way to ignore errors."""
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
        if soft:
            return None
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


def month_bounds(month):
    """First and last day of a YYYY-MM month, so the declaration and the ledger are asked about the same days."""
    year, mon = int(month[:4]), int(month[5:7])
    return date(year, mon, 1), date(year, mon, calendar.monthrange(year, mon)[1])


def trial_balance_between(first, last, branch_id=1):
    """The trial balance over a date range: the declaration is monthly, so the ledger has to be read monthly too."""
    tb = call("GET", f"/ledger/trial-balance?date_from={first.isoformat()}&date_to={last.isoformat()}"
                     f"&branch_id={branch_id}")
    if not isinstance(tb, dict) or "accounts" not in tb:
        fail(f"/api/ledger/trial-balance answered without its accounts: {tb}")
    return tb


def balance_of(tb, code):
    """One account's balance, debit minus credit."""
    row = next((a for a in (tb.get("accounts") or []) if a.get("code") == code), None)
    return float((row or {}).get("balance") or 0)


def step_supplier():
    """11) A supplier, created and read back with the terms the form was given.

    A stack that already carries this supplier (the deploy smoke writes its own rows and a second run of the walk
    lands on its own) reuses it, and its terms are checked all the same: the check is that the form's values
    survive the round trip, not that the row is new."""
    name = "Production walk supplier"
    created = call("POST", "/suppliers", {
        "name_en": name,
        "name_ar": "مورد تجربة الإنتاج",
        "phone": "01000000002",
        "address": "Production walk address",
        "payment_terms": "Net 15",
    }, expect=(200, 201, 400, 409, 422))
    supplier_id = created.get("id") if isinstance(created, dict) else None
    if not supplier_id:
        rows = call("GET", "/suppliers")
        row = next((r for r in rows if (r.get("name_en") or "") == name), None) if isinstance(rows, list) else None
        supplier_id = (row or {}).get("id")
        if not supplier_id:
            fail(f"the supplier was neither created nor found on this stack: {created}")
    rows = call("GET", "/suppliers")
    row = next((r for r in rows if r.get("id") == supplier_id), None) if isinstance(rows, list) else None
    if row is None:
        fail(f"supplier {supplier_id} is missing from its own list")
    if (row.get("payment_terms") or "") != "Net 15":
        fail(f"the supplier reads back with terms {row.get('payment_terms')!r}, wanted 'Net 15': "
             f"the terms the form was given were not saved")
    if (row.get("phone") or "") != "01000000002":
        fail(f"the supplier reads back with phone {row.get('phone')!r}, wanted '01000000002'")
    balance = float(row.get("balance_due") or 0)
    ok(f"supplier created and read back: terms {row.get('payment_terms')!r}, phone {row.get('phone')!r}, "
       f"balance {balance:.2f}")
    return supplier_id, balance


def step_purchase_receipt(medicine_id, supplier_id, stock_before, balance_before, available):
    """12) A purchase order and its receipt: stock and the payable both move by the order's own figures.

    The receipt's own total is compared with the sum of the lines it received, and the payable with that receipt
    plus the order's tax, because the tax is what the ledger books onto the supplier. The order's printed total is
    then compared with its goods plus its tax (#2515): the order is the paper the supplier packs and bills against,
    and a total that leaves the tax out disagrees with the receipt, the payable and the statement. The figures
    asserted here are the ones the printed document is built from, not text parsed back out of the PDF. The
    order's tax is derived from its goods at 7% in this step rather than written down, so the figures the gate
    checks are arithmetic on the order, not a number someone typed."""
    qty, unit_cost = 5, 5.0
    # The tax is derived, never written down: 7.00 on 25.00 of goods is 28%, a rate no order produces, and a gate
    # built on a hand-set number proves the fixture's coincidence instead of the arithmetic it is meant to guard.
    tax = round(qty * unit_cost * 0.07, 2)
    order = call("POST", "/purchases", {
        "supplier_id": supplier_id,
        "branch_id": 1,
        "tax_amount": tax,
        "items": [{"medicine_id": medicine_id, "quantity_ordered": qty, "unit_cost": unit_cost}],
    })
    po_id = (order or {}).get("id")
    if not po_id:
        fail(f"the purchase order answered without an id: {order}")
    row = next((p for p in call("GET", "/purchases?limit=20") if p.get("id") == po_id), None)
    if row is None:
        fail(f"purchase order {po_id} is missing from its own list")
    items = row.get("items") or []
    goods = sum(int(i.get("quantity_ordered") or 0) * float(i.get("unit_cost") or 0) for i in items)
    if abs(goods - qty * unit_cost) > 0.001:
        fail(f"the order's lines add up to {goods:.2f}, wanted {qty * unit_cost:.2f}")
    if abs(float(row.get("tax_amount") or 0) - tax) > 0.001:
        fail(f"the order kept tax {row.get('tax_amount')}, wanted {tax:.2f}")
    printed = row.get("printed_totals") or {}
    if not printed:
        fail(f"the order does not report the figures its document prints: {row}")
    if abs(float(printed.get("goods") or 0) - goods) > 0.001:
        fail(f"the printed order's goods are {printed.get('goods')}, its own lines add up to {goods:.2f}")
    want_total = goods + tax
    if abs(float(printed.get("total") or 0) - want_total) > 0.001:
        fail(f"the printed order totals {printed.get('total')}, its goods {goods:.2f} plus {tax:.2f} of tax "
             f"come to {want_total:.2f}")
    item = (items or [{}])[0]
    received = call("POST", f"/purchases/{po_id}/receive", {
        "items": [{
            "item_id": item.get("id"),
            "quantity_received": qty,
            "batch_number": "PW-PO1",
            "expiry_date": (date.today() + timedelta(days=400)).isoformat(),
        }],
    })
    if (received or {}).get("status") not in ("received", "partial"):
        fail(f"the receipt answered {received}, wanted a received order")
    received_value = float((received or {}).get("received_value") or 0)
    lines = sum(float(i.get("line_total") or 0) for i in items)
    if abs(received_value - lines) > 0.001:
        fail(f"the receipt totals {received_value:.2f}, its own lines add up to {lines:.2f}")
    stock_after = available()
    if stock_after != stock_before + qty:
        fail(f"stock after receiving {qty} is {stock_after}, wanted {stock_before + qty}")
    sup = next((r for r in call("GET", "/suppliers") if r.get("id") == supplier_id), None)
    balance_after = float((sup or {}).get("balance_due") or 0)
    moved = balance_after - balance_before
    if abs(moved - (received_value + tax)) > 0.001:
        fail(f"the payable moved {moved:.2f} on a receipt of {received_value:.2f} plus {tax:.2f} of tax, "
             f"wanted {received_value + tax:.2f}")
    ok(f"purchase order received: stock {stock_before} -> {stock_after}, payable {balance_before:.2f} -> "
       f"{balance_after:.2f} (the receipt's {received_value:.2f} plus {tax:.2f} tax)")
    return balance_after


def step_transfer(medicine_id, available):
    """13) A transfer on the road: the valuation still reconciles with 1200 while the goods are in flight.

    Shipping takes the goods out of the source batch and receiving writes them into a batch at the destination, so
    in between they exist in no batch row at all. The ledger knows that - transfer_out and transfer_in net to
    nothing - so 1200 keeps carrying the value; every figure built from batches alone therefore reads low by the
    value in flight, and a pharmacist tying the valuation to the balance sheet mid-transfer found money missing
    with nothing on any screen to explain it (#2516). This step is the one that would have caught it."""
    branch = call("POST", "/branches", {
        "name_en": "Production walk second branch",
        "name_ar": "فرع تجربة الإنتاج",
        "code": "PW-B2",
    }, expect=(200, 201, 400, 409, 422))
    to_branch = branch.get("id") if isinstance(branch, dict) else None
    if not to_branch:
        # a second run of this walk lands on its own branch; an existing one is not a failure
        found = call("GET", "/branches")
        row = next((b for b in (found if isinstance(found, list) else []) if (b.get("code") or "") == "PW-B2"), None)
        to_branch = (row or {}).get("id")
        if not to_branch:
            fail(f"the second branch was neither created nor found on this stack: {branch}")

    # every figure here is branch 1's, the same scope as the ledger read beside it: the valuation and 1200 have to be
    # asked about the same shelf
    day = harness_day.app_day(lambda path: call("GET", path), "/finance/daily-closing")

    def figures(branch_id=1):
        path = f"/inventory/overview?branch_id={branch_id}" if branch_id else "/inventory/overview"
        v = (call("GET", path) or {}).get("valuation") or {}
        for key in ("cost_value", "in_transit_cost_value", "cost_value_with_in_transit"):
            if v.get(key) is None:
                fail(f"/api/inventory/overview does not report {key}, so the valuation cannot be tied to the "
                     f"ledger: {v}")
        return {k: float(v[k]) for k in ("cost_value", "in_transit_cost_value", "cost_value_with_in_transit")}

    def ledger_1200():
        return balance_of(trial_balance_between(date.fromisoformat(day), date.fromisoformat(day), 1), "1200")

    before = figures()
    before_all = figures(None)  # the whole pharmacy, which is what 1200 covers
    ledger_before = ledger_1200()
    gap = before["cost_value"] - ledger_before
    box_cost = 5.0  # the unit cost step 12 received its five boxes at
    transfer = call("POST", "/transfers/ship", {
        "from_branch_id": 1, "to_branch_id": to_branch, "medicine_id": medicine_id, "quantity": 1,
    })
    transfer_id = (transfer or {}).get("id")
    if not transfer_id:
        fail(f"the transfer answered without an id: {transfer}")

    on_road = figures()
    if abs(on_road["in_transit_cost_value"] - box_cost) > 0.001:
        fail(f"one box on the road is valued {on_road['in_transit_cost_value']:.2f}; it cost {box_cost:.2f}")
    if abs(on_road["cost_value"] - (before["cost_value"] - box_cost)) > 0.001:
        fail(f"the shelf reads {on_road['cost_value']:.2f} with a box in flight, it read {before['cost_value']:.2f} "
             f"before the transfer and the box cost {box_cost:.2f}")
    if abs(on_road["cost_value_with_in_transit"] - before["cost_value"]) > 0.001:
        fail(f"the pharmacy was worth {before['cost_value']:.2f} before the transfer and "
             f"{on_road['cost_value_with_in_transit']:.2f} with a box on the road: shipping stock changed what the "
             f"stock is worth")
    ledger_on_road = ledger_1200()
    if abs(ledger_on_road - ledger_before) > 0.001:
        fail(f"1200 moved from {ledger_before:.2f} to {ledger_on_road:.2f} on a branch-to-branch transfer, which "
             f"never changes what the pharmacy owns")
    apart = on_road["cost_value_with_in_transit"] - ledger_on_road
    if abs(apart - gap) > 0.001:
        fail(f"with a box in flight the valuation {on_road['cost_value_with_in_transit']:.2f} and 1200 "
             f"{ledger_on_road:.2f} are {apart:.2f} apart; they were {gap:.2f} apart before the transfer, so the "
             f"goods on the road are missing from the valuation")
    row = next((r for r in call("GET", "/transfers/in-transit") if r.get("id") == transfer_id), None)
    if row is None:
        fail(f"transfer {transfer_id} is in flight but missing from /transfers/in-transit")
    if abs(float(row.get("value") or 0) - box_cost) > 0.001:
        fail(f"the transfers screen values the transfer at {row.get('value')}; it cost {box_cost:.2f}")
    call("POST", f"/transfers/{transfer_id}/receive")
    after = figures()
    after_all = figures(None)
    if abs(after["in_transit_cost_value"]) > 0.001:
        fail(f"the transfer was received and {after['in_transit_cost_value']:.2f} is still on the road")
    if abs(after_all["cost_value"] - before_all["cost_value"]) > 0.001:
        fail(f"after the receipt the pharmacy's stock reads {after_all['cost_value']:.2f}; it read "
             f"{before_all['cost_value']:.2f} before the transfer, so the two boxes landed nowhere")
    if abs(after["cost_value"] - (before["cost_value"] - box_cost)) > 0.001:
        fail(f"branch 1 sent a box away and reads {after['cost_value']:.2f}; it read {before['cost_value']:.2f} "
             f"before the transfer and the box cost {box_cost:.2f}")
    ok(f"transfer in flight: branch 1 shelf {on_road['cost_value']:.2f} plus {on_road['in_transit_cost_value']:.2f} "
       f"on the road equals 1200 at {ledger_on_road:.2f}; received, the pharmacy is back to "
       f"{after_all['cost_value']:.2f}")
    return after


def step_declaration():
    """14) The VAT declaration, and the figure it prints is the ledger's own.

    `net_vat_payable` is the output VAT less the input VAT the ledger booked, so it must equal minus the balance of
    2100 over the same month; the sign flips because a credit balance reads negative in the trial balance. Asked
    monthly, because the declaration is a month and a day's ledger cannot answer for it."""
    month = harness_day.app_day(lambda path: call("GET", path), "/finance/daily-closing")[:7]
    first, last = month_bounds(month)
    vat = call("GET", f"/reports/vat?month={month}&branch_id=1")
    if not isinstance(vat, dict) or vat.get("net_vat_payable") is None:
        fail(f"/api/reports/vat answered without a net_vat_payable for {month}: {vat}")
    tb = trial_balance_between(first, last)
    ledger_vat = -balance_of(tb, "2100")
    printed = float(vat.get("net_vat_payable") or 0)
    if abs(printed - ledger_vat) > 0.01:
        fail(f"the declaration prints {printed:.2f} net VAT payable for {month} and the ledger's 2100 over the "
             f"same month says {ledger_vat:.2f}: the paper and the books disagree")
    ok(f"declaration for {month}: net VAT payable {printed:.2f} equals minus the ledger's 2100 balance "
       f"({balance_of(tb, '2100'):.2f}); collected {float(vat.get('tax_collected') or 0):.2f}, "
       f"refunded {float(vat.get('tax_refunded') or 0):.2f}, input {float(vat.get('input_vat') or 0):.2f}")
    return printed


def step_restore(read_figures):
    """15) A backup, a restore of it, and the same four figures before and after.

    The marker customer is written after the snapshot is taken, so it has to be gone once the snapshot is back.
    That is what proves the restore replaced the database instead of answering 200 and changing nothing; the four
    figures alone would pass on a stack where the restore did nothing at all."""
    global _token
    snapshot = call("POST", "/security/backup")
    filename = (snapshot or {}).get("filename")
    if not filename:
        fail(f"the backup answered without a filename: {snapshot}")
    before = read_figures()
    marker = "Production walk restore marker"
    call("POST", "/customers", {"name_en": marker, "name_ar": "علامة استرجاع", "phone": "01000000003",
                                  "address": "Production walk restore marker"})
    found = call("GET", "/customers?search=" + urllib.parse.quote("01000000003"))
    if not any((c.get("name_en") or "") == marker for c in (found if isinstance(found, list) else [])):
        fail(f"the marker customer is not readable before the restore, so a restore that removed it would prove "
             f"nothing: {found}")
    call("POST", f"/security/restore/{urllib.parse.quote(filename)}/dry-run")
    call("POST", f"/security/restore/{urllib.parse.quote(filename)}", {"confirm": filename})
    # the restore replaces the database. On PostgreSQL the pool drops its connections for a moment, so the first
    # request after it can fail while the stack is healthy: wait for health before trusting anything that follows,
    # rather than reading a dropped connection as a failed restore.
    healthy = False
    for _ in range(30):
        if call("GET", "/health", token=False, soft=True):
            healthy = True
            break
        time.sleep(0.5)
    if not healthy:
        fail("the stack did not answer /api/health within 15s of the restore")
    # sign in again rather than assume a token issued before the restore still works
    login = call("POST", "/auth/login", {"username": "admin", "password": PASSWORD}, token=False)
    _token = (login or {}).get("access_token") or _token
    if not _token:
        fail("login answered without an access_token after the restore")
    after = read_figures()
    differing = [f"{key}: {before[key]:.2f} before, {after.get(key)} after"
                 for key in before if abs(before[key] - float(after.get(key) or 0)) > 0.001]
    if differing:
        fail("the restore did not put the snapshot back: " + "; ".join(differing))
    found = call("GET", "/customers?search=" + urllib.parse.quote("01000000003"))
    if any((c.get("name_en") or "") == marker for c in (found if isinstance(found, list) else [])):
        fail("the marker customer written after the backup survived the restore: the snapshot was not put back")
    ok(f"backup {filename} restored and the four figures are identical: "
       + ", ".join(f"{key} {before[key]:.2f}" for key in before)
       + ", and the marker written after the snapshot is gone")
    return after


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

    def app_day():
        """The app's own today. Never the runner's: a UTC runner between 00:00 and 02:00 Cairo is still on
        yesterday, and a day this script computed itself asks the books about a day with no invoice in it."""
        return harness_day.app_day(lambda path: call("GET", path), "/finance/daily-closing")

    def day_figures():
        # No day: the server answers for its own today, which is the pharmacy's day (Africa/Cairo). A UTC
        # runner between 00:00 and 02:00 Cairo is still on yesterday, and asking about yesterday reads a day
        # with no invoice in it - a failure on a stack that is perfectly healthy.
        sheet = call("GET", "/finance/daily-closing?branch_id=1")
        ret = (sheet or {}).get("returns") or {}
        returns = float(ret.get("total") or 0)
        net = float((sheet or {}).get("net_sales") or 0)
        # the rail the money came back on, so a card refund can be proven on the sheet and not only in the drawer
        card = sum(float(r.get("amount") or 0) for r in (ret.get("by_method") or []) if (r.get("method") or "") == "card")
        return returns, net, card

    def trial_balance():
        # the app's day, not this runner's: the trial balance has to cover the day the sales above landed on
        day = app_day()
        tb = call("GET", "/ledger/trial-balance?date_from=" + day + "&date_to=" + day + "&branch_id=1")
        if not isinstance(tb, dict) or "accounts" not in tb:
            fail(f"/api/ledger/trial-balance answered without its accounts: {tb}")
        return tb

    def account_balance(tb, code):
        """One account's balance, debit minus credit. 6600 is the shortage expense, 4700 the overage income."""
        row = next((a for a in (tb.get("accounts") or []) if a.get("code") == code), None)
        return float((row or {}).get("balance") or 0)

    def profit_loss():
        # the app's month, for the same reason as the day above
        pl = call("GET", "/reports/profit-loss?month=" + app_day()[:7] + "&branch_id=1")
        if not isinstance(pl, dict) or pl.get("net_profit") is None:
            fail(f"/api/reports/profit-loss answered without a net profit: {pl}")
        return pl

    float_at_open = expected_cash()
    stock_at_open = available()
    returns_at_open, net_at_open, card_at_open = day_figures()
    tb_at_open = trial_balance()
    shortage_at_open = account_balance(tb_at_open, "6600")
    overage_at_open = account_balance(tb_at_open, "4700")
    ok(f"baseline on this stack: expected cash {float_at_open:.2f}, stock {stock_at_open}, "
       f"day returns {returns_at_open:.2f} (card {card_at_open:.2f}), net sales {net_at_open:.2f}, "
       f"6600 at {shortage_at_open:.2f}, 4700 at {overage_at_open:.2f}")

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
    # a return line says what condition the goods came back in; the API refuses one that does not (#2014)
    refund = call("POST", f"/sales/{sale_id}/returns",
                  {"items": [{"sale_item_id": sale_item_id, "quantity": 1, "condition": "sellable"}]})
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

    # 6e) the books saw the variance the close named. The trial balance and the profit and loss are two views of one
    #     ledger, so the day's net income has to be the same number in both, and the drawer account has to carry what
    #     the close booked. A close that names a variance nobody posted is the shape #1571 found.
    tb_after = trial_balance()
    pl = profit_loss()
    net_income = float(tb_after.get("net_income") or 0)
    net_profit = float(pl.get("net_profit") or 0)
    if abs(net_income - net_profit) > 0.01:
        fail(f"the trial balance says net income {net_income:.2f} and the profit and loss says net profit "
             f"{net_profit:.2f}: two views of one ledger disagree")
    # A drawer that is OVER is income the shop has and did not expect, so the ledger credits 4700 and debits cash;
    # 6600 is the shortage expense and only a short drawer touches it. The walk proves both sides below, so the
    # check names the account each direction belongs to instead of assuming one.
    overage_moved = account_balance(tb_after, "4700") - overage_at_open
    shortage_moved = account_balance(tb_after, "6600") - shortage_at_open
    if closed_difference > 0:
        # income accounts carry credit balances, so an overage of 5.00 moves 4700 by -5.00 on a debit-minus-credit read
        if abs(overage_moved + closed_difference) > 0.001:
            fail(f"the close booked a {closed_difference:.2f} overage and account 4700 (drawer overage) moved "
                 f"{overage_moved:.2f}, wanted {-closed_difference:.2f}")
        if abs(shortage_moved) > 0.001:
            fail(f"a {closed_difference:.2f} overage moved the shortage account 6600 by {shortage_moved:.2f}, "
                 f"wanted no movement: an over is not a shortage")
    else:
        if abs(shortage_moved + closed_difference) > 0.001:
            fail(f"the close booked a {closed_difference:.2f} shortage and account 6600 (drawer shortage) moved "
                 f"{shortage_moved:.2f}, wanted {-closed_difference:.2f}")
    ok(f"the books saw it: net income {net_income:.2f} in both views, and the {closed_difference:.2f} variance "
       f"landed on the account its direction belongs to (4700 {overage_moved:+.2f}, 6600 {shortage_moved:+.2f})")

    # 6f) a card sale and a card refund never touch the drawer. Every proof on this stack so far is cash, and cash
    #     arithmetic hides a card mistake by construction: a card sale that landed in expected cash would still close
    #     to a zero variance against a count holding money the shop never took.
    card_shift = call("POST", "/shifts/open", {"branch_id": 1, "opening_cash": 100})
    card_shift_id = (card_shift or {}).get("id") if isinstance(card_shift, dict) else None
    if not card_shift_id:
        fail(f"the second shift opened but the answer has no id: {card_shift}")
    cash_before_card = expected_cash()
    card_sale = call("POST", "/sales", {
        "branch_id": 1,
        "items": [{"medicine_id": medicine_id, "quantity": 1}],
        "payment_method": "card",
        "amount_paid": 10.0,
    })
    card_sale_id = (card_sale or {}).get("id")
    card_lines = (card_sale or {}).get("items") or []
    if not card_sale_id or not card_lines:
        fail(f"the card sale answered without an id or its lines: {card_sale}")
    cash_after_card_sale = expected_cash()
    if abs(cash_after_card_sale - cash_before_card) > 0.001:
        fail(f"a 10.00 card sale moved the drawer {cash_before_card:.2f} -> {cash_after_card_sale:.2f}, "
             f"wanted no movement: the card money never went in the till")
    card_return = call("POST", f"/sales/{card_sale_id}/returns",
                       {"items": [{"sale_item_id": card_lines[0].get("id"), "quantity": 1, "condition": "sellable"}]})
    refund_rail = (card_return or {}).get("refund_method")
    if (refund_rail or "").lower() != "card":
        fail(f"the refund of a card sale names the rail {refund_rail!r}, wanted card")
    cash_after_card_return = expected_cash()
    if abs(cash_after_card_return - cash_before_card) > 0.001:
        fail(f"a card refund moved the drawer {cash_before_card:.2f} -> {cash_after_card_return:.2f}, "
             f"wanted no movement")
    card_close = call("POST", f"/shifts/{card_shift_id}/close", {
        "counted_cash": cash_before_card,
        "difference_reason": "",
    })
    card_difference = float((card_close or {}).get("difference") or 0)
    if abs(card_difference) > 0.001:
        fail(f"the card shift closed with a difference of {card_difference:.2f}, wanted 0.00: the card money "
             f"was counted as if it were in the drawer")
    ok(f"a card sale and its refund left the drawer at {cash_before_card:.2f}, the refund named the card rail, "
       f"and the shift closed at a 0.00 difference")

    # 6g) a short drawer posts to the other account. The overage above proves 4700; without this the walk would
    #     pass on a ledger that never books a shortage at all, which is the direction that costs the owner money.
    short_shift = call("POST", "/shifts/open", {"branch_id": 1, "opening_cash": 100})
    short_shift_id = (short_shift or {}).get("id") if isinstance(short_shift, dict) else None
    if not short_shift_id:
        fail(f"the third shift opened but the answer has no id: {short_shift}")
    short_expected = expected_cash()
    short_close = call("POST", f"/shifts/{short_shift_id}/close", {
        "counted_cash": short_expected - 3.0,
        "difference_reason": "Production walk: 3.00 short in the drawer",
    })
    short_difference = float((short_close or {}).get("difference") or 0)
    if abs(short_difference + 3.0) > 0.001:
        fail(f"the short shift closed with a difference of {short_difference:.2f}, wanted -3.00")
    tb_short = trial_balance()
    shortage_after = account_balance(tb_short, "6600") - shortage_at_open
    if abs(shortage_after - 3.0) > 0.001:
        fail(f"the close booked a 3.00 shortage and account 6600 (drawer shortage) moved {shortage_after:.2f}, "
             f"wanted +3.00")
    ok(f"a 3.00 short drawer posted +{shortage_after:.2f} to account 6600, the shortage side of the same books")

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
    returns_total, net_sales, card_total = day_figures()
    returns_moved = returns_total - returns_at_open
    net_moved = net_sales - net_at_open
    card_moved = card_total - card_at_open
    # a cash return and a card refund are both returns on the sheet, and neither is a sale, so net sales stays put
    if abs(returns_moved - 20.0) > 0.001:
        fail(f"the day sheet's returns moved {returns_at_open:.2f} -> {returns_total:.2f} on a 10.00 cash return "
             f"and a 10.00 card refund, wanted +20.00 (the day already carried {returns_at_open:.2f} from other "
             f"runs on this stack)")
    if abs(net_moved) > 0.001:
        fail(f"the day sheet's net sales moved {net_at_open:.2f} -> {net_sales:.2f} after two 10.00 sales and "
             f"two 10.00 returns, wanted +0.00")
    if abs(card_moved - 10.0) > 0.001:
        fail(f"the day sheet's card returns moved {card_at_open:.2f} -> {card_total:.2f} on a 10.00 card refund, "
             f"wanted +10.00: the sheet is not saying which rail the money went back on")
    status, ctype, body = download("/finance/daily-closing/export?fmt=xlsx&lang=ar")
    if status != 200:
        fail(f"the closing export answered {status}, wanted 200")
    if not body.startswith(b"PK"):
        fail("the closing export is not an xlsx workbook (it does not start with PK)")
    # The workbook has to carry the same two figures the JSON above carries. "200 and a PK header" passes on a
    # workbook full of the wrong numbers, which is the defect this walk exists to catch on paper.
    exported = xlsx_cell_by_label(body, {("المرتجعات", "Returns"): returns_total,
                                         ("صافي المبيعات", "Net sales"): net_sales})
    ok(f"the day sheet's returns moved +20.00 (of which +10.00 card) and net sales +0.00 on this walk's own "
       f"sales and returns, and the {len(body)}-byte workbook says the same")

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

    # 11) a supplier, created and read back with the terms the form was given
    supplier_id, supplier_balance = step_supplier()

    # 12) a purchase order and its receipt: stock and the payable both move by the order's own figures
    step_purchase_receipt(medicine_id, supplier_id, available(), supplier_balance, available)

    # 13) a transfer on the road: the valuation still reconciles with 1200 while the goods are in flight
    step_transfer(medicine_id, available)

    # 14) the declaration: the figure it prints has to be the ledger's own
    step_declaration()

    # 15) the restore: a backup, a restore of it, and the same four figures on both sides
    def four_figures():
        """The four figures the restore is judged on: what is on the shelf, what is owed to the supplier, and the
        two ledger balances those two write to. Read from the screens' own endpoints, not from the database."""
        tb = trial_balance()
        supplier = next((r for r in call("GET", "/suppliers") if r.get("id") == supplier_id), None)
        return {
            "stock available": float(available()),
            "supplier payable": float((supplier or {}).get("balance_due") or 0),
            "inventory 1200": account_balance(tb, "1200"),
            "payable 2000": account_balance(tb, "2000"),
        }

    step_restore(four_figures)

    print("PRODUCTION-WALK-OK")


if __name__ == "__main__":
    main()

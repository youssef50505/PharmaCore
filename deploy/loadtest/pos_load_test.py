#!/usr/bin/env python3
"""Concurrent POS load test for a LAN pharmacy server (standard library only).

Simulates several POS terminals selling at the same time against one server and checks what must
never break when the server runs several uvicorn workers on PostgreSQL:

  oversell      more sale requests than boxes in stock: exactly `stock` succeed, stock ends at 0
  idempotency   one Idempotency-Key sent by many terminals at once: one invoice, never a 5xx
  tablets       one-tablet sales (the loose-unit path): stock falls by exactly the number that succeeded
  invoices      every invoice number is unique and the sequence has no duplicates
  soak          with --soak-minutes N: every terminal sells continuously for N minutes; no 5xx,
                and the stock decrease equals the number of successful sales

It needs a server with seeded demo data (PHARMACORE_DEMO_DATA=1) or any data that has an admin login
and one medicine with stock. Run it against a scratch database, it sells real stock.

  python deploy/loadtest/pos_load_test.py --base-url http://127.0.0.1:8000 --terminals 12
  python deploy/loadtest/pos_load_test.py --json report.json   # machine readable

Exit code 0 = every check passed, 1 = a check failed, 2 = could not run (server unreachable, no stock).
"""
import argparse
import http.client
import json
import statistics
import sys
import threading
import time
import uuid
from datetime import date, timedelta
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit


class Api:
    """One keep-alive connection per thread, like a POS terminal."""

    def __init__(self, base_url: str, timeout: float = 30.0):
        parts = urlsplit(base_url)
        self.host, self.port = parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
        self.timeout = timeout
        self.local = threading.local()
        self.token = ""
        self.latencies: list[float] = []
        self._lat_lock = threading.Lock()

    def _conn(self) -> http.client.HTTPConnection:
        c = getattr(self.local, "conn", None)
        if c is None:
            c = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
            self.local.conn = c
        return c

    def call(self, method: str, path: str, body=None, headers=None):
        hdrs = {"Content-Type": "application/json"}
        if self.token:
            hdrs["Authorization"] = "Bearer " + self.token
        hdrs.update(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        started = time.perf_counter()
        for attempt in (1, 2):
            try:
                conn = self._conn()
                conn.request(method, path, body=data, headers=hdrs)
                resp = conn.getresponse()
                raw = resp.read()
                break
            except (http.client.HTTPException, OSError):
                self.local.conn = None  # stale keep-alive socket: reconnect once
                if attempt == 2:
                    return 0, {"detail": "connection failed"}
        with self._lat_lock:
            self.latencies.append(time.perf_counter() - started)
        try:
            return resp.status, json.loads(raw or b"null")
        except ValueError:
            return resp.status, {"detail": raw[:200].decode("utf-8", "replace")}

    def login(self, username: str, password: str):
        status, body = self.call("POST", "/api/auth/login", {"username": username, "password": password})
        if status != 200:
            raise SystemExit(f"login failed: {status} {body}")
        self.token = body["access_token"]


def create_medicine(api: Api, branch_id: int, run_id: str, tag: str, boxes: int, strips: int = 1, tablets: int = 1):
    """A fresh medicine with one batch, so the test never depends on (or damages) the pharmacy's own stock."""
    expiry = (date.today() + timedelta(days=730)).isoformat()
    status, med = api.call("POST", "/api/medicines", {
        "name_en": f"LT {tag} {run_id}", "name_ar": f"اختبار {tag} {run_id}", "barcode": f"LT{run_id}{tag}",
        "purchase_price": 5, "selling_price": 8, "min_stock": 0,
        "strips_per_box": strips, "tablets_per_strip": tablets,
        "initial_quantity": boxes, "batch_number": f"LT-{run_id}-{tag}", "expiry_date": expiry, "branch_id": branch_id,
    })
    if status not in (200, 201):
        raise SystemExit(f"cannot create the test medicine: {status} {med}")
    return med["id"], strips * tablets


def get_stock(api: Api, med_id: int, branch_id: int):
    status, meds = api.call("GET", f"/api/medicines?branch_id={branch_id}&limit=500")
    for m in meds:
        if m["id"] == med_id:
            return m.get("available_quantity", 0), m.get("available_tablets", 0)
    return None, None


def sale_body(branch_id: int, med_id: int, qty: int, unit: str, key=None):
    body = {
        "branch_id": branch_id,
        "items": [{"medicine_id": med_id, "quantity": qty, "unit": unit}],
        "payment_method": "cash",
        "amount_paid": 100000,
    }
    if key:
        body["idempotency_key"] = key
    return body


def run_burst(api: Api, bodies, terminals: int, headers=None):
    def one(body):
        return api.call("POST", "/api/sales", body, headers)

    with ThreadPoolExecutor(max_workers=terminals) as pool:
        return list(pool.map(one, bodies))


def summarize(results):
    ok = [r for r in results if r[0] == 200]
    refused = [r for r in results if 400 <= r[0] < 500]
    errors = [r for r in results if r[0] == 0 or r[0] >= 500]
    return ok, refused, errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--username", default="admin")
    ap.add_argument("--password", default="admin123")
    ap.add_argument("--branch-id", type=int, default=1)
    ap.add_argument("--terminals", type=int, default=12, help="concurrent POS terminals (threads)")
    ap.add_argument("--soak-minutes", type=float, default=0,
                    help="after the burst checks, keep all terminals selling for N minutes")
    ap.add_argument("--json", dest="json_path", default="", help="write the report to this file")
    args = ap.parse_args()

    api = Api(args.base_url)
    status, _ = api.call("GET", "/api/health")
    if status != 200:
        print(f"server not healthy at {args.base_url} (status {status})", file=sys.stderr)
        return 2
    api.login(args.username, args.password)

    shift_status, shift_state = api.call("GET", f"/api/shifts/current?branch_id={args.branch_id}")
    if shift_status != 200:
        print(f"could not read the branch shift: {shift_status} {shift_state}", file=sys.stderr)
        return 2
    if shift_state.get("shift") is None:
        shift_status, shift_body = api.call("POST", "/api/shifts/open", {"branch_id": args.branch_id, "opening_cash": 0})
        if shift_status != 200:
            print(f"could not open a shift for the POS load test: {shift_status} {shift_body}", file=sys.stderr)
            return 2

    report = {"base_url": args.base_url, "terminals": args.terminals, "checks": []}

    def check(name: str, passed: bool, detail: str):
        report["checks"].append({"name": name, "passed": bool(passed), "detail": detail})
        print(("PASS " if passed else "FAIL ") + f"{name}: {detail}")

    invoices: list[str] = []

    # 1. oversell
    run_id = uuid.uuid4().hex[:8]
    med_id, _ = create_medicine(api, args.branch_id, run_id, "A", boxes=40)
    stock0, _ = get_stock(api, med_id, args.branch_id)
    attempts = stock0 + 15
    bodies = [sale_body(args.branch_id, med_id, 1, "box") for _ in range(attempts)]
    t0 = time.perf_counter()
    results = run_burst(api, bodies, args.terminals)
    elapsed = time.perf_counter() - t0
    ok, refused, errors = summarize(results)
    invoices += [r[1].get("invoice_number", "") for r in ok]
    stock1, _ = get_stock(api, med_id, args.branch_id)
    check("oversell: no server errors", not errors, f"{len(errors)} errors of {attempts} requests {sorted({r[0] for r in errors})}")
    check("oversell: sold exactly the stock", len(ok) == stock0, f"stock {stock0}, sales ok {len(ok)}, refused {len(refused)}")
    check("oversell: stock ends at zero, never negative", stock1 == 0, f"stock after = {stock1}")
    report["throughput_sales_per_s"] = round(len(ok) / elapsed, 1) if elapsed else None

    # 2. idempotency: the same key from every terminal at once
    med2_id, _ = create_medicine(api, args.branch_id, run_id, "B", boxes=20)
    key = "lt-" + uuid.uuid4().hex
    body = sale_body(args.branch_id, med2_id, 1, "box", key=key)
    before, _ = get_stock(api, med2_id, args.branch_id)
    results = run_burst(api, [body] * args.terminals, args.terminals)
    ok, refused, errors = summarize(results)
    after, _ = get_stock(api, med2_id, args.branch_id)
    distinct = {r[1].get("invoice_number") for r in ok}
    check("idempotency: no server errors", not errors, f"{len(errors)} errors {sorted({r[0] for r in errors})} {[r[1] for r in errors][:1]}")
    check("idempotency: one invoice for one key", len(distinct) == 1, f"{len(distinct)} distinct invoices from {len(ok)} answers, {len(refused)} refused {sorted({r[0] for r in refused})}")
    check("idempotency: stock fell once", before - after == 1, f"stock {before} -> {after}")
    invoices += list(distinct)

    # 3. loose-unit path (strips and tablets share one batch row, updated in Python under a row lock)
    med3_id, tpb = create_medicine(api, args.branch_id, run_id, "C", boxes=5, strips=2, tablets=10)
    _, tabs0 = get_stock(api, med3_id, args.branch_id)
    bodies = [sale_body(args.branch_id, med3_id, 1, "tablet") for _ in range(tabs0 + 10)]
    results = run_burst(api, bodies, args.terminals)
    ok, refused, errors = summarize(results)
    _, tabs1 = get_stock(api, med3_id, args.branch_id)
    invoices += [r[1].get("invoice_number", "") for r in ok]
    check("tablets: no server errors", not errors, f"{len(errors)} errors {sorted({r[0] for r in errors})} {[r[1] for r in errors][:1]}")
    check("tablets: sold exactly the tablets in stock", len(ok) == tabs0 and tabs1 == 0, f"tablets {tabs0} -> {tabs1}, sales ok {len(ok)}, refused {len(refused)}")

    # 4. invoices
    invoices = [i for i in invoices if i]
    check("invoices: all unique", len(invoices) == len(set(invoices)), f"{len(invoices)} invoices, {len(set(invoices))} unique")

    # 5. optional soak: every terminal sells 1 box per request, nonstop, for --soak-minutes.
    # The point is sustained concurrency, not stock pressure, so the medicine is given far more
    # stock than any run can sell; the check is that nothing 5xx's and the ledger stays exact.
    if args.soak_minutes > 0:
        med4_id, _ = create_medicine(api, args.branch_id, run_id, "S", boxes=10_000_000)
        stock0, _ = get_stock(api, med4_id, args.branch_id)
        deadline = time.monotonic() + args.soak_minutes * 60

        def soak_terminal(_):
            sold, failed = 0, []
            while time.monotonic() < deadline:
                r = api.call("POST", "/api/sales", sale_body(args.branch_id, med4_id, 1, "box"))
                if r[0] == 200:
                    sold += 1
                    invoices.append(r[1].get("invoice_number", ""))
                else:
                    failed.append(r[0])
            return sold, failed

        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=args.terminals) as pool:
            per_terminal = list(pool.map(soak_terminal, range(args.terminals)))
        elapsed = time.perf_counter() - t0
        sold_total = sum(t[0] for t in per_terminal)
        failures = [st for t in per_terminal for st in t[1]]
        stock1, _ = get_stock(api, med4_id, args.branch_id)
        check("soak: no failed requests", not failures,
              f"{len(failures)} failures of {sold_total + len(failures)} sales {sorted(set(failures))}")
        check("soak: stock decrease equals successful sales", stock0 - stock1 == sold_total,
              f"stock {stock0} -> {stock1}, sales ok {sold_total}")
        report["soak"] = {"minutes": args.soak_minutes, "terminals": args.terminals,
                          "sales": sold_total, "sales_per_s": round(sold_total / elapsed, 1) if elapsed else None}
        print(f"soak: {sold_total} sales in {elapsed:.0f}s by {args.terminals} terminals "
              f"({report['soak']['sales_per_s']} sales/s)")

    lat = sorted(api.latencies)
    if lat:
        report["latency_ms"] = {
            "p50": round(statistics.median(lat) * 1000, 1),
            "p95": round(lat[int(len(lat) * 0.95) - 1] * 1000, 1),
            "max": round(lat[-1] * 1000, 1),
            "requests": len(lat),
        }
        print("latency ms", report["latency_ms"], "sales/s", report["throughput_sales_per_s"])
    failed = [c for c in report["checks"] if not c["passed"]]
    report["passed"] = not failed
    if args.json_path:
        with open(args.json_path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, ensure_ascii=False)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

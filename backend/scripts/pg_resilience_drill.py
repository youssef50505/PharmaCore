"""PostgreSQL connection-layer drills against a real uvicorn engine and a PostgreSQL in a docker container.

  restart     POS terminals sell continuously (retrying a refused sale with the SAME idempotency key, like the real
              POS), PostgreSQL is restarted in the middle (`docker restart`) once or several times. Asserts: the
              engine process stays alive, the API answers 503 (never a bare 500) while the database is away, it
              serves again without restarting the engine, no invoice is duplicated, and stock fell by exactly the
              number of sales that succeeded.
  late-start  PostgreSQL is stopped, the engine is started, PostgreSQL is started a few seconds later. Asserts: the
              engine does not exit while waiting and answers /api/health 200 and logs in once the database is up.

Usage (from backend/, API deps installed, the container already running with password pharmacore):
  python scripts/pg_resilience_drill.py restart --container pgres --pg-port 5433 --soak-seconds 120 --terminals 10 --restarts 1
  python scripts/pg_resilience_drill.py late-start --container pgres --pg-port 5433
Exit code 0 only when every assertion holds.
"""
import argparse
import http.client
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND.parent / "deploy" / "loadtest"))
import pos_load_test as plt  # noqa: E402

API_PORT = 8002
FAILS: list[str] = []


def check(name: str, ok: bool, detail: str = ""):
    print(("PASS " if ok else "FAIL ") + name + (f": {detail}" if detail else ""))
    if not ok:
        FAILS.append(name)


def docker(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=180)


def wait_pg_ready(container: str, timeout: int = 90) -> float:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if docker("exec", container, "pg_isready", "-U", "postgres").returncode == 0:
            return time.time() - t0
        time.sleep(0.5)
    raise SystemExit(f"FAIL postgres in {container} not ready in {timeout}s")


def start_engine(pg_port: int, log_path: str) -> subprocess.Popen:
    env = dict(os.environ, DATABASE_URL=f"postgresql://postgres:pharmacore@127.0.0.1:{pg_port}/pharmacore",
               PHARMACORE_SECRET_KEY="ci-only-secret-key-not-for-production", PHARMACORE_DEMO_DATA="1")
    env.pop("PHARMACORE_STRICT_CONFIG", None)
    log = open(log_path, "ab")
    return subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(API_PORT)],
                            cwd=str(BACKEND), env=env, stdout=log, stderr=subprocess.STDOUT)


def health(timeout: float = 3.0) -> int:
    try:
        c = http.client.HTTPConnection("127.0.0.1", API_PORT, timeout=timeout)
        c.request("GET", "/api/health")
        return c.getresponse().status
    except OSError:
        return 0


def wait_health(proc: subprocess.Popen, timeout: int = 120) -> float:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if proc.poll() is not None:
            return -1.0
        if health() == 200:
            return time.time() - t0
        time.sleep(0.5)
    return -2.0


def tail(path: str, n: int = 60) -> None:
    try:
        print("---- engine log tail ----")
        print("\n".join(Path(path).read_text(errors="replace").splitlines()[-n:]))
    except OSError:
        pass


def show_request(path: str, rid: str, before: int = 3, after: int = 70) -> None:
    """Print the engine log around a failed request id: the head of its traceback, then the tail of it
    (the last frames and the exception line, which is what names the unclassified error)."""
    try:
        lines = Path(path).read_text(errors="replace").splitlines()
    except OSError:
        return
    hits = [i for i, ln in enumerate(lines) if rid in ln]
    print(f"---- engine log around request {rid} ({len(hits)} matching lines) ----")
    if not hits:
        return
    i = hits[0]
    print("\n".join(lines[max(0, i - before): i + 1]))
    k = i + 1
    while k < len(lines) and (lines[k].startswith((" ", "Traceback", "\t")) or lines[k].strip() == ""):
        k += 1
    block_end = min(len(lines), k + 12)  # the exception line(s) and any chained cause that follows
    print(f"... traceback is {k - i} lines; last 45 + exception:")
    print("\n".join(lines[max(i + 1, k - 45): block_end]))


def restart_drill(a) -> None:
    log = "/tmp/engine_restart.log"
    proc = start_engine(a.pg_port, log)
    up = wait_health(proc)
    check("engine boots on PostgreSQL", up >= 0, f"{up:.1f}s")
    if up < 0:
        tail(log)
        return
    api = plt.Api(f"http://127.0.0.1:{API_PORT}")
    api.login("admin", "admin123")
    st, shift = api.call("GET", "/api/shifts/current?branch_id=1")
    if st == 200 and shift.get("shift") is None:
        api.call("POST", "/api/shifts/open", {"branch_id": 1, "opening_cash": 0})
    run_id = uuid.uuid4().hex[:8]
    med_id, _ = plt.create_medicine(api, 1, run_id, "R", boxes=500000)
    stock0, _ = plt.get_stock(api, med_id, 1)

    deadline = time.time() + a.soak_seconds
    lock = threading.Lock()
    stats = {"ok": 0, "retries": 0, "refused_503": 0, "bad5xx": 0, "conn0": 0, "other4xx": 0, "gave_up": 0}
    samples: list[str] = []
    invoices: list[str] = []
    bad_rids: list[str] = []

    def terminal(i: int):
        t = plt.Api(f"http://127.0.0.1:{API_PORT}")
        t.token = api.token
        while time.time() < deadline:
            key = f"rd-{run_id}-{i}-{uuid.uuid4().hex[:10]}"
            give_up = time.time() + 180
            while True:
                t0 = time.time()
                status, body = t.call("POST", "/api/sales", plt.sale_body(1, med_id, 1, "box", key))
                with lock:
                    if status == 200:
                        lat.append(time.time() - t0)
                        stats["ok"] += 1
                        invoices.append(body.get("invoice_number", ""))
                        break
                    if status == 503:
                        stats["refused_503"] += 1
                    elif status == 0:
                        stats["conn0"] += 1
                    elif status >= 500:
                        stats["bad5xx"] += 1
                        if len(samples) < 5:
                            samples.append(f"{status} {str(body)[:160]}")
                        rid = body.get("request_id") if isinstance(body, dict) else None
                        if rid:
                            bad_rids.append(rid)
                    elif 400 <= status < 500:
                        stats["other4xx"] += 1
                        if len(samples) < 5:
                            samples.append(f"{status} {str(body)[:160]}")
                        break
                    stats["retries"] += 1
                if time.time() > give_up:
                    with lock:
                        stats["gave_up"] += 1
                    return
                time.sleep(1)

    READS = ["/api/dashboard/summary", "/api/kpi/owner", "/api/finance/summary", "/api/medicines?limit=50",
             "/api/sales?limit=20", "/api/customers?limit=20", "/api/inventory/overview?batch_limit=20"]
    reads = {"ok": 0, "refused_503": 0, "bad5xx": 0, "conn0": 0, "other": 0}

    def reader(i: int):
        t = plt.Api(f"http://127.0.0.1:{API_PORT}")
        t.token = api.token
        k = i
        while time.time() < deadline:
            status, body = t.call("GET", READS[k % len(READS)])
            k += 1
            with lock:
                if status == 200:
                    reads["ok"] += 1
                elif status == 503:
                    reads["refused_503"] += 1
                elif status == 0:
                    reads["conn0"] += 1
                elif status >= 500:
                    reads["bad5xx"] += 1
                    if len(samples) < 5:
                        samples.append(f"GET {READS[(k - 1) % len(READS)]} {status} {str(body)[:160]}")
                    rid = body.get("request_id") if isinstance(body, dict) else None
                    if rid:
                        bad_rids.append(rid)
                else:
                    reads["other"] += 1
                    if len(samples) < 5:
                        samples.append(f"GET {READS[(k - 1) % len(READS)]} {status} {str(body)[:160]}")
            time.sleep(0.05)

    lat: list[float] = []
    mix = {"sales": 0, "returns": 0, "customers": 0, "refused_503": 0, "bad": 0}

    def mixer(i: int):
        """A busy counter: sell, take one unit back, register a customer, repeat."""
        t = plt.Api(f"http://127.0.0.1:{API_PORT}")
        t.token = api.token
        n = 0
        while time.time() < deadline:
            n += 1
            key = f"mx-{run_id}-{i}-{uuid.uuid4().hex[:10]}"
            step = "sale"
            try:
                st, sale = t.call("POST", "/api/sales", plt.sale_body(1, med_id, 2, "box", key))
                if st == 200 and isinstance(sale, dict):
                    mix["sales"] += 1
                    step = "return"
                    item_id = (sale.get("items") or [{}])[0].get("id")
                    if item_id:
                        st, body = t.call("POST", f"/api/sales/{sale['id']}/returns",
                                          {"items": [{"sale_item_id": item_id, "quantity": 1}], "reason": "drill", "idempotency_key": key + "-r"})
                        if st == 200:
                            mix["returns"] += 1
                    step = "customer"
                    st2, body2 = t.call("POST", "/api/customers", {"name_en": f"Drill {run_id}-{i}-{n}", "phone": f"01{i:02d}{n % 10_000_000:07d}", "address": "drill street"})
                    if st2 in (200, 201):
                        mix["customers"] += 1
                    st = st2 if st2 >= 500 else st
                    body = body2
                if st == 503:
                    mix["refused_503"] += 1
                elif st >= 500 or st == 0:
                    mix["bad"] += 1
                    if len(samples) < 5:
                        samples.append(f"mix {step} {st} {str(sale)[:120] if step != 'customer' else str(body)[:120]}")
            except Exception as exc:  # noqa: BLE001
                mix["bad"] += 1
                if len(samples) < 5:
                    samples.append(f"mix {step} exception {exc}")
            time.sleep(0.05)

    logins = {"ok": 0, "refused_503": 0, "bad": 0}

    def login_loop(i: int):
        t = plt.Api(f"http://127.0.0.1:{API_PORT}")
        while time.time() < deadline:
            status, body = t.call("POST", "/api/auth/login", {"username": "admin", "password": "admin123"})
            with lock:
                if status == 200:
                    logins["ok"] += 1
                elif status == 503:
                    logins["refused_503"] += 1
                else:
                    logins["bad"] += 1
                    if len(samples) < 5:
                        samples.append(f"login {status} {str(body)[:160]}")
            time.sleep(0.2)

    outage: list[tuple[float, float]] = []

    def chaos():
        for n in range(a.restarts):
            when = time.time() + (deadline - time.time()) * 1.0 / (a.restarts + 1 - n)
            while time.time() < when:
                time.sleep(0.5)
            t0 = time.time()
            r = docker("restart", a.container)
            print(f"docker restart #{n + 1}: rc={r.returncode} {time.time() - t0:.1f}s")
            down_since = time.time()
            recovered = None
            while time.time() - down_since < 120:
                if health() == 200:
                    recovered = time.time() - t0
                    break
                time.sleep(0.25)
            outage.append((t0, recovered if recovered is not None else -1.0))

    ts = [threading.Thread(target=terminal, args=(i,)) for i in range(a.terminals)]
    ts += [threading.Thread(target=reader, args=(i,)) for i in range(a.readers)]
    ts += [threading.Thread(target=login_loop, args=(i,)) for i in range(a.readers and 2)]
    ts += [threading.Thread(target=mixer, args=(i,)) for i in range(a.mixers)]
    ch = threading.Thread(target=chaos)
    t_start = time.time()
    [t.start() for t in ts]
    ch.start()
    [t.join() for t in ts]
    ch.join()
    elapsed = time.time() - t_start

    print(f"soak: {elapsed:.0f}s, {a.terminals} terminals, {stats}, {stats['ok'] / elapsed:.1f} sales/s")
    for i, (t0, rec) in enumerate(outage, 1):
        print(f"restart #{i}: /api/health 200 again {rec:.1f}s after docker restart began")
    if a.readers:
        print(f"readers: {a.readers} threads over {len(READS)} read endpoints, {reads}")
        check("reads: only 200 or 503 while the database was away", reads["bad5xx"] == 0 and reads["conn0"] == 0 and reads["other"] == 0 and reads["ok"] > 0, f"{reads}; {samples}")
    if lat:
        lat.sort()
        q = lambda p: lat[min(len(lat) - 1, int(len(lat) * p))] * 1000  # noqa: E731
        print(f"sale latency ms: p50={q(.5):.0f} p95={q(.95):.0f} p99={q(.99):.0f} max={lat[-1] * 1000:.0f} over {len(lat)} sales")
    if a.mixers:
        print(f"mixers: {a.mixers} threads, {mix}")
        check("mixed counter work (sale+return+customer): no bare 5xx or dropped connection", mix["bad"] == 0 and mix["sales"] > 0, f"{mix}; {samples}")
    if a.readers:
        print(f"logins: {logins}")
        check("logins: only 200 or 503 while the database was away", logins["bad"] == 0 and logins["ok"] > 0, f"{logins}; {samples}")
    check("engine process survived every restart", proc.poll() is None)
    check("health returned 200 after every restart without restarting the engine", len(outage) == a.restarts and all(r >= 0 for _, r in outage))
    check("no bare 5xx or dropped connection while the database was away", stats["bad5xx"] == 0 and stats["conn0"] == 0, f"{stats['bad5xx']} x 5xx, {stats['conn0']} x conn; {samples}")
    check("no unexpected 4xx", stats["other4xx"] == 0, str(samples))
    check("every terminal finished (none gave up waiting)", stats["gave_up"] == 0)
    check("sales kept completing", stats["ok"] > 0, str(stats["ok"]))
    check("invoice numbers unique", len(set(invoices)) == len(invoices), f"{len(invoices) - len(set(invoices))} duplicates")
    stock1, _ = plt.get_stock(api, med_id, 1)
    # Terminals retry with the same idempotency key, so their count is exact. Mixer calls are not retried: a call that
    # got 503/5xx may or may not have committed before the connection died, so each one widens the allowed gap by its size.
    expected = stats["ok"] + 2 * mix["sales"] - mix["returns"]
    slack = 2 * (mix["refused_503"] + mix["bad"])
    fell = None if stock0 is None or stock1 is None else stock0 - stock1
    check("stock fell by the successful sales (mixer calls cut by an outage may add up to their size)",
          fell is not None and abs(fell - expected) <= slack,
          f"stock {stock0} -> {stock1} (fell {fell}), expected {expected} +/- {slack}: terminals {stats['ok']}, mixer sales {mix['sales']}, mixer returns {mix['returns']}")
    proc.terminate()
    try:
        proc.wait(30)
    except subprocess.TimeoutExpired:
        proc.kill()
    for rid in bad_rids[:5]:
        show_request(log, rid)
    if FAILS:
        tail(log)


def late_start_drill(a) -> None:
    log = "/tmp/engine_late.log"
    r = docker("stop", a.container)
    check("postgres stopped", r.returncode == 0, r.stderr.strip()[:120])
    proc = start_engine(a.pg_port, log)
    time.sleep(a.delay)
    check("engine is still alive while the database is down", proc.poll() is None, f"exit code {proc.poll()}")
    check("nothing is served yet (no half-started engine)", health() in (0, 503), str(health()))
    t0 = time.time()
    r = docker("start", a.container)
    check("postgres started", r.returncode == 0, r.stderr.strip()[:120])
    wait_pg_ready(a.container)
    up = wait_health(proc)
    check("engine comes up on its own once the database is up", up >= 0, f"{up:.1f}s after docker start" if up >= 0 else f"code {up}")
    if up >= 0:
        api = plt.Api(f"http://127.0.0.1:{API_PORT}")
        status, _ = api.call("POST", "/api/auth/login", {"username": "admin", "password": "admin123"})
        check("login works after the late start", status == 200, str(status))
        print(f"time from docker start to a serving engine: {time.time() - t0:.1f}s")
    proc.terminate()
    try:
        proc.wait(30)
    except subprocess.TimeoutExpired:
        proc.kill()
    if FAILS:
        tail(log)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["restart", "late-start"])
    ap.add_argument("--container", default="pgres")
    ap.add_argument("--pg-port", type=int, default=5433)
    ap.add_argument("--soak-seconds", type=int, default=120)
    ap.add_argument("--terminals", type=int, default=10)
    ap.add_argument("--restarts", type=int, default=1)
    ap.add_argument("--mixers", type=int, default=0, help="threads doing sale + return + new customer in a loop")
    ap.add_argument("--readers", type=int, default=0, help="extra threads reading dashboards, KPIs, finance, lists during the soak")
    ap.add_argument("--delay", type=float, default=12.0, help="late-start: seconds the engine runs before the database returns")
    a = ap.parse_args()
    (restart_drill if a.mode == "restart" else late_start_drill)(a)
    print("RESULT " + ("PASS" if not FAILS else "FAIL " + ", ".join(FAILS)))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())

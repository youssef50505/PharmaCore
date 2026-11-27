#!/usr/bin/env python3
"""End-to-end LAN server drill on a scratch PostgreSQL (standard library only).

Starts a throw-away PostgreSQL 16 cluster and the API with several uvicorn workers, then runs:

  1. boot       fresh database + N workers: every worker must come up (boot lock)
  2. load       pos_load_test.py: oversell, idempotency, loose tablets, unique invoices
  3. failover   terminals sell with idempotency keys while PostgreSQL is stopped and started again:
                during the outage answers are 503/connection errors (never a wrong 200), after it every terminal
                finishes, and the stock fell by exactly the number of distinct sales (no lost, no double sale)

  python deploy/loadtest/lan_drill.py --pg-bin /usr/lib/postgresql/16/bin --workers 4 --terminals 12

Needs the backend dependencies in the Python that runs it (`pip install -r backend/requirements.txt`). Uses
PHARMACORE_DEMO_DATA=1 on a scratch database; never point it at real data. Exit 0 = all green.
"""
import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from pos_load_test import Api, create_medicine, get_stock, sale_body  # noqa: E402

REPO = HERE.parent.parent


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_health(url_host: str, port: int, timeout: float = 90.0) -> bool:
    api = Api(f"http://{url_host}:{port}", timeout=3)
    end = time.time() + timeout
    while time.time() < end:
        status, _ = api.call("GET", "/api/health")
        if status == 200:
            return True
        time.sleep(0.5)
    return False


class Cluster:
    def __init__(self, pg_bin: Path, port: int, workdir: Path):
        self.bin, self.port, self.dir = pg_bin, port, workdir / "pgdata"
        self.sock = workdir

    def run(self, exe: str, *args, check=True):
        return subprocess.run([str(self.bin / exe), *args], check=check, capture_output=True, text=True)

    def init(self):
        pw = self.dir.parent / "pw.txt"
        pw.write_text("drill-superuser-pw")
        self.run("initdb", "-D", str(self.dir), "-U", "postgres", "--auth-host=scram-sha-256", "--auth-local=scram-sha-256",
                 "-E", "UTF8", "--locale=C.UTF-8", f"--pwfile={pw}")
        self.start()
        env = {**os.environ, "PGPASSWORD": "drill-superuser-pw"}
        psql = [str(self.bin / "psql"), "-h", "127.0.0.1", "-p", str(self.port), "-U", "postgres", "-qAt"]
        subprocess.run([*psql, "-c", "CREATE ROLE pharmacore LOGIN PASSWORD 'drill-app-pw'"], check=True, env=env)
        subprocess.run([*psql, "-c", "CREATE DATABASE pharmacore OWNER pharmacore"], check=True, env=env)

    def start(self):
        self.run("pg_ctl", "-D", str(self.dir), "-o", f"-p {self.port} -k {self.sock} -c listen_addresses=127.0.0.1",
                 "-l", str(self.sock / "pg.log"), "-w", "start")

    def stop(self, mode="immediate"):
        self.run("pg_ctl", "-D", str(self.dir), "-m", mode, "-w", "stop", check=False)

    @property
    def url(self) -> str:
        return f"postgresql://pharmacore:drill-app-pw@127.0.0.1:{self.port}/pharmacore"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pg-bin", required=True, help="folder with initdb, pg_ctl, psql, postgres (PostgreSQL 16, with contrib)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--terminals", type=int, default=12)
    ap.add_argument("--outage-seconds", type=float, default=4.0)
    ap.add_argument("--keep", action="store_true", help="keep the temp folder and logs")
    args = ap.parse_args()

    work = Path(tempfile.mkdtemp(prefix="pharmacore_drill_"))
    pg = Cluster(Path(args.pg_bin), free_port(), work)
    api_port = free_port()
    api_proc = None
    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str):
        results.append((name, ok, detail))
        print(("PASS " if ok else "FAIL ") + f"{name}: {detail}", flush=True)

    try:
        pg.init()
        env = {
            **os.environ,
            "DATABASE_URL": pg.url,
            "PHARMACORE_DEMO_DATA": "1",
            "PHARMACORE_SECRET_KEY": uuid.uuid4().hex + uuid.uuid4().hex,
            "PHARMACORE_DATA_DIR": str(work / "data"),
            "PHARMACORE_BACKUP_DIR": str(work / "backups"),
            "PHARMACORE_DB_CONNECT_TIMEOUT": "3",
        }
        log = open(work / "api.log", "w")
        api_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(api_port), "--workers", str(args.workers)],
            cwd=REPO / "backend", env=env, stdout=log, stderr=subprocess.STDOUT)

        # 1. boot
        up = wait_health("127.0.0.1", api_port)
        time.sleep(2)  # let slower workers finish their lifespan
        text = (work / "api.log").read_text(errors="replace")
        started = text.count("Application startup complete")
        failed = text.count("Application startup failed")
        check("boot: every worker started", up and started == args.workers and failed == 0, f"{started}/{args.workers} started, {failed} failed")
        if not up:
            return 1
        base = f"http://127.0.0.1:{api_port}"

        # 2. load
        load = subprocess.run([sys.executable, str(HERE / "pos_load_test.py"), "--base-url", base, "--terminals", str(args.terminals)],
                              capture_output=True, text=True)
        print(load.stdout, end="")
        check("load: pos_load_test", load.returncode == 0, f"exit {load.returncode}")

        # 3. failover
        admin = Api(base)
        admin.login("admin", "admin123")
        med_id, _ = create_medicine(admin, 1, uuid.uuid4().hex[:8], "F", boxes=400)
        stock0, _ = get_stock(admin, med_id, 1)
        per_terminal = 12
        outcome = {"ok": {}, "wrong": [], "outage_answers": [], "attempts": 0}
        lock = threading.Lock()
        stop_at = {"t": None}

        def terminal(n: int):
            api = Api(base, timeout=15)
            api.login("admin", "admin123")
            for k in range(per_terminal):
                key = f"drill-{n}-{k}-{uuid.uuid4().hex[:6]}"
                deadline = time.time() + 60
                while time.time() < deadline:
                    with lock:
                        outcome["attempts"] += 1
                    status, body = api.call("POST", "/api/sales", sale_body(1, med_id, 1, "box", key=key))
                    if status == 200:
                        with lock:
                            outcome["ok"][key] = body.get("invoice_number")
                        break
                    if status in (0, 503, 502, 504, 409):
                        with lock:
                            outcome["outage_answers"].append(status)
                        time.sleep(0.4)  # what a POS does: wait and retry with the SAME key
                        continue
                    with lock:
                        outcome["wrong"].append((status, str(body)[:120]))
                    break
                time.sleep(0.05)

        threads = [threading.Thread(target=terminal, args=(n,)) for n in range(args.terminals)]
        for t in threads:
            t.start()
        time.sleep(1.5)
        pg.stop("immediate")
        time.sleep(args.outage_seconds)
        pg.start()
        for t in threads:
            t.join(180)
        total = args.terminals * per_terminal
        invoices = list(outcome["ok"].values())
        stock1, _ = get_stock(admin, med_id, 1)
        codes = sorted(set(outcome["outage_answers"]))
        check("failover: outage answered 503/connection errors only", not outcome["wrong"] and bool(outcome["outage_answers"]),
              f"outage answers {codes}, unexpected {outcome['wrong'][:2]}")
        check("failover: every terminal finished its sales after PostgreSQL came back", len(outcome["ok"]) == total, f"{len(outcome['ok'])}/{total} sales")
        check("failover: no invoice number twice", len(invoices) == len(set(invoices)), f"{len(invoices)} invoices, {len(set(invoices))} unique")
        check("failover: stock fell by exactly the number of sales", stock0 - stock1 == len(outcome["ok"]), f"stock {stock0} -> {stock1}, sales {len(outcome['ok'])}")
        return 0 if all(ok for _, ok, _ in results) else 1
    finally:
        if api_proc:
            api_proc.send_signal(signal.SIGTERM)
            try:
                api_proc.wait(20)
            except subprocess.TimeoutExpired:
                api_proc.kill()
        pg.stop("fast")
        if args.keep:
            print("kept", work)
        else:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())

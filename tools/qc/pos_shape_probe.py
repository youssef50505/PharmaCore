"""Ask a real seeded server for the shape of each endpoint, so a fixture can be compared against it.

The shape is every first-level key plus the keys of any dict inside a dict or a list, two levels down
(the same depth `fixture-audit-pos.py` compares at). Run it from the repository root:

    python tools/qc/pos_shape_probe.py --requests tools/qc/pos-shape-requests.json --out /tmp/shapes.json

Each request is {"method": "GET", "path": "/api/sales?branch_id=1", "body": {...}, "token": "admin"}.
A request that answers anything but 200 is written to "unmeasured": an empty list or a refusal is not a
clean shape, and the audit must not read it as one.
"""
import argparse, datetime, json, os, subprocess, sys, time, urllib.error, urllib.request
from pathlib import Path


def keys_of(obj, prefix="", depth=0, out=None):
    if out is None:
        out = set()
    if depth > 2:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.add(prefix + k)
            keys_of(v, prefix + k + ".", depth + 1, out)
    elif isinstance(obj, list):
        for el in obj[:5]:
            keys_of(el, prefix + "[].", depth + 1, out)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--requests", required=True, help="JSON list of {method, path, body?, token?}")
    ap.add_argument("--out", required=True)
    ap.add_argument("--backend", default="backend", help="the backend package root")
    ap.add_argument("--db", default="/tmp/qc_shape_probe.db")
    ap.add_argument("--port", type=int, default=8094)
    args = ap.parse_args()

    db = Path(args.db)
    db.parent.mkdir(parents=True, exist_ok=True)
    if db.exists():
        db.unlink()
    os.environ["DATABASE_URL"] = f"sqlite:///{db.as_posix()}"
    os.environ.setdefault("PHARMACORE_DEMO_DATA", "1")
    sys.path.insert(0, os.path.abspath(args.backend))
    from app.core.database import Base, SessionLocal, engine  # noqa: E402
    from app.modules.platform.seed import seed_database  # noqa: E402

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    seed_database(session)
    session.close()

    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                             "--port", str(args.port), "--log-level", "warning"], cwd=os.path.abspath(args.backend),
                            env=dict(os.environ), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    base = f"http://127.0.0.1:{args.port}"

    def call(method, path, body=None, token=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(base + path, data=data, method=method)
        req.add_header("content-type", "application/json")
        if token:
            req.add_header("authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:
            return e.code, e.read()[:200].decode(errors="replace")

    try:
        for _ in range(120):
            try:
                urllib.request.urlopen(f"{base}/openapi.json", timeout=2).read()
                break
            except Exception:
                time.sleep(0.5)
        else:
            raise SystemExit("the server did not start: " + proc.stderr.read().decode()[:400])

        tokens = {}
        for name, creds in (("admin", ("admin", "admin123")), ("pharmacist", ("pharmacist", "pharma123")),
                            ("cashier", ("cashier", "cash123"))):
            st, tok = call("POST", "/api/auth/login", {"username": creds[0], "password": creds[1]})
            if st == 200:
                tokens[name] = tok["access_token"]

        shapes, unmeasured = {}, []
        for item in json.load(open(args.requests)):
            st, payload = call(item["method"], item["path"], item.get("body"), tokens.get(item.get("token", "admin")))
            key = f"{item['method']} {item['path'].split('?')[0]}"
            if st == 200 and isinstance(payload, (list, dict)):
                shapes[key] = sorted(keys_of(payload))
                print(f"{st}  {key:58s} {len(shapes[key]):3d} keys")
            else:
                unmeasured.append({"endpoint": key, "status": st, "answer": str(payload)[:200]})
                print(f"{st}  {key:58s} NOT MEASURED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()

    json.dump({"shapes": shapes, "unmeasured": unmeasured}, open(args.out, "w"), indent=1)
    print(f"wrote {args.out}: {len(shapes)} endpoints, {len(unmeasured)} not measured")


if __name__ == "__main__":
    main()

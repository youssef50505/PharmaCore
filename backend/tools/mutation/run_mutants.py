"""Run the money-path mutations and report what the tests catch.

    cd backend && python tools/mutation/run_mutants.py                # every mutation not in suppressed.json
    cd backend && python tools/mutation/run_mutants.py M17 M25        # a few by id
    cd backend && python tools/mutation/run_mutants.py --all          # including the suppressed ones

For each mutation: the source file is patched, the tests listed on the entry run, the file is put back, and the
result is one of

    killed       a test failed with the mutation in place - the rule is protected
    SURVIVED     every test passed with the mutation in place - a test that says "fine" about wrong money
    suppressed   listed in suppressed.json as equivalent, with the reason

`--verify PATH::test_name` runs one test twice, clean and against a named mutation, and prints both exit codes; that
is the check a new test has to pass before it is submitted: green on the clean code, red on the mutation.
"""
import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)

from money_mutants import M  # noqa: E402

SUPPRESSED = {row["id"]: row["reason"] for row in json.load(open(os.path.join(HERE, "suppressed.json"), encoding="utf-8"))}


def pytest(tests, timeout):
    p = subprocess.run([sys.executable, "-m", "pytest", *tests, "-q", "--tb=line", "-p", "no:cacheprovider",
                        "--no-header", "-x", f"--timeout={timeout}"],
                       cwd=BACKEND, capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def apply(mu):
    path = os.path.join(BACKEND, mu["path"])
    src = open(path, encoding="utf-8").read()
    if src.count(mu["old"]) != 1:
        raise SystemExit(f"{mu['id']}: the source text appears {src.count(mu['old'])} times in {mu['path']}, "
                         f"the table is stale")
    open(path, "w", encoding="utf-8").write(src.replace(mu["old"], mu["new"]))
    return path, src


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*", help="mutation ids; empty means every one that is not suppressed")
    ap.add_argument("--all", action="store_true", help="include the suppressed mutations")
    ap.add_argument("--timeout", type=int, default=120, help="per-test timeout, seconds")
    ap.add_argument("--verify", nargs=2, metavar=("MUTATION_ID", "TEST_NODE"), help="run one test clean and mutated")
    ap.add_argument("--out", default=os.path.join(HERE, "last-run.jsonl"))
    args = ap.parse_args()
    by_id = {m["id"]: m for m in M}

    if args.verify:
        mid, node = args.verify
        mu = by_id[mid]
        clean, _ = pytest([node], args.timeout)
        path, src = apply(mu)
        try:
            mutated, out = pytest([node], args.timeout)
        finally:
            open(path, "w", encoding="utf-8").write(src)
        print(f"clean={clean} mutated={mutated}  (want 0 then non-zero)  {node}")
        return 0 if clean == 0 and mutated != 0 else 1

    ids = args.ids or [m["id"] for m in M if args.all or m["id"] not in SUPPRESSED]
    results = []
    for mid in ids:
        mu = by_id[mid]
        path, src = apply(mu)
        t0 = time.time()
        try:
            rc, out = pytest(["tests/" + t for t in mu["tests"]], args.timeout)
        finally:
            open(path, "w", encoding="utf-8").write(src)
        status = "killed" if rc else ("suppressed" if mid in SUPPRESSED else "SURVIVED")
        failed = [line.split("::")[-1].split(" ")[0] for line in out.splitlines() if line.startswith("FAILED")]
        row = {"id": mid, "func": mu["func"], "status": status, "failed": failed[:4], "seconds": round(time.time() - t0, 1)}
        results.append(row)
        print(f"{mid} {status:10s} {row['seconds']:5.1f}s  {mu['func']}  {failed[:2]}")
        with open(args.out, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    survived = [r["id"] for r in results if r["status"] == "SURVIVED"]
    print(f"\n{len(results)} mutations: {len(results) - len(survived)} killed, {len(survived)} survived")
    if survived:
        print("survived:", " ".join(survived))
    return 0


if __name__ == "__main__":
    sys.exit(main())

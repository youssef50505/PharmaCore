#!/usr/bin/env python3
"""Function-level coverage map for the backend.

Line coverage hides the answer to "does every function have a test": a module can
sit at 95% lines while whole functions are never called. This walks the AST, takes
every function and method, and decides per function whether the suite executed any
statement in its body, using the JSON report pytest-cov writes.

    python -m pytest tests --cov=app --cov-report=json:cov.json
    python backend/scripts/function_coverage.py backend/app backend/cov.json

Exit code is always 0: this reports, it does not enforce.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import sys
from collections import Counter, defaultdict

SKIP_DIRS = {"__pycache__", "migrations", "tests", "node_modules", ".git"}


def functions_in(path: str, rel: str):
    try:
        tree = ast.parse(open(path, encoding="utf-8").read())
    except (SyntaxError, UnicodeDecodeError):
        return
    yield from _walk(tree, None, rel)


def _walk(node, cls, rel):
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.ClassDef):
            yield from _walk(child, child.name, rel)
        elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            body_lines = set()
            for stmt in child.body:
                for sub in ast.walk(stmt):
                    line = getattr(sub, "lineno", None)
                    if line is not None:
                        body_lines.add(line)
            yield {
                "file": rel,
                "name": (cls + "." if cls else "") + child.name,
                "line": child.lineno,
                "end": getattr(child, "end_lineno", child.lineno),
                "body_lines": sorted(body_lines),
                "decorators": [ast.unparse(d) for d in child.decorator_list],
            }
            yield from _walk(child, None, rel)
        else:
            yield from _walk(child, cls, rel)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("app_root")
    ap.add_argument("coverage_json", nargs="+")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--list", action="store_true", help="print every uncovered function")
    args = ap.parse_args()

    executed = {}
    for cov_path in args.coverage_json:
        cov = json.load(open(cov_path, encoding="utf-8"))
        for path, data in cov.get("files", {}).items():
            key = os.path.normpath(path)
            executed.setdefault(key, set()).update(data.get("executed_lines", []))

    # Coverage records paths relative to the directory pytest ran in; match on suffix.
    def executed_for(rel_under_app: str):
        norm = os.path.normpath(rel_under_app)
        if norm in executed:
            return executed[norm]
        for key, lines in executed.items():
            if key.endswith(os.sep + norm) or key == norm:
                return lines
        return set()

    funcs = []
    for dirpath, dirnames, filenames in os.walk(args.app_root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in sorted(filenames):
            if not name.endswith(".py"):
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, os.path.dirname(os.path.normpath(args.app_root)))
            rel = os.path.normpath(rel)
            lines = executed_for(rel)
            for fn in functions_in(full, rel):
                body = set(fn.pop("body_lines"))
                trivial = not body
                covered = bool(body & lines) if body else True
                fn["covered"] = covered
                fn["trivial"] = trivial
                funcs.append(fn)

    total = len(funcs)
    trivial = sum(1 for f in funcs if f["trivial"])
    covered = sum(1 for f in funcs if f["covered"] and not f["trivial"])
    uncovered = [f for f in funcs if not f["covered"]]

    by_area = defaultdict(lambda: [0, 0])
    for f in funcs:
        if f["trivial"]:
            continue
        parts = f["file"].split(os.sep)
        area = parts[1] if len(parts) > 2 and parts[0] == "app" else "app"
        if len(parts) > 2 and parts[1] == "modules" and len(parts) > 3:
            area = "modules/" + parts[2]
        by_area[area][0] += 1
        if f["covered"]:
            by_area[area][1] += 1

    if args.json:
        json.dump(
            {
                "total_functions": total,
                "trivial": trivial,
                "covered": covered,
                "uncovered": len(uncovered),
                "uncovered_functions": [
                    {"file": f["file"], "line": f["line"], "name": f["name"]} for f in uncovered
                ],
                "by_area": {k: {"total": v[0], "covered": v[1]} for k, v in sorted(by_area.items())},
            },
            sys.stdout,
            indent=2,
        )
        return 0

    print(f"functions (excluding trivial one-liners): {total - trivial}")
    print(f"  covered by the suite: {covered}")
    print(f"  no test exercises them: {len(uncovered)}")
    if trivial:
        print(f"  trivial (empty body): {trivial}")
    print()
    print(f"{'area':40s} {'functions':>10s} {'covered':>8s} {'gap':>6s}")
    for area, (t, c) in sorted(by_area.items(), key=lambda kv: -(kv[1][0] - kv[1][1])):
        print(f"{area:40s} {t:10d} {c:8d} {t - c:6d}")
    if args.list:
        print()
        for f in uncovered:
            print(f"  {f['file']}:{f['line']}  {f['name']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

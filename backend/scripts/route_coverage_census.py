"""Which write routes no test ever builds a URL for.

A route with no test is a route whose guard, its money and its refusals have never been run. Counting them by
searching the test files for the route's literal template does not work: a test writes
``f"/api/advances/{advance['id']}/skip"``, never ``/api/advances/{advance_id}/skip``, so a literal search calls a
tested route untested and the number it prints is a guess wearing a number's clothes. This reads every string literal
in the tests with ``tokenize`` (so f-strings and quotes inside braces are read whole), collapses placeholders to ``{}``
on both sides, and reports what it matched as well as what it did not - the match list is the evidence, the total is
only the summary.

Three buckets, because the app mounts routers under prefixes the decorator does not show (``/import/runs`` is served
at ``/api/catalog/import/runs``):
  exact   the test builds the route's own path
  prefix  the test's path is the route's path with a mount prefix in front - shown, so a reader can check it
  unnamed no test builds a path that ends with this route

Path-level, not method-level: a route counts as named when a test builds its URL, whatever verb the test uses. A name
is not a proof either - the proof is deleting the behaviour and watching the test fail.

Usage: python backend/scripts/route_coverage_census.py [--strict]
"""
from __future__ import annotations

import io
import re
import sys
import tokenize
from pathlib import Path

DECORATOR = re.compile(r'@(?:router|app)\.(get|post|put|patch|delete)\(\s*"([^"]+)"')
STRING = re.compile(r'^([A-Za-z]*)("""|\'\'\'|"|\')(.*)\2$', re.S)
API_LITERAL = re.compile(r'/[A-Za-z0-9_\-/{}()\[\]\'"., =*:+]*')


def normalise(path: str) -> str:
    """The path with the query gone and every placeholder, f-string expression included, collapsed to ``{}``."""
    path = path.split("?")[0].split("#")[0]
    out: list[str] = []
    depth = 0
    for char in path:
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        elif depth == 0:
            out.append(char)
    return "".join(out).rstrip("/") or "/"


def routes(root: Path) -> list[tuple[str, str]]:
    """Every (method, path) a decorator declares, once. Two import routers declare the same paths under different
    mount prefixes; they are one pair here, and the printed total says so."""
    found: set[tuple[str, str]] = set()
    for path in sorted((root / "app").rglob("*.py")):
        for match in DECORATOR.finditer(path.read_text(encoding="utf-8", errors="ignore")):
            found.add((match.group(1).upper(), match.group(2)))
    return sorted(found)


def built_paths(root: Path) -> dict[str, set[str]]:
    """Every URL a test builds, normalised, mapped to the test files that build it."""
    built: dict[str, set[str]] = {}
    for path in sorted((root / "tests").rglob("*.py")):
        source = path.read_text(encoding="utf-8", errors="ignore")
        try:
            tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
        except (tokenize.TokenError, IndentationError):
            continue
        for token in tokens:
            if token.type != tokenize.STRING:
                continue
            match = STRING.match(token.string)
            if not match:
                continue
            for literal in API_LITERAL.findall(match.group(3)):
                built.setdefault(literal, set()).add(path.name)
    return built


def segments(path: str) -> list[str]:
    """The path's segments with every placeholder, f-string expression included, kept as one ``{}`` segment."""
    path = path.split("?")[0].split("#")[0]
    out: list[str] = []
    current = ""
    depth = 0
    for char in path:
        if char == "{":
            depth += 1
            if depth == 1:
                current += "{}"
        elif char == "}":
            depth -= 1
        elif depth == 0:
            current += char
    out = current.split("/")
    return [part for part in out if part]


def matches(route: list[str], built: list[str]) -> bool:
    """The route's segments against a built path's, ``{}`` taking any one segment, the built path allowed a mount
    prefix in front (the prefix the decorator does not show). A literal id in a test matches a placeholder here."""
    if len(built) < len(route):
        return False
    tail = built[len(built) - len(route):]
    return all(want == have or want == "{}" for want, have in zip(route, tail))


def main(argv: list[str]) -> int:
    here = Path(__file__).resolve().parent.parent
    app = Path(argv[argv.index("--root") + 1]) if "--root" in argv else here
    strict = "--strict" in argv
    built = built_paths(app)
    built_segments = {literal: segments(literal) for literal in built}
    exact, prefix, unnamed = [], [], []
    for method, path in routes(app):
        route = segments(path)
        whole = sorted({f for literal, files in built_segments.items()
                        if len(files) and matches(route, built_segments[literal]) and len(built_segments[literal]) == len(route)
                        for f in built[literal]})
        if whole:
            exact.append((method, path, whole[:2]))
            continue
        holders = sorted({f for literal in built_segments
                          if matches(route, built_segments[literal]) for f in built[literal]})
        (prefix if holders else unnamed).append((method, path, holders[:2]))

    print(f"routes {len(exact) + len(prefix) + len(unnamed)} | exact {len(exact)} | behind a prefix {len(prefix)} | unnamed {len(unnamed)}")
    for title, rows in (("unnamed - no test builds this path", unnamed), ("behind a prefix - the test builds it with the mount prefix in front", prefix)):
        if rows:
            print(f"\n{title}:")
            for method, path, files in rows:
                print(f"  {method:6} {path}" + (f"  ({', '.join(files)})" if files else ""))
    if strict and unnamed:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

"""Fail when the migration history has more than one head, or a revision id that cannot be stored.

Two heads mean ``alembic upgrade head`` refuses to run, so a deploy stops at the migration step even
though every test on the branch passed.

The second rule is the one that cost a CI cycle (#2347). ``alembic_version.version_num`` is
VARCHAR(32), and a revision id one character longer than that is accepted by SQLite - which does not
enforce the length - and rejected by PostgreSQL with "value too long for type character varying(32)".
A migration named 33 characters passed every local test, then took all four PostgreSQL shards, the
compose smoke and the migration drill down at once. The lesson is worth more than the guard: a green
local run proves nothing about a constraint that only PostgreSQL enforces, and this is the first place
such a name can be seen.

The check reads the revision metadata out of the migration files with the standard library alone: no
database, no application import, no packages to install, so it costs a second and can run on every
merge.

Usage: python backend/scripts/check_single_alembic_head.py [versions directory]
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

FIELDS = ("revision", "down_revision")
# alembic_version.version_num is VARCHAR(32) on PostgreSQL; SQLite stores any length, so only this check and CI
# will ever see a longer id before it fails a deploy.
MAX_REVISION_ID = 32


def read_revision(path: Path) -> dict[str, object]:
    """The literal ``revision`` and ``down_revision`` values a migration file declares."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: dict[str, object] = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id in FIELDS:
                try:
                    found[target.id] = ast.literal_eval(node.value)
                except ValueError:
                    pass
    return found


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    versions = Path(args[0]) if args else Path(__file__).resolve().parents[1] / "migrations" / "versions"
    files = sorted(versions.glob("*.py"))
    if not files:
        print(f"::error::no migration files under {versions}", file=sys.stderr)
        return 1

    revisions: dict[str, object] = {}
    parents: set[str] = set()
    for path in files:
        values = read_revision(path)
        revision = values.get("revision")
        if not isinstance(revision, str):
            print(f"::error::{path.name} has no literal revision id, so the history cannot be checked",
                  file=sys.stderr)
            return 1
        revisions[revision] = values.get("down_revision")
        down = values.get("down_revision")
        if isinstance(down, str):
            parents.add(down)
        elif isinstance(down, (tuple, list)):
            parents.update(str(item) for item in down if item)

    too_long = sorted(r for r in revisions if len(r) > MAX_REVISION_ID)
    if too_long:
        for revision in too_long:
            print(
                f"::error::revision id {revision!r} is {len(revision)} characters; alembic_version.version_num "
                f"is VARCHAR({MAX_REVISION_ID}). SQLite accepts it and PostgreSQL refuses it, so this passes "
                "locally and fails every PostgreSQL job.",
                file=sys.stderr,
            )
        return 1

    heads = sorted(set(revisions) - parents)
    print(f"{len(revisions)} revisions, {len(heads)} head(s): {', '.join(heads) if heads else '(none)'}")

    unknown = sorted(parents - set(revisions))
    if unknown:
        print(f"::error::down_revision points at unknown revision(s): {', '.join(unknown)}", file=sys.stderr)
        return 1
    if len(heads) > 1:
        print(
            f"::error::{len(heads)} alembic heads ({', '.join(heads)}); 'alembic upgrade head' refuses and "
            "a deploy stops at the migration step. Merge the histories into one revision.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

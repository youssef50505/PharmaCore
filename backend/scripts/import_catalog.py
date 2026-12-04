"""Load a catalog or an official price list from the command line (first install, big files, no browser).

    python scripts/import_catalog.py catalog file.csv --dry-run          # same as no flag: report what WOULD change, write nothing
    python scripts/import_catalog.py catalog scripts/sample_data/egypt_catalog_sample.csv            # preview only
    python scripts/import_catalog.py catalog file.xlsx --apply --user admin
    python scripts/import_catalog.py price-list prices.csv --apply --label "EDA price list 2026-11"

Same rules as the API: validation, duplicate merge, matching, price rules. Without --apply nothing is written.
Uses DATABASE_URL like the app. Take a backup first (Settings > Backups) before --apply on real data.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import SessionLocal  # noqa: E402
from app.models import User  # noqa: E402
from app.modules.catalog.importing import service  # noqa: E402
from app.modules.catalog.importing.readers import FileProblem  # noqa: E402
from app.modules.catalog.importing.schema import ImportOptions  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("kind", choices=["catalog", "price-list"])
    ap.add_argument("file")
    ap.add_argument("--apply", action="store_true", help="write the changes (default: preview only)")
    ap.add_argument("--dry-run", action="store_true", help="say so explicitly: report what would change and write nothing (the default)")
    ap.add_argument("--user", default="admin", help="username recorded in the audit trail (must exist)")
    ap.add_argument("--label", default="", help="source label stored with the run, e.g. 'EDA price list 2026-11'")
    ap.add_argument("--overwrite", action="store_true", help="replace values that already exist")
    ap.add_argument("--generate-barcodes", action="store_true", help="give rows without any code an in-store EAN-13")
    ap.add_argument("--allow-large-changes", action="store_true", help="apply price moves above the safety limit")
    ap.add_argument("--max-change-pct", type=int, default=50)
    ap.add_argument("--show", type=int, default=25, help="how many problem rows to print")
    args = ap.parse_args(argv)
    if args.apply and args.dry_run:
        print("Choose one: --dry-run (write nothing) or --apply.", file=sys.stderr)
        return 2

    kind = args.kind.replace("-", "_")
    path = Path(args.file)
    data = path.read_bytes()
    options = ImportOptions(overwrite=args.overwrite, generate_missing_barcodes=args.generate_barcodes,
                            allow_large_price_changes=args.allow_large_changes, max_price_change_pct=args.max_change_pct)
    db = SessionLocal()
    try:
        try:
            report = service.analyze(db, data, path.name, kind, options)
            if args.apply:
                user = db.query(User).filter(User.username == args.user).first()
                if not user:
                    print(f"No user '{args.user}'.", file=sys.stderr)
                    return 2
                report = service.apply(db, data, path.name, kind, options, user, report["file_sha256"], args.label)
        except FileProblem as e:
            print(f"Cannot read the file: {e.message}", file=sys.stderr)
            return 2
        except service.ApplyRefused as e:
            print(e.message, file=sys.stderr)
            return 3
    finally:
        db.close()

    print(f"{'APPLIED' if args.apply else 'PREVIEW (nothing written)'}: {path.name}  sha256 {report['file_sha256'][:16]}")
    print(f"rows {report['rows_in_file']}, columns used: {', '.join(report['columns_used'])}")
    if report["columns_ignored"]:
        print(f"columns ignored: {', '.join(report['columns_ignored'])}")
    print("counts:", ", ".join(f"{k} {v}" for k, v in sorted(report["counts"].items())), f"| warnings {report['warnings']}")
    if report["stats"]:
        print("written:", ", ".join(f"{k} {v}" for k, v in report["stats"].items()))
    c = report["counts"]
    verb = "Created" if args.apply else "Would create"
    print(f"{verb} {c.get('create', 0)}, {'updated' if args.apply else 'would update'} {c.get('update', 0)}, unchanged {c.get('unchanged', 0)}, "
          f"price held for a check {c.get('held', 0)}, need a person {c.get('conflict', 0) + c.get('unmatched', 0)}, "
          f"rejected {c.get('error', 0)}." + ("" if args.apply else " Nothing was written."))
    shown = 0
    for it in report["items"]:
        if it["action"] == "update" and it.get("changes") and shown < args.show:
            print(f"  row {','.join(map(str, it['lines']))}  update    {it['label']}: " + "; ".join(f"{k} {a} -> {b}" for k, (a, b) in it["changes"].items()))
            shown += 1
    shown = 0
    for it in report["items"]:
        if it["action"] in ("error", "conflict", "unmatched", "held") and shown < args.show:
            print(f"  row {','.join(map(str, it['lines']))}  {it['action']:9} {it['label']}: {it.get('reason', '')}")
            shown += 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

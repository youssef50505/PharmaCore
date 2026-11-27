"""Read-only data-integrity scan of the database in DATABASE_URL. Prints one line per finding, changes nothing.

Usage (from backend/):  python scripts/check_integrity.py [--json]
Exit code 1 when any "error" finding exists, so it can run from cron or CI.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import SessionLocal  # noqa: E402
from app.modules.platform.integrity import build_report  # noqa: E402


def main() -> int:
    db = SessionLocal()
    try:
        report = build_report(db)
    finally:
        db.close()
    if "--json" in sys.argv:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for r in report["results"]:
            if r["count"]:
                print(f"{r['severity'].upper():7} {r['count']:5}  {r['label_en']}  (ids: {r['sample_ids']})")
        print(f"{report['checks_run']} checks, {report['checks_with_findings']} with findings: {report['errors']} errors, {report['warnings']} warnings")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

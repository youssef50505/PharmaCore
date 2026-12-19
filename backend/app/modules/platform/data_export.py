"""Full-data export for the owner: one zip with a CSV per table, a manifest and a short README.

Every table is exported as raw rows (the medicines, stock, sales and customers tables too), read in one
consistent snapshot. Secrets never leave: password and PIN hashes are blanked. The CSVs are UTF-8 with a BOM so
Excel shows Arabic correctly. The matching loader is scripts/import_export_zip.py (see docs/data-export.md).
"""
import csv
import io
import json
import tempfile
import zipfile
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import select

from decimal import Decimal
from app.core import database as _dbm
from app.core.database import Base
from app import models  # noqa: F401  (registers every table)
from app.core import clock

FORMAT_VERSION = 1
# Columns that are blanked in the export. The loader puts an unusable value back, so people sign in via reset.
REDACTED = {"users": ["password_hash", "pin_hash"]}
# Transient state that is useless outside the running server.
SKIPPED_TABLES = {"login_throttle", "revoked_tokens"}

README = """PharmaCore data export / تصدير بيانات فارما كور

EN: One CSV per table (UTF-8 with BOM, one header row, empty cell = NULL, dates as ISO text, booleans as 1/0).
manifest.json lists every table with its row count and column types. Password and PIN hashes are blanked.
To load this export into an empty PharmaCore database: python scripts/import_export_zip.py <this zip>
(docs/data-export.md). For a full-fidelity copy of a running system use a database backup instead.

AR: ملف CSV لكل جدول (UTF-8 مع BOM، صف عناوين واحد، الخانة الفاضية = NULL، التواريخ نص ISO، القيم المنطقية 1/0).
الملف manifest.json فيه كل جدول وعدد صفوفه وأنواع أعمدته. كلمات السر والـ PIN مش موجودة في الملف.
لتحميل الملف في قاعدة بيانات فاضية: python scripts/import_export_zip.py <الملف>
(شوف docs/data-export.md). للنسخة الكاملة من نظام شغّال استخدم النسخ الاحتياطي.
"""


def export_tables():
    return [t for t in Base.metadata.sorted_tables if t.name not in SKIPPED_TABLES]


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, bytes):
        return value.hex()
    return value


def build_export_zip() -> tuple[Path, dict]:
    """Write the export to a temp file and return (path, manifest). The caller deletes the file."""
    from app.modules.platform.system_status import migration_state

    tmp = tempfile.NamedTemporaryFile(prefix="pharmacore_export_", suffix=".zip", delete=False)
    tmp.close()
    path = Path(tmp.name)
    tables_info = {}
    conn = _dbm.engine.connect()
    try:
        if not _dbm.IS_SQLITE:
            conn = conn.execution_options(isolation_level="REPEATABLE READ")
        with conn.begin(), zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            for table in export_tables():
                cols = [c.name for c in table.columns]
                blank = set(REDACTED.get(table.name, []))
                count = 0
                with zf.open(f"{table.name}.csv", "w") as raw:
                    out = io.TextIOWrapper(raw, encoding="utf-8-sig", newline="")
                    w = csv.writer(out)
                    w.writerow(cols)
                    result = conn.execution_options(stream_results=True).execute(select(table))
                    for row in result:
                        w.writerow(["" if c in blank else _cell(v) for c, v in zip(cols, row)])
                        count += 1
                    out.flush()
                    out.detach()
                tables_info[table.name] = {
                    "rows": count,
                    "columns": [
                        {"name": c.name, "type": str(c.type), "nullable": bool(c.nullable), "primary_key": bool(c.primary_key),
                         "foreign_key": next((fk.target_fullname for fk in c.foreign_keys), None)}
                        for c in table.columns
                    ],
                }
            manifest = {
                "format_version": FORMAT_VERSION,
                "app": "PharmaCore",
                "exported_at": clock.now().isoformat(timespec="seconds"),
                "engine": "sqlite" if _dbm.IS_SQLITE else "postgresql",
                "migration": migration_state(),
                "redacted_columns": REDACTED,
                "skipped_tables": sorted(SKIPPED_TABLES),
                "tables": tables_info,
            }
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            zf.writestr("README.txt", README)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    finally:
        conn.close()
    return path, manifest


def export_full_zip(db, user, request) -> tuple[Path, str]:
    """Build the owner's full export, leave an audit line, and answer with the zip path and its download name."""
    from app.core.security import log_audit

    path, manifest = build_export_zip()
    rows = sum(t["rows"] for t in manifest["tables"].values())
    log_audit(db, "DATA_EXPORTED", "system", "", f"Full data export: {len(manifest['tables'])} tables, {rows} rows",
              user=user, severity="warning", request=request)
    db.commit()
    return path, f"pharmacore_export_{clock.now().strftime('%Y%m%d_%H%M%S')}.zip"

"""Load a PharmaCore data export (zip of CSVs) into an EMPTY database.

Usage (from backend/, DATABASE_URL points at the target; default is the local SQLite file):
    python scripts/import_export_zip.py export.zip [--admin-password NEW]

It creates the tables, loads every CSV in dependency order and checks the row counts against manifest.json.
It refuses to run if the target already has users. Password and PIN hashes are not in an export, so every
account gets an unusable password; --admin-password sets one for the owner account (username "admin").
Everyone else signs in after the owner sets a new password for them in the Employees page.
"""
import argparse
import csv
import io
import json
import sys
import zipfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import func, select, text  # noqa: E402

from app.core.database import Base, IS_SQLITE, engine  # noqa: E402
from app import models  # noqa: E402,F401

UNUSABLE_HASH = "!no-password-set"


def convert(value: str, column):
    if value == "":
        # An empty cell is NULL for nullable columns; a NOT NULL text column gets an empty string.
        if column.nullable:
            return None
        pt = _python_type(column)
        return "" if pt is str else None
    pt = _python_type(column)
    if pt is bool:
        return value.strip().lower() in ("1", "true", "t", "yes")
    if pt is int:
        return int(value)
    if pt is float:
        return float(value)
    if pt is Decimal:
        return Decimal(value)
    if pt is datetime:
        return datetime.fromisoformat(value)
    if pt is date:
        return date.fromisoformat(value)
    if pt is bytes:
        return bytes.fromhex(value)
    return value


def _python_type(column):
    try:
        return column.type.python_type
    except NotImplementedError:
        return str


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("zipfile")
    ap.add_argument("--admin-password", default=None)
    args = ap.parse_args()

    zf = zipfile.ZipFile(args.zipfile)
    manifest = json.loads(zf.read("manifest.json"))
    if manifest.get("format_version") != 1:
        print(f"Unsupported export format {manifest.get('format_version')}")
        return 1
    Base.metadata.create_all(bind=engine)
    with engine.connect() as conn:
        if conn.execute(select(func.count()).select_from(models.User.__table__)).scalar():
            print("The target database already has users. Import needs an empty database.")
            return 1

    redacted = manifest.get("redacted_columns", {})
    loaded = {}
    try:
        _load(zf, manifest, redacted, loaded, args)
    except ImportMismatch as exc:
        for t, n in loaded.items():
            print(f"{t}: {n} rows")
        print("ROW COUNT MISMATCH:", exc.bad)
        print("Nothing was imported (rolled back). Fix the export and run again.")
        return 1
    for t, n in loaded.items():
        print(f"{t}: {n} rows")
    print("Import complete. Row counts match the manifest.")
    return 0


class ImportMismatch(Exception):
    def __init__(self, bad):
        super().__init__("row count mismatch")
        self.bad = bad


def _load(zf, manifest, redacted, loaded, args) -> None:
    with engine.begin() as conn:
        if IS_SQLITE:
            conn.execute(text("PRAGMA foreign_keys=OFF"))
        for table in Base.metadata.sorted_tables:
            member = f"{table.name}.csv"
            if member not in zf.namelist():
                continue
            reader = csv.DictReader(io.TextIOWrapper(zf.open(member), encoding="utf-8-sig", newline=""))
            batch, n = [], 0
            for row in reader:
                rec = {}
                for col in table.columns:
                    if col.name not in row:
                        continue
                    if col.name in redacted.get(table.name, []):
                        rec[col.name] = UNUSABLE_HASH if col.name == "password_hash" else ""
                    else:
                        rec[col.name] = convert(row[col.name], col)
                batch.append(rec)
                n += 1
                if len(batch) >= 2000:
                    conn.execute(table.insert(), batch)
                    batch = []
            if batch:
                conn.execute(table.insert(), batch)
            loaded[table.name] = n
            pk = list(table.primary_key.columns)
            if not IS_SQLITE and len(pk) == 1 and _python_type(pk[0]) is int and n:
                conn.execute(text(
                    f"SELECT setval(pg_get_serial_sequence('{table.name}', '{pk[0].name}'), "
                    f"(SELECT MAX({pk[0].name}) FROM {table.name}))"))
        bad = [(t, info["rows"], loaded.get(t, 0)) for t, info in manifest["tables"].items() if loaded.get(t, 0) != info["rows"]]
        if bad:
            # Checked before commit: a mismatch must not leave a half-filled database that blocks a retry.
            raise ImportMismatch(bad)
        if args.admin_password:
            from app.core.security import hash_password
            conn.execute(models.User.__table__.update().where(models.User.__table__.c.username == "admin")
                         .values(password_hash=hash_password(args.admin_password)))
    if IS_SQLITE:
        with engine.begin() as conn:
            conn.execute(text("PRAGMA foreign_keys=ON"))


if __name__ == "__main__":
    sys.exit(main())

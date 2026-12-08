"""The two entry points: analyze (preview, writes nothing) and apply (same plan, written in one transaction)."""
import csv
import dataclasses
import datetime as dt
import io
import json
from decimal import Decimal
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import clock
from app.core.database import WRITE_LOCK
from app.core.security import log_audit
from app.models import CatalogImportRun, Medicine, MedicinePriceHistory
from app.modules.catalog.importing import executor
from app.modules.catalog.importing.matching import MedSnap
from app.modules.catalog.importing.planner import Plan, plan_catalog, plan_price_list
from app.modules.catalog.importing.readers import FileProblem, Table, read_table
from app.modules.catalog.importing.schema import ImportOptions
from app.modules.catalog.importing.validation import Issue
from app.modules.catalog.importing.validation import validate_table

KINDS = ("catalog", "price_list", "eda_catalog")
# eda_catalog: an Egyptian Drug Authority registry export (Arabic-first columns, no stock
# columns, registry/registration columns are ignored and listed as unrecognized). Planned
# exactly like a catalog import but recorded under its own kind so the run history and
# undo notes say where the file came from.
_ITEMS_IN_REPORT = 300


class ApplyRefused(Exception):
    """The apply request cannot proceed (file changed since the preview, nothing to apply, race on a unique code)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _dec(v) -> Optional[Decimal]:
    return None if v is None else Decimal(str(v))


def load_snapshots(db: Session) -> list[MedSnap]:
    out = []
    for m in db.query(Medicine).all():
        out.append(MedSnap(
            id=m.id, name_en=m.name_en or "", name_ar=m.name_ar or "", brand_name=m.brand_name or "",
            active_ingredient=m.active_ingredient or "", barcode=m.barcode or "", gtin=m.gtin or "",
            egs_code=m.egs_tax_code or "", category=m.category or "", manufacturer=m.manufacturer or "",
            dosage_form=m.dosage_form or "", strength=m.strength or "", package_size=m.package_size or "",
            strips_per_box=m.strips_per_box or 1, tablets_per_strip=m.tablets_per_strip or 1,
            requires_prescription=bool(m.requires_prescription), storage_requirements=m.storage_requirements or "",
            purchase_price=_dec(m.purchase_price) or Decimal("0"), selling_price=_dec(m.selling_price) or Decimal("0"),
            official_price=_dec(m.official_price), min_stock=m.min_stock if m.min_stock is not None else 15,
            is_active=bool(m.is_active)))
    return out


def previous_run(db: Session, kind: str, file_sha256: str) -> Optional[CatalogImportRun]:
    """The run that already applied this exact file, if any (newest first). The fast path: bytes, no row reading."""
    return (db.query(CatalogImportRun).filter(CatalogImportRun.kind == kind, CatalogImportRun.file_sha256 == file_sha256)
            .order_by(CatalogImportRun.id.desc()).first())


def previous_run_by_rows(db: Session, kind: str, fingerprint: str) -> Optional[CatalogImportRun]:
    """The run that already applied these exact rows, whatever its bytes looked like (#2356).

    The same export re-saved by another spreadsheet arrives with other line endings or other decimal formatting: a
    different sha256, the same data. Applying it again adds its opening stock a second time, so identity has to be the
    row set. Runs written before the fingerprint existed carry "" and are only ever found by their bytes."""
    if not fingerprint:
        return None
    return (db.query(CatalogImportRun).filter(CatalogImportRun.kind == kind, CatalogImportRun.rows_fingerprint == fingerprint)
            .order_by(CatalogImportRun.id.desc()).first())


def build_plan(db: Session, table: Table, kind: str, options: ImportOptions, today: Optional[dt.date] = None) -> Plan:
    if kind not in KINDS:
        raise ValueError("unknown kind")
    rows = validate_table(table.rows, kind, options)
    existing = load_snapshots(db)
    if kind in ("catalog", "eda_catalog"):
        plan = plan_catalog(rows, existing, options)
        carries_stock = any(it.lots for it in plan.items)
        # bytes first (cheap and exact), then the row set: the same data re-exported is the same import (#2356)
        prev, match = (previous_run(db, kind, table.sha256) if carries_stock else None), "bytes"
        if not prev and carries_stock:
            prev, match = previous_run_by_rows(db, kind, table.rows_fingerprint), "rows"
        if prev:
            # opening stock adds a new batch every time: applying the same file twice would double the stock
            when = prev.created_at.strftime("%Y-%m-%d %H:%M") if prev.created_at else ""
            plan.already_applied = {"run_id": prev.id, "applied_at": prev.created_at.isoformat() if prev.created_at else None,
                                    "username": prev.username or "", "match": match}
            for it in plan.items:
                if it.lots:
                    text = (f"This exact file was already applied in run #{prev.id} ({when}). Applying it again adds the stock a second time."
                            if match == "bytes" else
                            f"These same rows were already applied in run #{prev.id} ({when}), from a file that differed only in formatting "
                            "(line endings, spacing or how the numbers were written). Applying them again adds the stock a second time.")
                    it.issues.append(Issue("file_already_applied", "quantity", text, "warning"))
        return plan
    return plan_price_list(rows, existing, options, today or clock.today())


def _report(table: Table, plan: Plan, kind: str, options: ImportOptions, run_id: Optional[int] = None, stats: Optional[dict] = None,
            items_limit: int = _ITEMS_IN_REPORT) -> dict:
    # Problems first: the owner needs to see what will NOT happen before what will.
    order = {"error": 0, "conflict": 1, "unmatched": 2, "held": 3, "update": 4, "create": 5, "unchanged": 6}
    items = sorted(plan.items, key=lambda i: (order.get(i.action, 9), i.lines[0]))
    warnings = sum(1 for it in plan.items for i in it.issues if i.level == "warning")
    return {
        "kind": kind,
        "file_sha256": table.sha256,
        "file_type": table.kind,
        "rows_in_file": len(table.rows),
        "columns_used": table.columns,
        "columns_ignored": table.ignored_headers,
        "options": dataclasses.asdict(options),
        "already_applied": plan.already_applied,
        "counts": plan.counts(),
        "warnings": warnings,
        "stats": stats or {},
        "run_id": run_id,
        "items": [i.as_dict() for i in items[:items_limit]],
        "items_total": len(items),
        "items_truncated": len(items) > items_limit,
    }


def analyze(db: Session, data: bytes, filename: str, kind: str, options: ImportOptions) -> dict:
    """Preview. Reads the database, writes nothing. Raises FileProblem when the file cannot be read at all."""
    table = read_table(data, filename, options.max_rows)
    plan = build_plan(db, table, kind, options)
    return _report(table, plan, kind, options)


def apply(db: Session, data: bytes, filename: str, kind: str, options: ImportOptions, user,
          expected_sha256: str, source_label: str = "", confirm_duplicate: bool = False) -> dict:
    """Write the plan. `expected_sha256` is the file hash from the preview: a different file is refused,
    so what the owner reviewed is exactly what is applied. One transaction: all rows or none."""
    table = read_table(data, filename, options.max_rows)
    if table.sha256 != (expected_sha256 or "").lower():
        raise ApplyRefused("file_changed", "This is not the file that was previewed. Preview it again, then apply.")
    with WRITE_LOCK:
        plan = build_plan(db, table, kind, options)
        # confirm_duplicate is the owner saying "yes, do it again"; overwrite is the same intent expressed by the run
        # options, and refusing it would be an obstacle rather than a safety (#2356)
        if plan.already_applied and not (confirm_duplicate or options.overwrite):
            run_id = plan.already_applied["run_id"]
            if plan.already_applied.get("match") == "rows":
                raise ApplyRefused("duplicate_rows",
                                   f"These same rows were already applied in run #{run_id}, from a file that differed only in formatting "
                                   "(line endings, spacing or how the numbers were written). Applying them again adds its opening stock a second time. "
                                   "Confirm if that is really what you want. / نفس الصفوف دي اتنفّذت قبل كده في run "
                                   f"#{run_id}، من ملف فرقه التنسيق بس (نهاية السطور أو المسافات أو شكل كتابة الأرقام). تنفيذها تاني "
                                   "هيضيف الكميات مرة تانية. أكّد لو ده مقصود.")
            raise ApplyRefused("duplicate_file",
                               f"This exact file was already applied in run #{run_id}. Applying it again adds its opening stock a second time. "
                               "Confirm if that is really what you want. / نفس الملف ده اتنفّذ قبل كده، وتنفيذه تاني هيضيف الكميات مرة تانية. أكّد لو ده مقصود.")
        writes = [it for it in plan.items if it.action in ("create", "update")]
        if not writes:
            raise ApplyRefused("nothing_to_apply", "Nothing to apply: every row is unchanged, held or has a problem.")
        run = CatalogImportRun(
            kind=kind, filename=(filename or "")[:200], file_sha256=table.sha256,
            rows_fingerprint=table.rows_fingerprint,
            options=json.dumps(dataclasses.asdict(options)), rows_total=len(table.rows),
            source_label=(source_label or "")[:160], user_id=getattr(user, "id", None),
            username=getattr(user, "username", "") or "")
        try:
            db.add(run)
            db.flush()
            stats = executor.execute(db, plan, run, user)
            counts = plan.counts()
            run.created_count = stats["created"]
            run.updated_count = stats["updated"]
            run.unchanged_count = counts.get("unchanged", 0)
            run.skipped_count = sum(counts.get(k, 0) for k in ("error", "conflict", "unmatched", "held"))
            run.summary = executor.summary_json(plan, stats)
            action = "CATALOG_IMPORTED" if kind in ("catalog", "eda_catalog") else "PRICE_LIST_APPLIED"
            log_audit(db, action, "catalog_import_run", str(run.id),
                      f"{filename}: {stats['created']} created, {stats['updated']} updated, {stats['official_prices']} official prices, "
                      f"{stats['selling_prices']} selling prices, {stats['opening_units']} opening units in {stats['opening_batches']} batches, {run.skipped_count} skipped. sha256 {table.sha256[:12]}",
                      user=user, severity="warning" if stats["selling_prices"] or stats["batches_capped"] or stats["opening_units"] else "info")
            db.commit()
        except IntegrityError:
            db.rollback()
            raise ApplyRefused("code_taken", "A barcode or GTIN in the file was taken by another change while importing. Nothing was written. Preview and try again.")
        except Exception:
            db.rollback()
            raise
        return _report(table, plan, kind, options, run_id=run.id, stats=stats)


def run_to_dict(run: CatalogImportRun, with_summary: bool = False) -> dict:
    d = {"id": run.id, "kind": run.kind, "filename": run.filename, "file_sha256": run.file_sha256, "rows_total": run.rows_total,
         "created": run.created_count, "updated": run.updated_count, "unchanged": run.unchanged_count, "skipped": run.skipped_count,
         "source_label": run.source_label, "username": run.username, "created_at": run.created_at.isoformat() if run.created_at else None}
    if with_summary:
        d["options"] = json.loads(run.options or "{}")
        d["summary"] = json.loads(run.summary or "{}")
    return d


def template_csv(headers: list[str]) -> bytes:
    """An empty CSV with those column names, UTF-8 with a BOM so Excel opens the Arabic headers."""
    buf = io.StringIO()
    csv.writer(buf).writerow(headers)
    return buf.getvalue().encode("utf-8-sig")


def list_runs(db: Session, kind: Optional[str], limit: int) -> list[dict]:
    """The import history, newest first, narrowed to one kind when one is given."""
    q = db.query(CatalogImportRun)
    if kind:
        q = q.filter(CatalogImportRun.kind == kind)
    return [run_to_dict(r) for r in q.order_by(CatalogImportRun.id.desc()).limit(limit).all()]


def get_run(db: Session, run_id: int) -> Optional[CatalogImportRun]:
    """One run, or None when there is no such run."""
    return db.query(CatalogImportRun).filter(CatalogImportRun.id == run_id).first()


def price_history(db: Session, medicine_id: int, limit: int) -> Optional[list[dict]]:
    """Official and selling price changes made by imports, newest first. None when the medicine is unknown."""
    if not db.query(Medicine.id).filter(Medicine.id == medicine_id).first():
        return None
    rows = (db.query(MedicinePriceHistory).filter(MedicinePriceHistory.medicine_id == medicine_id)
            .order_by(MedicinePriceHistory.id.desc()).limit(limit).all())
    return [{"id": r.id, "field": r.field, "old": r.old_value, "new": r.new_value, "rule": r.rule, "batch_id": r.batch_id,
             "run_id": r.run_id, "effective_date": r.effective_date.isoformat() if r.effective_date else None,
             "user_id": r.user_id, "at": r.created_at.isoformat() if r.created_at else None} for r in rows]


__all__ = ["analyze", "apply", "ApplyRefused", "FileProblem", "ImportOptions", "run_to_dict", "build_plan", "load_snapshots",
           "template_csv", "list_runs", "get_run", "price_history"]

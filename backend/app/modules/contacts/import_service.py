"""Preview (writes nothing) and apply (one transaction) for customer/supplier migration imports.

Duplicates are skipped, never merged, and every decision is listed per row. The run is recorded in
CatalogImportRun with kind "customers" or "suppliers", with the created ids in the summary so a later
undo can delete exactly the rows this run created.
"""
import json
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import WRITE_LOCK
from app.core.permissions import is_owner
from app.core.security import log_audit
from app.models import CatalogImportRun, Customer, Supplier
from app.modules.contacts.importing import FileProblem, plan_rows, read_table
from app.modules.customers.customers_service import phone_key

KINDS = ("customers", "suppliers")
_ITEMS_IN_REPORT = 300


class ApplyRefused(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def list_runs(db: Session, kind: Optional[str], limit: int) -> list[dict]:
    """This module's import history, newest first, narrowed to one kind when one is given."""
    q = db.query(CatalogImportRun).filter(CatalogImportRun.kind.in_(KINDS))
    if kind:
        q = q.filter(CatalogImportRun.kind == kind)
    return [_run_dict(r) for r in q.order_by(CatalogImportRun.id.desc()).limit(limit).all()]


def _run_dict(run: CatalogImportRun) -> dict:
    return {"id": run.id, "kind": run.kind, "filename": run.filename, "file_sha256": run.file_sha256,
            "rows_total": run.rows_total, "created": run.created_count, "skipped": run.skipped_count,
            "existing": run.unchanged_count, "source_label": run.source_label, "username": run.username,
            "created_at": run.created_at.isoformat() if run.created_at else None}


def _existing(db: Session, kind: str) -> tuple[set[str], set[str]]:
    if kind == "customers":
        # keyed like the file's rows: the same number spelled with spaces, dashes or a +20 prefix is one customer
        phones = {phone_key(p) for (p,) in db.query(Customer.phone).all() if p}
        return phones, set()
    names: set[str] = set()
    for en, ar in db.query(Supplier.name_en, Supplier.name_ar).all():
        for n in (en, ar):
            if n:
                names.add(" ".join(n.strip().lower().split()))
    return set(), names


def _counts(outcomes) -> dict:
    c = {"create": 0, "existing": 0, "error": 0}
    for o in outcomes:
        c[o.action] = c.get(o.action, 0) + 1
    return c


def _report(kind: str, table, outcomes, run_id: Optional[int] = None, created_ids: Optional[list[int]] = None) -> dict:
    order = {"error": 0, "existing": 1, "create": 2}
    items = sorted(outcomes, key=lambda o: (order.get(o.action, 9), o.line))
    return {
        "kind": kind,
        "file_sha256": table.sha256,
        "rows_in_file": len(table.rows),
        "columns_used": table.columns,
        "columns_ignored": table.ignored_headers,
        "counts": _counts(outcomes),
        "run_id": run_id,
        "items": [{"line": o.line, "action": o.action, "name": o.name, "message_en": o.message_en, "message_ar": o.message_ar}
                  for o in items[:_ITEMS_IN_REPORT]],
        "items_total": len(items),
        "items_truncated": len(items) > _ITEMS_IN_REPORT,
    }


def analyze(db: Session, data: bytes, filename: str, kind: str, may_set_credit_limit: bool = True) -> dict:
    """Preview. Reads the database, writes nothing."""
    if kind not in KINDS:
        raise ValueError("unknown kind")
    table = read_table(data, filename)
    phones, names = _existing(db, kind)
    outcomes, _ = plan_rows(kind, table, phones, names, may_set_credit_limit=may_set_credit_limit)
    return _report(kind, table, outcomes)


def apply(db: Session, data: bytes, filename: str, kind: str, user, expected_sha256: str, source_label: str = "") -> dict:
    """Creates only the rows the preview marked "create". Never updates an existing customer or supplier."""
    if kind not in KINDS:
        raise ValueError("unknown kind")
    table = read_table(data, filename)
    if table.sha256 != (expected_sha256 or "").lower():
        raise ApplyRefused("file_changed", "This is not the file that was previewed. Preview it again, then apply.")
    with WRITE_LOCK:
        phones, names = _existing(db, kind)
        outcomes, to_create = plan_rows(kind, table, phones, names,
                                        may_set_credit_limit=is_owner(user))
        if not to_create:
            raise ApplyRefused("nothing_to_apply", "Nothing to apply: every row already exists or has a problem.")
        run = CatalogImportRun(
            kind=kind, filename=(filename or "")[:200], file_sha256=table.sha256,
            options="{}", rows_total=len(table.rows), source_label=(source_label or "")[:160],
            user_id=getattr(user, "id", None), username=getattr(user, "username", "") or "")
        model = Customer if kind == "customers" else Supplier
        created_ids: list[int] = []
        try:
            db.add(run)
            db.flush()
            for rec in to_create:
                obj = model(**rec)
                db.add(obj)
                db.flush()
                created_ids.append(obj.id)
            counts = _counts(outcomes)
            run.created_count = len(created_ids)
            run.updated_count = 0
            run.unchanged_count = counts.get("existing", 0)
            run.skipped_count = counts.get("error", 0)
            run.summary = json.dumps({"created_ids": created_ids, "counts": counts})
            log_audit(db, "CUSTOMERS_IMPORTED" if kind == "customers" else "SUPPLIERS_IMPORTED", "catalog_import_run", str(run.id),
                      f"{filename}: {len(created_ids)} created, {run.unchanged_count} existing skipped, {run.skipped_count} errors. sha256 {table.sha256[:12]}",
                      user=user, severity="info")
            db.commit()
        except IntegrityError:
            db.rollback()
            raise ApplyRefused("row_taken", "A row in the file matched a record created while importing. Nothing was written. Preview and try again.")
        except Exception:
            db.rollback()
            raise
        report = _report(kind, table, outcomes, run_id=run.id)
        report["created_ids"] = created_ids
        return report


def _references(db: Session, kind: str, rec_id: int) -> list[str]:
    """Why an imported row cannot be deleted: the records that point at it."""
    from app.models import (CustomerPayment, CustomerPolicy, MedicineBatch, PurchaseOrder, Sale,
                            SupplierCreditNote, SupplierPayment, SupplierPrice)
    if kind == "customers":
        refs = []
        if db.query(Sale).filter(Sale.customer_id == rec_id).count():
            refs.append("sales")
        if db.query(CustomerPayment).filter(CustomerPayment.customer_id == rec_id).count():
            refs.append("payments")
        if db.query(CustomerPolicy).filter(CustomerPolicy.customer_id == rec_id).count():
            refs.append("insurance_policies")
        return refs
    refs = []
    if db.query(PurchaseOrder).filter(PurchaseOrder.supplier_id == rec_id).count():
        refs.append("purchase_orders")
    if db.query(MedicineBatch).filter(MedicineBatch.supplier_id == rec_id).count():
        refs.append("stock_batches")
    if db.query(SupplierPrice).filter(SupplierPrice.supplier_id == rec_id).count():
        refs.append("price_list_rows")
    if db.query(SupplierPayment).filter(SupplierPayment.supplier_id == rec_id).count():
        refs.append("payments")
    if db.query(SupplierCreditNote).filter(SupplierCreditNote.supplier_id == rec_id).count():
        refs.append("credit_notes")
    return refs


def undo_run(db: Session, run_id: int, user) -> dict:
    """Delete exactly the rows this run created and that nothing references.

    Referenced rows are kept and listed with the reason; nothing they touch is changed.
    The undo is recorded on the run's summary, so applying it twice deletes nothing more."""
    from app.models.base import local_now
    run = db.query(CatalogImportRun).filter(CatalogImportRun.id == run_id).first()
    if run is None or run.kind not in KINDS:
        raise ApplyRefused("unknown_run", "No customer/supplier import run with this number.")
    summary = json.loads(run.summary or "{}")
    created_ids = summary.get("created_ids") or []
    model = Customer if run.kind == "customers" else Supplier
    deleted: list[int] = []
    kept: list[dict] = []
    gone: list[int] = []
    with WRITE_LOCK:
        try:
            for rec_id in created_ids:
                obj = db.get(model, rec_id)
                if obj is None:
                    gone.append(rec_id)
                    continue
                refs = _references(db, run.kind, rec_id)
                if refs:
                    kept.append({"id": rec_id, "name": obj.name_en or obj.name_ar, "references": refs})
                    continue
                db.delete(obj)
                deleted.append(rec_id)
            summary["undone_at"] = local_now().isoformat()
            summary["undone_deleted_ids"] = sorted(set(summary.get("undone_deleted_ids") or []) | set(deleted))
            summary["undone_kept"] = kept
            run.summary = json.dumps(summary)
            log_audit(db, "CUSTOMERS_IMPORT_UNDONE" if run.kind == "customers" else "SUPPLIERS_IMPORT_UNDONE",
                      "catalog_import_run", str(run.id),
                      f"undo of run #{run.id}: {len(deleted)} deleted, {len(kept)} kept (referenced), {len(gone)} already gone",
                      user=user, severity="warning" if deleted else "info")
            db.commit()
        except Exception:
            db.rollback()
            raise
    return {"run_id": run.id, "kind": run.kind, "deleted": len(deleted), "deleted_ids": deleted,
            "kept": kept, "already_gone": len(gone)}

"""The stock exports: what is on hand, what is low, and what expires.

Moved out of report_export.py without a change of behaviour. report_export imports these names back, so
anything that imported or patched them there still resolves.
"""
from datetime import timedelta

from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.core.permissions import can_see_profit
from app.models import Medicine, MedicineBatch
from app.modules.analytics.report_export_core import ExportRequest, Sheet, _money
from app.shared.services import D, tablets_per_box_expr

def _inventory_sheet(req: ExportRequest) -> Sheet:
    query = req.db.query(MedicineBatch).options(joinedload(MedicineBatch.medicine), joinedload(MedicineBatch.branch))
    if req.branch_id:
        query = query.filter(MedicineBatch.branch_id == req.branch_id)
    headers = ["Medicine", "Branch", "Batch", "Expiry", "Qty", "Loose Tablets", "Cost (EGP)", "Total Cost (EGP)"]

    def row(b: MedicineBatch) -> list:
        # an opened box leaves loose tablets with quantity 0: they are still stock on hand and still worth
        # money (same rule as valuation_summary and the expiry reports), priced pro-rata as a share of a box
        loose = b.loose_units or 0
        tpb = max(1, b.medicine.strips_per_box or 1) * max(1, b.medicine.tablets_per_strip or 1) if b.medicine else 1
        return [
            req.name(b.medicine), req.name(b.branch), b.batch_number, b.expiry_date.isoformat(), str(b.quantity),
            str(loose), f"{b.purchase_price:.2f}", _money((D(b.quantity) + D(loose) / D(tpb)) * D(b.purchase_price)),
        ]

    rows = [row(b) for b in query.all() if b.quantity > 0 or (b.loose_units or 0) > 0]
    if not can_see_profit(req.user):
        return Sheet(headers[:6], [r[:6] for r in rows], text_cols=[2, 3])
    return Sheet(headers, rows, money_cols=[6, 7], text_cols=[2, 3])


def _low_stock_sheet(req: ExportRequest) -> Sheet:
    # Sellable quantity per medicine decided in SQL (same rule as serialize_medicine and the medicines list:
    # active, unexpired batches, whole tablets on both sides so the loose tablets of opened boxes count and
    # no float division can flip a boundary), so the export no longer loads every medicine and batch row.
    tpb = tablets_per_box_expr()  # the one pack-size expression, shared with the low-stock rule
    sellable = req.db.query(
        MedicineBatch.medicine_id.label("mid"),
        func.coalesce(func.sum(MedicineBatch.quantity * tpb + MedicineBatch.loose_units), 0).label("tablets"),
    ).join(
        Medicine, Medicine.id == MedicineBatch.medicine_id
    ).filter(
        MedicineBatch.status == "active",
        or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0),
        MedicineBatch.expiry_date > req.today,
    )
    if req.branch_id:
        sellable = sellable.filter(MedicineBatch.branch_id == req.branch_id)
    sellable = sellable.group_by(MedicineBatch.medicine_id).subquery()
    meds = (
        req.db.query(Medicine, func.coalesce(sellable.c.tablets, 0))
        .outerjoin(sellable, sellable.c.mid == Medicine.id)
        .filter(Medicine.is_active == True)  # noqa: E712
        .filter(func.coalesce(sellable.c.tablets, 0) <= Medicine.min_stock * tpb)
        .order_by(Medicine.name_en.asc(), Medicine.id.asc())
        .all()
    )
    headers = ["Barcode", "Medicine", "Category", "Available Qty", "Min Stock", "Purchase Price"]
    rows = [
        # the SQL compares whole tablets; the column shows box-equivalents (whole boxes down) as before
        [m.barcode, req.name(m), req.medicine_category(m.category),
         str(int(tablets or 0) // (max(1, m.strips_per_box or 1) * max(1, m.tablets_per_strip or 1))),
         str(m.min_stock), f"{m.purchase_price:.2f}"]
        for m, tablets in meds
    ]
    if not can_see_profit(req.user):
        return Sheet(headers[:5], [r[:5] for r in rows], text_cols=[0])
    return Sheet(headers, rows, money_cols=[5], text_cols=[0])


def _near_days(db: Session) -> int:
    """The owner's near_expiry_days setting (default 60): the same window as the expiry-by-branch report, the alerts and the dashboard."""
    from app.modules.analytics.dashboard_service import _near_days as owner_setting
    return owner_setting(db)


def _expired_sheet(req: ExportRequest) -> Sheet:
    # loose tablets of an opened box are stock at risk too (same rule as the expiry-by-branch report):
    # a loose-only batch is listed with its loose count, and the cost value prices loose tablets pro-rata
    query = req.db.query(MedicineBatch).options(joinedload(MedicineBatch.medicine), joinedload(MedicineBatch.branch)).filter(
        or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0), MedicineBatch.expiry_date <= req.today + timedelta(days=_near_days(req.db))
    )
    if req.branch_id:
        query = query.filter(MedicineBatch.branch_id == req.branch_id)
    headers = ["Medicine", "Branch", "Batch", "Expiry Date", "Days Left", "Qty", "Cost Value (EGP)"]
    rows = []
    for b in query.order_by(MedicineBatch.expiry_date.asc()).all():
        tpb = D(max(1, b.medicine.strips_per_box or 1) * max(1, b.medicine.tablets_per_strip or 1))
        qty_label = f"{b.quantity} (+{b.loose_units} loose)" if b.loose_units else str(b.quantity)
        rows.append([
            req.name(b.medicine), req.name(b.branch), b.batch_number, b.expiry_date.isoformat(),
            str((b.expiry_date - req.today).days), qty_label, _money((D(b.quantity) + D(b.loose_units) / tpb) * D(b.purchase_price)),
        ])
    if not can_see_profit(req.user):
        return Sheet(headers[:6], [r[:6] for r in rows], text_cols=[2, 3])
    return Sheet(headers, rows, money_cols=[6], text_cols=[2, 3])


def _expiry_action_sheet(req: ExportRequest) -> Sheet:
    """The actionable expiry list: which batch, how much of it is still sellable, what it would still bring in,
    and whether it can go back to the supplier. Cost never appears here - a pharmacist reads this sheet."""
    from app.modules.analytics.reports_service import expiry_action_report
    report = expiry_action_report(req.db, req.user, branch_id=req.branch_id)
    bucket_en = {"expired": "Expired", "within_30": "Expires within 30 days", "within_window": "Expires in the alert window"}
    bucket_ar = {"expired": "منتهي", "within_30": "ينتهي خلال ٣٠ يوم", "within_window": "داخل فترة التنبيه"}
    headers = ["Medicine", "Batch", "Expiry Date", "Days Left", "Boxes", "Loose Tablets", "Sale Value (EGP)",
               "Supplier", "Purchase Order", "Action"]
    if req.ar:
        headers = ["الصنف", "الدفعة", "تاريخ الانتهاء", "الأيام المتبقية", "علب", "أقراص فضفاضة",
                   "قيمة البيع (ج.م)", "المورد", "أمر الشراء", "الحالة"]
    rows = []
    for r in report["rows"]:
        name = (r["name_ar"] or r["name_en"]) if req.ar else (r["name_en"] or r["name_ar"])
        supplier = r["supplier_name_ar"] if req.ar else r["supplier_name_en"]
        rows.append([
            name,
            r["batch_number"],
            r["expiry_date"],
            str(r["days_left"]),
            str(r["quantity"]),
            str(r["loose_units"]),
            f'{r["sale_value"]:.2f}',
            supplier or "",
            str(r["purchase_order_id"] or ""),
            (bucket_ar if req.ar else bucket_en)[r["bucket"]],
        ])
    rows.append(["الإجمالي" if req.ar else "TOTAL", "", "", "", "", "",
                 f'{report["totals"]["sale_value"]:.2f}', "", "", ""])
    return Sheet(headers, rows, money_cols=[6], text_cols=[1, 2])

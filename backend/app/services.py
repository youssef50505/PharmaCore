import io
import re
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import List, Optional, Tuple
from sqlalchemy import update
from sqlalchemy.orm import Session
def payment_terms_days(terms: str) -> int:
    """'Net 30' -> 30, 'Net 45' -> 45, 'Cash on Delivery' -> 0 (due on receipt)."""
    m = re.search(r"(\d+)", terms or "")
    return int(m.group(1)) if m else 0


from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment

from .database import IS_SQLITE
from .models import Medicine, MedicineBatch, Sale, SequenceCounter, SystemSetting

TWOPLACES = Decimal("0.01")


def D(val) -> Decimal:
    """Exact Decimal conversion for financial arithmetic."""
    if isinstance(val, Decimal):
        return val
    return Decimal(str(val or 0))


def money_round(val: Decimal) -> Decimal:
    return D(val).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def money_float(val: Decimal) -> float:
    return float(money_round(val))


def sanitize_csv_cell(value) -> str:
    """Mitigate CSV / Excel Formula Injection (OWASP recommendation)."""
    s = str(value if value is not None else "")
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{s}"
    return s


def next_sequence_number(db: Session, name: str, start_at: int = 1000) -> int:
    """Atomically increment and return a unique sequence value (safe across concurrent sessions)."""
    q = db.query(SequenceCounter).filter(SequenceCounter.name == name)
    if not IS_SQLITE:
        q = q.with_for_update()
    seq = q.first()
    if not seq:
        seq = SequenceCounter(name=name, current_value=start_at)
        db.add(seq)
        db.flush()
    seq.current_value += 1
    db.flush()
    return seq.current_value


def get_settings_dict(db: Session) -> dict[str, str]:
    rows = db.query(SystemSetting).all()
    return {r.key: r.value for r in rows}


def serialize_medicine(med: Medicine, branch_id: Optional[int] = None) -> dict:
    today = date.today()
    all_batches = med.batches or []
    if branch_id:
        batches = [b for b in all_batches if b.branch_id == branch_id]
    else:
        batches = list(all_batches)

    sellable_batches = [
        b for b in batches if b.status == "active" and b.quantity > 0 and b.expiry_date > today
    ]
    sellable_batches.sort(key=lambda b: b.expiry_date)

    expired_qty = sum(
        b.quantity for b in batches if b.quantity > 0 and (b.expiry_date <= today or b.status == "expired")
    )
    available_qty = sum(b.quantity for b in sellable_batches)
    nearest_expiry = sellable_batches[0].expiry_date.isoformat() if sellable_batches else None
    nearest_batch_no = sellable_batches[0].batch_number if sellable_batches else None

    near_expiry_days = 60
    days_to_expiry = (sellable_batches[0].expiry_date - today).days if sellable_batches else None

    return {
        "id": med.id,
        "name_en": med.name_en,
        "name_ar": med.name_ar,
        "brand_name": med.brand_name,
        "active_ingredient": med.active_ingredient,
        "barcode": med.barcode,
        "category": med.category,
        "manufacturer": med.manufacturer,
        "dosage_form": med.dosage_form,
        "strength": med.strength,
        "package_size": med.package_size,
        "purchase_price": med.purchase_price,
        "selling_price": med.selling_price,
        "margin_percent": float(
            ((D(med.selling_price) - D(med.purchase_price)) / D(med.selling_price) * Decimal("100")).quantize(
                Decimal("0.1"), rounding=ROUND_HALF_UP
            )
        )
        if med.selling_price > 0
        else 0.0,
        "min_stock": med.min_stock,
        "storage_requirements": med.storage_requirements,
        "image_url": med.image_url,
        "strips_per_box": med.strips_per_box or 1,
        "tablets_per_strip": med.tablets_per_strip or 1,
        "available_tablets": sum(
            b.quantity * tablets_per_box(med) + (b.loose_units or 0)
            for b in batches
            if b.status == "active" and b.expiry_date > today and (b.quantity > 0 or (b.loose_units or 0) > 0)
        ),
        "requires_prescription": med.requires_prescription,
        "is_active": med.is_active,
        "available_quantity": available_qty,
        "expired_quantity": expired_qty,
        "is_low_stock": available_qty <= med.min_stock,
        "nearest_expiry": nearest_expiry,
        "nearest_batch_number": nearest_batch_no,
        "days_to_expiry": days_to_expiry,
        "is_near_expiry": days_to_expiry is not None and days_to_expiry <= near_expiry_days,
        "batches": [
            {
                "id": b.id,
                "branch_id": b.branch_id,
                "branch_name_en": b.branch.name_en if b.branch else "",
                "branch_name_ar": b.branch.name_ar if b.branch else "",
                "batch_number": b.batch_number,
                "manufacture_date": b.manufacture_date.isoformat() if b.manufacture_date else None,
                "expiry_date": b.expiry_date.isoformat(),
                "quantity": b.quantity,
                "initial_quantity": b.initial_quantity,
                "purchase_price": b.purchase_price,
                "selling_price": b.selling_price if b.selling_price is not None else med.selling_price,
                "status": "expired" if b.expiry_date <= today and b.status == "active" else b.status,
                "days_left": (b.expiry_date - today).days,
            }
            for b in sorted(batches, key=lambda x: x.expiry_date)
        ],
    }


def tablets_per_box(med) -> int:
    return max(1, med.strips_per_box or 1) * max(1, med.tablets_per_strip or 1)


def unit_size(med, unit: str) -> int:
    """How many tablets one selling unit holds. Raises ValueError for a unit this medicine cannot be sold in."""
    tpb = tablets_per_box(med)
    if unit == "box":
        return tpb
    if unit == "strip":
        if (med.strips_per_box or 1) <= 1:
            raise ValueError("This medicine is not sold by strip.")
        return max(1, med.tablets_per_strip or 1)
    if unit == "tablet":
        if tpb <= 1:
            raise ValueError("This medicine is not sold by tablet.")
        return 1
    raise ValueError("Unknown unit.")


def allocate_fefo_tablets(
    db: Session, med, branch_id: int, tablets_needed: int
) -> List[Tuple[MedicineBatch, int]]:
    """FEFO allocation in tablets. Opened boxes (loose tablets) are used first inside each batch."""
    today = date.today()
    tpb = tablets_per_box(med)
    q = (
        db.query(MedicineBatch)
        .filter(
            MedicineBatch.medicine_id == med.id,
            MedicineBatch.branch_id == branch_id,
            MedicineBatch.status == "active",
            MedicineBatch.expiry_date > today,
        )
        .order_by(MedicineBatch.expiry_date.asc(), MedicineBatch.id.asc())
    )
    if not IS_SQLITE:
        q = q.with_for_update()
    batches = [b for b in q.all() if b.quantity > 0 or (b.loose_units or 0) > 0]
    total = sum(b.quantity * tpb + (b.loose_units or 0) for b in batches)
    if total < tablets_needed:
        raise ValueError(
            f"Insufficient non-expired stock (requested {tablets_needed} tablets, available {total}). Expired batches are blocked."
        )
    out: List[Tuple[MedicineBatch, int]] = []
    remaining = tablets_needed
    for b in batches:
        if remaining <= 0:
            break
        take = min(b.quantity * tpb + (b.loose_units or 0), remaining)
        out.append((b, take))
        remaining -= take
    return out


def deduct_tablets(batch: MedicineBatch, tablets: int, tpb: int) -> None:
    total = batch.quantity * tpb + (batch.loose_units or 0)
    if tablets > total:
        raise ValueError("Concurrent stock change detected: insufficient non-expired batch quantity.")
    total -= tablets
    batch.quantity = total // tpb
    batch.loose_units = total % tpb


def restore_tablets(batch: MedicineBatch, tablets: int, tpb: int) -> None:
    total = batch.quantity * tpb + (batch.loose_units or 0) + tablets
    batch.quantity = total // tpb
    batch.loose_units = total % tpb


def allocate_fefo_batches(
    db: Session, medicine_id: int, branch_id: int, qty_needed: int
) -> List[Tuple[MedicineBatch, int]]:
    """Allocate stock strictly from non-expired active batches ordered by earliest expiry (FEFO)."""
    today = date.today()
    q = (
        db.query(MedicineBatch)
        .filter(
            MedicineBatch.medicine_id == medicine_id,
            MedicineBatch.branch_id == branch_id,
            MedicineBatch.status == "active",
            MedicineBatch.quantity > 0,
            MedicineBatch.expiry_date > today,
        )
        .order_by(MedicineBatch.expiry_date.asc(), MedicineBatch.id.asc())
    )
    if not IS_SQLITE:
        q = q.with_for_update()
    batches = q.all()

    total_available = sum(b.quantity for b in batches)
    if total_available < qty_needed:
        raise ValueError(
            f"Insufficient non-expired stock (requested {qty_needed}, available {total_available}). Expired batches are blocked."
        )

    allocations: List[Tuple[MedicineBatch, int]] = []
    remaining = qty_needed
    for batch in batches:
        if remaining <= 0:
            break
        take = min(batch.quantity, remaining)
        allocations.append((batch, take))
        remaining -= take
    return allocations


def atomic_deduct_batch(db: Session, batch_id: int, qty: int) -> None:
    """Atomic conditional stock deduction preventing negative quantities even under contention."""
    today = date.today()
    res = db.execute(
        update(MedicineBatch)
        .where(
            MedicineBatch.id == batch_id,
            MedicineBatch.status == "active",
            MedicineBatch.expiry_date > today,
            MedicineBatch.quantity >= qty,
        )
        .values(quantity=MedicineBatch.quantity - qty)
    )
    if res.rowcount != 1:
        raise ValueError("Concurrent stock change detected: insufficient non-expired batch quantity.")


def build_pdf_report(title: str, subtitle: str, headers: List[str], rows: List[List[str]]) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=28, rightMargin=28, topMargin=32, bottomMargin=28)
    styles = getSampleStyleSheet()
    elements = [
        Paragraph(f"<b>{title}</b>", styles["Title"]),
        Paragraph(subtitle, styles["Normal"]),
        Spacer(1, 14),
    ]

    data = [headers] + rows
    table = Table(data, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f766e")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 9),
                ("FONTSIZE", (0, 1), (-1, -1), 8.5),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    elements.append(table)
    doc.build(elements)
    return buf.getvalue()


def build_sale_receipt_pdf(sale: Sale, settings: dict[str, str]) -> bytes:
    pharmacy_name = settings.get("pharmacy_name_en", "PharmaCore Pharmacy")
    headers = ["Medicine", "Batch", "Qty", "Price (EGP)", "Total (EGP)"]
    rows = [
        [
            it.medicine_name_en,
            it.batch_number or "-",
            str(it.quantity),
            f"{it.unit_price:.2f}",
            f"{it.line_total:.2f}",
        ]
        for it in sale.items
    ]
    rows.append(["", "", "", "Subtotal", f"{sale.subtotal:.2f}"])
    if sale.discount_amount > 0:
        rows.append(["", "", "", "Discount", f"-{sale.discount_amount:.2f}"])
    if sale.tax_amount > 0:
        rows.append(["", "", "", "Tax", f"{sale.tax_amount:.2f}"])
    rows.append(["", "", "", "TOTAL", f"{sale.total_amount:.2f} EGP"])
    rows.append(["", "", "", "Paid / Change", f"{sale.amount_paid:.2f} / {sale.change_amount:.2f}"])

    subtitle = (
        f"Invoice: {sale.invoice_number} | Date: {sale.created_at.strftime('%Y-%m-%d %H:%M')} | "
        f"Payment: {sale.payment_method.upper()} | Status: {sale.status.upper()}"
    )
    return build_pdf_report(f"{pharmacy_name} — Sales Receipt", subtitle, headers, rows)


def build_excel_report(sheet_name: str, headers: List[str], rows: List[List]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name[:31]

    header_fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)

    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    for r in rows:
        ws.append([sanitize_csv_cell(x) if isinstance(x, str) else x for x in r])

    for col in ws.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=10)
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 40)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


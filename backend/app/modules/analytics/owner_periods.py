"""The period arithmetic the owner dashboard and the owner digest share: one day, a range, a drawer's variance.

Read only. Every number here comes from `finance.accounting` so the dashboard, the digest and the ledger agree on
what a sale or a refund is worth. Moved out of `owner_kpi_service` unchanged.
"""
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from decimal import Decimal
from app.core.errors import ApiError
from app.models import Branch, Shift
from app.modules.finance.accounting import sale_effects, totals


def _range_sales(db: Session, start: datetime, end: datetime, branch_id: Optional[int]) -> dict:
    rows = sale_effects(db, start, end, branch_id)
    t = totals(rows)
    gross = float((t["sales_total"] - t["refund_total"]).quantize(Decimal("0.01")))
    n = t["invoices"] - sum(r["count"] for r in rows if r["sign"] < 0 and r.get("whole"))
    return {"revenue": gross, "invoices": n, "avg_ticket": round(gross / n, 2) if n else 0.0}


def _day_sales(db: Session, start: datetime, branch_id: Optional[int]) -> dict:
    return _range_sales(db, start, start + timedelta(days=1), branch_id)


def _drawer_variance(db: Session, start: datetime, end: datetime, branch_id: Optional[int]) -> dict:
    q = db.query(Shift).filter(
        Shift.status == "closed", Shift.difference.isnot(None), Shift.closed_at >= start, Shift.closed_at < end)
    if branch_id:
        q = q.filter(Shift.branch_id == branch_id)
    diffs = [float(s.difference) for s in q.all()]
    return {
        "closed_shifts": len(diffs),
        "net_difference": round(sum(diffs), 2),
        "shifts_with_difference": sum(1 for d in diffs if abs(d) >= 0.01),
        "worst_difference": min(diffs, key=lambda d: -abs(d)) if diffs else 0.0,
    }


def _pct(now_v: float, base: float) -> Optional[float]:
    return round((now_v - base) / base * 100, 1) if base else None


def _require_branch(db: Session, branch_id: Optional[int]) -> None:
    """An unknown branch is an error, not an all-zero branch (same answer as /api/dashboard/summary)."""
    if branch_id is not None and (not 0 < branch_id < 2 ** 31 or db.get(Branch, branch_id) is None):  # past the integer column is a 500 on Postgres
        raise ApiError(404, "branch_not_found", "الفرع غير موجود.")

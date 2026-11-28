"""Advance figures the payroll report needs. No HTTP here (see `api/advances.py` for the routes)."""
from sqlalchemy.orm import Session, joinedload

from app.models import EmployeeAdvance
from app.shared.services import D


def month_deductions(db: Session, user_ids: list[int], period: str) -> dict[int, dict]:
    """Per employee: this month's installments (due or already paid, not skipped) and the outstanding balance.
    Used by the payroll report (owner only)."""
    out: dict[int, dict] = {uid: {"deduction": D(0), "outstanding": D(0), "lines": []} for uid in user_ids}
    advs = (db.query(EmployeeAdvance).options(joinedload(EmployeeAdvance.schedule))
            .filter(EmployeeAdvance.user_id.in_(user_ids), EmployeeAdvance.status != "cancelled").all()) if user_ids else []
    for a in advs:
        o = out[a.user_id]
        for i in a.schedule:
            if i.status == "due":
                o["outstanding"] += D(i.amount)
            if i.period == period and i.status in ("due", "paid"):
                o["deduction"] += D(i.amount)
                o["lines"].append({"advance_id": a.id, "period": i.period, "amount": i.amount, "status": i.status, "note": a.note})
    return out

"""Daily closing: one page for the owner with the day's sales, returns, expenses, the drawer counts of every shift
and a reconciliation of the counted cash against what the system recorded.

Owner, or a shift manager holding the expected-cash grant: the expected drawer amount and the variances are what
the blind close hides from everyone else, so an assistant holding that grant (or anyone outside the shift-manager
role) does not get the branch's day.
All money is Decimal; floats appear only in the JSON output."""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.core.database import get_db
from app.core.guards import export_guard_dependency
from app.models import Branch, User
from app.core.permissions import can_see_expected_cash, has_role, is_owner
from app.core.security import get_current_user
from app.shared.services import build_excel_report, build_pdf_report
# build_closing and closing_export_rows live in pos/daily_closing_service.py; they stay importable from here.
from app.modules.pos.daily_closing_service import AR_METHODS, build_closing, closing_export_rows  # noqa: F401
from app.core import clock

router = APIRouter()


def _require_report_access(user: User) -> None:
    """The owner, or a shift manager the owner granted the expected-cash capability (the person who reconciles the
    day). The grant alone is not enough: handed to an assistant it would open every drawer's variance."""
    if is_owner(user):
        return
    if has_role(user, "shift_manager", "pharmacist") and can_see_expected_cash(user):
        return
    raise ApiError(403, "report_owner_only",
                   "Only the owner, or a shift manager with the expected-cash permission, can see this report.")


def _branch(db: Session, branch_id: Optional[int]) -> Optional[int]:
    if branch_id and not db.query(Branch.id).filter(Branch.id == branch_id).first():
        raise ApiError(400, "branch_invalid", "Branch not found.")
    return branch_id


@router.get("/api/finance/daily-closing")
def daily_closing(
    day: Optional[date] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _require_report_access(current_user)
    return build_closing(db, day or clock.today(), _branch(db, branch_id))




@router.get("/api/finance/daily-closing/export")
def daily_closing_export(
    day: Optional[date] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    fmt: str = Query(default="pdf", pattern="^(pdf|xlsx)$"),
    lang: str = Query(default="en", pattern="^(en|ar)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _guard: None = Depends(export_guard_dependency)):
    _require_report_access(current_user)
    d = build_closing(db, day or clock.today(), _branch(db, branch_id))
    ar = lang == "ar"
    t = (lambda en, a: a if ar else en)
    rows = closing_export_rows(d, ar)
    headers = [t("Item", "البند"), t("Amount (EGP)", "المبلغ (ج.م)"), t("Count / note", "العدد / ملاحظة")]
    stamp = clock.now().strftime("%Y-%m-%d %H:%M")
    title = f"فارما كور: الإغلاق اليومي {d['day']}" if ar else f"PharmaCore Daily Closing {d['day']}"
    subtitle = (f"تاريخ الإصدار: {stamp} | أصدره: {current_user.full_name_ar or current_user.full_name_en}" if ar
                else f"Generated on {stamp} | by {current_user.full_name_en}")
    if fmt == "pdf":
        return Response(content=build_pdf_report(title, subtitle, headers, rows, lang=lang), media_type="application/pdf",
                        headers={"Content-Disposition": f"attachment; filename=pharmacore_daily_closing_{d['day']}.pdf"})
    data = build_excel_report("الإغلاق اليومي" if ar else "daily_closing", headers, rows, lang=lang, money_cols=[1], text_cols=[0])
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename=pharmacore_daily_closing_{d['day']}.xlsx"})

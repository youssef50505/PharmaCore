"""The parts of the extras reports that profit and loss, VAT and movement share: the month window, the
owner check, and the expense category labels.

Moved out of report_extras_service.py without a change of behaviour. The service imports these names back,
so anything that imported or patched them there still resolves.
"""
import calendar
import re
from datetime import date
from typing import Optional

from fastapi import HTTPException

from app.core import clock
from app.core.errors import ApiError
from app.core.monthcheck import check_year_month
from app.core.permissions import can_see_profit
from app.models import User
from app.modules.analytics.report_export import AR_EXPENSE_CATEGORY, EN_EXPENSE_CATEGORY

EXPENSE_AR = AR_EXPENSE_CATEGORY
EXPENSE_EN = EN_EXPENSE_CATEGORY


def _month_bounds(month: Optional[str]) -> tuple[date, date, str]:
    if month:
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            raise ApiError(400, "month_invalid", "month must look like 2026-11")
        y, m = int(month[:4]), int(month[5:])
        try:
            check_year_month(y, m)
        except HTTPException:
            raise ApiError(400, "month_invalid", "month must look like 2026-11")
    else:
        t = clock.today()
        y, m = t.year, t.month
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1]), f"{y:04d}-{m:02d}"


def _owner(user: User) -> None:
    if not can_see_profit(user):
        raise ApiError(403, "report_owner_only", "This report is for the owner only.")

"""HTTP routes only: the logic lives in `app.modules.analytics.dashboard_service`."""

from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.models import (
    User,
)
from app.core.security import get_current_user
from app.modules.analytics import dashboard_service


from app.modules.analytics.dashboard_service import (  # noqa: F401  (names other modules and tests import from here)
    sales_chart as _sales_chart,
    recent_transactions as _recent_transactions,
    own_shift_ids as _own_shift_ids,
    shift_results as _shift_results,
    my_sales_dashboard as _my_sales_dashboard,
    my_shift_dashboard as _my_shift_dashboard,
    dashboard_data as _dashboard_data,
)

router = APIRouter()


@router.get("/api/dashboard/summary")
def dashboard_summary(
    branch_id: Optional[int] = Query(default=None),
    period: str = Query(default="daily", pattern="^(daily|weekly|monthly)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Delivery gets an empty hours-view shell: the UI renders only his own attendance,
    # so the pharmacy-wide numbers, stock value and customer names never leave the server.
    return dashboard_service.dashboard_summary(branch_id=branch_id, period=period, db=db, current_user=current_user)

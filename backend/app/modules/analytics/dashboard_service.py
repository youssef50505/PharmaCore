"""Dashboard read model: KPI cards, sales chart, recent transactions and the per-role (owner, shift, own sales) views."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional
from sqlalchemy import and_, case, false, func, or_
from sqlalchemy.orm import Session, joinedload, selectinload
from app.core import clock
from app.core.errors import ApiError
from app.modules.analytics.reports_schemas import _Scope
from app.modules.analytics.reports_service import medicine_rows
from app.modules.finance.accounting import cashier_effects, sale_effects, totals
from app.modules.platform.alerts import visible_notifications
from app.modules.pos.shift_read_model import drawer_condition
from app.models import (
    Branch,
    Medicine,
    MedicineBatch,
    Notification,
    PurchaseOrder,
    Sale,
    SaleReturn,
    Shift,
    ShiftMember,
    SystemSetting,
    User,
)
from app.core.permissions import can_see_profit
from app.shared.services import D, has_batch_rows_expr, money_float, serialize_medicine, tablets_per_box_expr


def month_starts(today: date, count: int = 6) -> list[date]:
    """First day of each of the last `count` calendar months, oldest first, ending with today's month."""
    y, m = today.year, today.month
    out = []
    for _ in range(count):
        out.append(date(y, m, 1))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return out[::-1]


def chart_window(today: date, period: str) -> tuple[datetime, datetime]:
    """The half-open time window the chart for this period renders."""
    if period == "daily":
        range_start = today - timedelta(days=13)
    elif period == "weekly":
        range_start = today - timedelta(days=41)
    else:
        range_start = month_starts(today)[0]
    return (datetime.combine(range_start, datetime.min.time()),
            datetime.combine(today + timedelta(days=1), datetime.min.time()))


def _chart_daily(sales_q, lo, hi, db, branch_id, cashier_id) -> dict:
    """Per-day (count, sales, cost, tax) over the chart window. The shop-wide chart is net of refunds on the refund day."""
    rows = [] if (db is not None and cashier_id is None) else (
        sales_q.with_entities(
            func.date(Sale.created_at),
            func.count(Sale.id),
            func.coalesce(func.sum(Sale.total_amount), 0.0),
            func.coalesce(func.sum(Sale.total_cost), 0.0),
            func.coalesce(func.sum(Sale.tax_amount), 0.0),
        )
        .filter(Sale.created_at >= lo, Sale.created_at < hi)
        .group_by(func.date(Sale.created_at))
        .all()
    )
    daily = {str(r[0]): (int(r[1]), D(str(r[2])), D(str(r[3])), D(str(r[4]))) for r in rows}
    if db is not None and cashier_id is None:
        by_day: dict[date, list] = {}
        for r in sale_effects(db, lo, hi, branch_id, by_day=True):
            by_day.setdefault(r["day"], []).append(r)
        for d_, rows_ in by_day.items():
            t = totals(rows_)
            cancelled = sum(r["count"] for r in rows_ if r["sign"] < 0 and r.get("whole"))
            # (count, gross sales, cost, tax) net of refunds
            daily[d_.isoformat()] = (t["invoices"] - cancelled, t["sales_total"] - t["refund_total"], t["cogs"], t["tax"])
    return daily


def _chart_bucket(d0: date, d1: date, daily: dict, cashier_id, db, with_profit: bool) -> dict:
    """One chart point: the sales and transactions of a day range, profit only where the caller asked for it."""
    if cashier_id is not None and db is not None:
        # one cashier's chart is net of refunds like his KPI card (accounting.cashier_effects)
        mine = cashier_effects(db, datetime.combine(d0, datetime.min.time()),
                               datetime.combine(d1 + timedelta(days=1), datetime.min.time()), None).get(cashier_id)
        return {"sales": money_float(mine["total"]) if mine else 0.0, "transactions": max(int(mine["count"]), 0) if mine else 0}
    n, amt, cost, tax = 0, Decimal("0"), Decimal("0"), Decimal("0")
    d = d0
    while d <= d1:
        v = daily.get(d.isoformat())
        if v:
            n += v[0]
            amt += v[1]
            cost += v[2]
            tax += v[3]
        d += timedelta(days=1)
    row = {"sales": money_float(amt), "transactions": n}
    if with_profit:
        row["profit"] = money_float(amt - tax - cost)  # tax collected is not profit
    return row


def _chart_points(today: date, period: str) -> list[tuple[date, date, str]]:
    """The ranges the chart draws and their labels: 14 days, 6 weeks, or the last six months."""
    points = []
    if period == "daily":
        for i in range(13, -1, -1):
            d = today - timedelta(days=i)
            points.append((d, d, d.strftime("%b %d")))
    elif period == "weekly":
        for w in range(5, -1, -1):
            end_d = today - timedelta(days=w * 7)
            start_d = end_d - timedelta(days=6)
            points.append((start_d, end_d, f"{start_d.strftime('%b %d')}"))
    else:
        for m_start in month_starts(today):
            next_m = (m_start + timedelta(days=32)).replace(day=1)
            points.append((m_start, next_m - timedelta(days=1), m_start.strftime("%b %Y")))
    return points


def sales_chart(sales_q, today: date, period: str, with_profit: bool = True, db: Optional[Session] = None, branch_id: Optional[int] = None,
                cashier_id: Optional[int] = None) -> list:
    """Revenue/transactions buckets for the chart. Profit rows only for the owner view.
    One grouped query over the whole rendered range instead of a query per bucket.
    With db the shop-wide chart is net of refunds on the refund day (accounting.sale_effects); the per-cashier
    chart (cashier_id) is net of refunds per bucket like his KPI card; the per-shift chart (db=None) counts completed sales."""
    lo, hi = chart_window(today, period)
    daily = _chart_daily(sales_q, lo, hi, db, branch_id, cashier_id)
    chart_data = []
    for d0, d1, label in _chart_points(today, period):
        row = _chart_bucket(d0, d1, daily, cashier_id, db, with_profit)
        row["label"] = label
        chart_data.append(row)
    # keep the original key order: label first, then sales/transactions[/profit]
    return [{"label": r.pop("label"), **r} for r in chart_data]


def recent_transactions(sales_q, limit: int = 8) -> list:
    recent_sales = (
        sales_q.options(joinedload(Sale.cashier), joinedload(Sale.customer), joinedload(Sale.branch))
        .order_by(Sale.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "id": s.id,
            "invoice_number": s.invoice_number,
            "branch_name_en": s.branch.name_en if s.branch else "",
            "branch_name_ar": s.branch.name_ar if s.branch else "",
            "customer_name": s.customer.name_en if s.customer else "Walk-in",
            "customer_name_ar": s.customer.name_ar if s.customer else "عميل نقدي",
            "cashier_name": s.cashier.full_name_en if s.cashier else "",
            "total_amount": s.total_amount,
            "payment_method": s.payment_method,
            "status": s.status,
            "created_at": s.created_at.isoformat(),
        }
        for s in recent_sales
    ]


def own_shift_ids(db: Session, user: User, since: Optional[datetime] = None) -> list:
    """Shifts this person opened or worked in as a member. `since` bounds the scan to shifts
    opened at or after that time; a still-open shift always counts, however old it is."""
    def windowed(q):
        if since is not None:
            q = q.filter(or_(Shift.opened_at >= since, Shift.closed_at.is_(None)))
        return q
    opened = [r[0] for r in windowed(db.query(Shift.id).filter(Shift.opened_by == user.id)).all()]
    member_q = (db.query(ShiftMember.shift_id).join(Shift, Shift.id == ShiftMember.shift_id)
                .filter(ShiftMember.user_id == user.id))
    member = [r[0] for r in windowed(member_q).all()]
    return sorted(set(opened) | set(member))


def shift_results(db: Session, current_user: User, limit: int = 7) -> list:
    """Recent shifts the shift manager took part in, with their sales result.
    Cash drawer figures (expected/counted/difference) stay owner-only on purpose."""
    q = db.query(Shift).options(joinedload(Shift.opener)).order_by(Shift.opened_at.desc())
    q = q.filter(Shift.id.in_(own_shift_ids(db, current_user) or [0]))
    if current_user.branch_id:
        q = q.filter(Shift.branch_id == current_user.branch_id)
    out = []
    for s in q.limit(limit).all():
        end = s.closed_at or clock.now()
        cnt, total_amt = (
            db.query(func.count(Sale.id), func.coalesce(func.sum(Sale.total_amount), 0.0))
            .filter(Sale.status == "completed", drawer_condition(Sale, s, s.opened_at, end))
            .one()
        )
        # a partial return paid out of this drawer comes off its result (a whole refund already left the completed sales)
        returned = (
            db.query(func.coalesce(func.sum(SaleReturn.refund_amount), 0.0))
            .filter(drawer_condition(SaleReturn, s, s.opened_at, end)).scalar()
        )
        total_amt = D(str(total_amt)) - D(str(returned or 0))
        out.append(
            {
                "id": s.id,
                "status": s.status,
                "opened_at": s.opened_at.isoformat() if s.opened_at else None,
                "closed_at": s.closed_at.isoformat() if s.closed_at else None,
                "opened_by_en": s.opener.full_name_en if s.opener else "",
                "opened_by_ar": s.opener.full_name_ar if s.opener else "",
                "sales_total": money_float(D(str(total_amt))),
                "transactions": int(cnt or 0),
            }
        )
    return out


def my_sales_dashboard(db: Session, current_user: User, period: str) -> dict:
    """Own-sales dashboard for the counter roles: only what this employee sold, never profit or cost."""
    today = clock.today()
    today_start = datetime.combine(today, datetime.min.time())
    sales_q = db.query(Sale).filter(Sale.status == "completed", Sale.cashier_id == current_user.id)
    # net of refunds, like the owner view: a refund comes off the cashier who made the sale (accounting.cashier_effects)
    mine = cashier_effects(db, today_start, today_start + timedelta(days=1), None).get(
        current_user.id, {"total": 0, "count": 0})
    cnt, total_amt = max(int(mine["count"]), 0), mine["total"]
    return {
        "role_view": "sales",
        "kpis": {
            "total_sales_today": money_float(D(str(total_amt))),
            "transactions_today": int(cnt or 0),
        },
        "sales_chart": sales_chart(sales_q, today, period, with_profit=False, db=db, cashier_id=current_user.id),
        "recent_transactions": recent_transactions(sales_q),
    }


def my_shift_dashboard(db: Session, current_user: User, period: str) -> dict:
    """Shift manager dashboard: sales totals of his own shifts only. No profit, cost or stock figures."""
    today = clock.today()
    today_start = datetime.combine(today, datetime.min.time())
    # bound the shift scan to the chart window: without it every dashboard load builds one
    # OR condition per shift the manager ever touched (accounting chart window)
    chart_lo, _ = chart_window(today, period)
    shifts = db.query(Shift).filter(Shift.id.in_(own_shift_ids(db, current_user, since=chart_lo) or [0])).all()
    windows = [
        drawer_condition(Sale, s, s.opened_at, s.closed_at or clock.now())
        for s in shifts if s.opened_at
    ]
    sales_q = db.query(Sale).filter(Sale.status == "completed", or_(*windows) if windows else false())
    # net of refunds made inside his shifts today (accounting.sale_effects per shift window)
    cnt, total_amt, tomorrow = 0, D(0), today_start + timedelta(days=1)
    for s in shifts:
        lo, hi = max(s.opened_at, today_start), min((s.closed_at or clock.now()) + timedelta(microseconds=1), tomorrow)
        if s.opened_at and lo < hi:
            rows = sale_effects(db, lo, hi, s.branch_id)
            t = totals(rows)
            total_amt += t["sales_total"] - t["refund_total"]
            cnt += t["invoices"] - sum(r["count"] for r in rows if r["sign"] < 0 and r.get("whole"))
    cnt = max(cnt, 0)
    return {
        "role_view": "shift",
        "kpis": {
            "total_sales_today": money_float(D(str(total_amt))),
            "transactions_today": int(cnt or 0),
        },
        "sales_chart": sales_chart(sales_q, today, period, with_profit=False),
        "recent_transactions": recent_transactions(sales_q),
        "shift_results": shift_results(db, current_user),
    }


def _near_days(db: Session) -> int:
    row = db.query(SystemSetting).filter(SystemSetting.key == "near_expiry_days").first()
    try:
        return max(1, int(float(row.value))) if row and row.value not in (None, "") else 60
    except (ValueError, OverflowError):
        return 60


def _today_kpis(db, branch_id, today_start) -> dict:
    """Today's money net of refunds made today (accounting.sale_effects)."""
    # net of refunds made today (accounting.sale_effects)
    today_rows = sale_effects(db, today_start, today_start + timedelta(days=1), branch_id)
    today_t = totals(today_rows)
    total_sales_today = money_float(today_t["sales_total"] - today_t["refund_total"])
    total_profit_today = money_float(today_t["revenue"] - today_t["cogs"])
    transactions_today = max(0, today_t["invoices"] - sum(r["count"] for r in today_rows if r["sign"] < 0 and r.get("whole")))

    return {
        "total_sales_today": total_sales_today,
        "total_profit_today": total_profit_today,
        "transactions_today": transactions_today,
    }


def _sellable_batches(branch_id, today):
    """The batch condition behind every stock figure: active, not empty, not expired, and this branch when scoped."""
    return and_(
        MedicineBatch.status == "active",
        # an opened box leaves loose tablets with quantity 0: they are still sellable stock
        or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0),
        MedicineBatch.expiry_date > today,
        *([MedicineBatch.branch_id == branch_id] if branch_id else []),
    )


def _stock_units(db, sellable_cond, tpb, loose_boxes) -> int:
    """Whole units on the shelf: a batch's boxes plus its loose tablets, counted as a share of a box."""
    units, loose_share = (
        db.query(func.coalesce(func.sum(MedicineBatch.quantity), 0), func.coalesce(func.sum(loose_boxes), 0.0))
        .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
        .filter(Medicine.is_active == True, sellable_cond)
        .one()
    )
    # round before flooring: the per-row float division can sit one ulp under a whole box
    # (7 + 3 loose of 10 sums to 0.9999999999999999) and int() would drop the unit
    return int(D(units or 0) + D(round(float(loose_share or 0), 6)))


def _low_stock(db, branch_id, sellable_cond, tpb) -> tuple[int, list]:
    """How many medicines sit at or below their minimum, and the eight that are furthest under."""
    # the low-stock rule in whole tablets on both sides, like serialize_medicine: loose tablets count, and no
    # float division can flip a boundary
    avail_expr = func.coalesce(func.sum(MedicineBatch.quantity * tpb + MedicineBatch.loose_units), 0)
    low_q = (
        db.query(Medicine.id.label("med_id"), avail_expr.label("avail"))
        .outerjoin(MedicineBatch, and_(MedicineBatch.medicine_id == Medicine.id, sellable_cond))
        .filter(Medicine.is_active == True)
        # the bell's rule too (#188): a medicine with no batch rows is not low stock, or an imported catalogue
        # would read as "everything is below its minimum" on this card while the bell stays silent
        .filter(has_batch_rows_expr(db, branch_id))
        .group_by(Medicine.id, Medicine.min_stock)
        .having(avail_expr <= Medicine.min_stock * tpb)
    )
    low_stock_count = int(db.query(func.count()).select_from(low_q.subquery()).scalar() or 0)
    top_low_ids = [r.med_id for r in low_q.order_by((avail_expr * 1.0 / tpb).asc(), Medicine.id.asc()).limit(8).all()]
    return low_stock_count, top_low_ids


def _near_expiry_medicine_ids(db, sellable_cond, near_cutoff) -> list:
    """The six medicines whose next batch expires soonest."""
    return [
        r[0]
        for r in (
            db.query(MedicineBatch.medicine_id)
            .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
            .filter(Medicine.is_active == True, sellable_cond, MedicineBatch.expiry_date <= near_cutoff)
            .group_by(MedicineBatch.medicine_id)
            .order_by(func.min(MedicineBatch.expiry_date).asc(), MedicineBatch.medicine_id.asc())
            .limit(6)
            .all()
        )
    ]


def _stock_alerts(db, top_low_ids, near_med_ids, branch_id) -> tuple[list, list]:
    """The dashboard's two alert lists, each in the order its ids came back."""
    alert_ids = list(set(top_low_ids) | set(near_med_ids))
    if not alert_ids:
        return [], []
    meds_map = {
        m.id: m
        for m in db.query(Medicine)
        .options(selectinload(Medicine.batches).joinedload(MedicineBatch.branch))
        .filter(Medicine.id.in_(alert_ids))
        .all()
    }
    return ([serialize_medicine(meds_map[mid], branch_id) for mid in top_low_ids if mid in meds_map],
            [serialize_medicine(meds_map[mid], branch_id) for mid in near_med_ids if mid in meds_map])


def _batch_counts(db, branch_id, today, near_cutoff, loose_boxes) -> tuple[int, int, float]:
    """Expired batches, near-expiry batches, and what the stock on hand is worth at cost."""
    cnt_q = db.query(
        func.coalesce(func.sum(case((or_(MedicineBatch.expiry_date <= today, MedicineBatch.status == "expired"), 1), else_=0)), 0),
        func.coalesce(func.sum(case((and_(MedicineBatch.status == "active", MedicineBatch.expiry_date > today, MedicineBatch.expiry_date <= near_cutoff), 1), else_=0)), 0),
        func.coalesce(func.sum(case((and_(MedicineBatch.status == "active", MedicineBatch.expiry_date > today), (MedicineBatch.quantity + loose_boxes) * MedicineBatch.purchase_price), else_=0)), 0.0),
    ).select_from(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id).filter(
        or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0), Medicine.is_active == True  # noqa: E712  (a deleted medicine is not stock on hand)
    )
    if branch_id:
        cnt_q = cnt_q.filter(MedicineBatch.branch_id == branch_id)
    expired_batches_count, near_expiry_batches_count, inv_value = cnt_q.one()
    return int(expired_batches_count or 0), int(near_expiry_batches_count or 0), money_float(D(str(inv_value)))


def _stock_kpis(db, branch_id, today):
    """Stock, low-stock, expiry and inventory-value figures, plus the two alert lists the dashboard shows."""
    # SQL aggregates over active medicines & sellable batches instead of loading all Medicine ORM rows.
    total_medicines = int(db.query(func.count(Medicine.id)).filter(Medicine.is_active == True).scalar() or 0)
    sellable_cond = _sellable_batches(branch_id, today)
    # A batch's stock is its whole boxes PLUS loose tablets (same rule as serialize_medicine and the overview
    # valuation): loose tablets are a share of a box, tpb never below 1 on either factor.
    tpb = tablets_per_box_expr()  # the one pack-size expression, shared with the low-stock rule
    loose_boxes = MedicineBatch.loose_units * 1.0 / tpb
    total_stock_units = _stock_units(db, sellable_cond, tpb, loose_boxes)
    low_stock_count, top_low_ids = _low_stock(db, branch_id, sellable_cond, tpb)
    near_cutoff = today + timedelta(days=_near_days(db))  # the owner's near_expiry_days setting, like the alerts and reports
    near_med_ids = _near_expiry_medicine_ids(db, sellable_cond, near_cutoff)
    low_stock_alerts, near_expiry_alerts = _stock_alerts(db, top_low_ids, near_med_ids, branch_id)
    expired_batches_count, near_expiry_batches_count, inventory_value_cost = _batch_counts(
        db, branch_id, today, near_cutoff, loose_boxes)

    kpis = {
        "total_medicines": total_medicines,
        "total_stock_units": total_stock_units,
        "inventory_value_cost": inventory_value_cost,
        "low_stock_count": low_stock_count,
        "expired_batches_count": expired_batches_count,
        "near_expiry_batches_count": near_expiry_batches_count,
    }
    return kpis, low_stock_alerts, near_expiry_alerts


def _pending_orders(db, branch_id) -> int:
    """Purchase orders still waiting for stock."""
    po_q = db.query(PurchaseOrder).filter(PurchaseOrder.status.in_(["pending", "partial", "ordered"]))
    if branch_id:
        po_q = po_q.filter(PurchaseOrder.branch_id == branch_id)
    pending_orders = po_q.count()

    return po_q.count()


def _chart_and_best_sellers(db, sales_q, branch_id, today, period):
    """The period's sales chart and the medicines it shows, best first, at most seven."""
    chart_data = sales_chart(sales_q, today, period, db=db, branch_id=branch_id)

    # the medicines of the period the chart shows, the same figures as the reports page: net of refunds, and a
    # medicine sold by the tablet counts in tablets instead of adding tablets to boxes
    chart_lo, chart_hi = chart_window(today, period)
    leaders = sorted(medicine_rows(db, _Scope(branch_id, chart_lo, chart_hi)), key=lambda r: (-r["units_sold"], r["medicine_id"]))
    best_sellers = [
        {"medicine_id": r["medicine_id"], "name_en": r["name_en"], "name_ar": r["name_ar"],
         "units_sold": r["units_sold"], "unit": r["unit"], "revenue": r["revenue"]}
        for r in leaders if r["units_sold"] > 0
    ][:7]

    return chart_data, best_sellers


def _recent_sales(sales_q):
    """The last eight sales, with cashier, customer and branch loaded for the rows."""
    return (
        sales_q.options(joinedload(Sale.cashier), joinedload(Sale.customer), joinedload(Sale.branch))
        .order_by(Sale.created_at.desc())
        .limit(8)
        .all()
    )


def _notification_block(db, current_user):
    """The unread notification count and the five newest this user may see."""
    unread = visible_notifications(db, current_user).filter(Notification.is_read == False).count()
    recent = visible_notifications(db, current_user).order_by(Notification.created_at.desc()).limit(5).all()
    return unread, recent

def dashboard_data(branch_id, period, db, current_user):
    today = clock.today()
    today_start = datetime.combine(today, datetime.min.time())

    sales_q = db.query(Sale).filter(Sale.status == "completed")
    if branch_id:
        sales_q = sales_q.filter(Sale.branch_id == branch_id)

    today_kpis = _today_kpis(db, branch_id, today_start)
    stock_kpis, low_stock_alerts, near_expiry_alerts = _stock_kpis(db, branch_id, today)
    pending_orders = _pending_orders(db, branch_id)
    chart_data, best_sellers = _chart_and_best_sellers(db, sales_q, branch_id, today, period)
    recent_sales = _recent_sales(sales_q)
    unread_notifications, recent_alerts = _notification_block(db, current_user)
    kpis = {**today_kpis, **stock_kpis, "pending_orders": pending_orders,
            "unread_notifications": unread_notifications}
    return {
        "kpis": kpis,
        "sales_chart": chart_data,
        "best_sellers": best_sellers,
        "low_stock_alerts": low_stock_alerts,
        "near_expiry_alerts": near_expiry_alerts,
        "recent_transactions": [
            {
                "id": s.id,
                "invoice_number": s.invoice_number,
                "branch_name_en": s.branch.name_en if s.branch else "",
                "branch_name_ar": s.branch.name_ar if s.branch else "",
                "customer_name": s.customer.name_en if s.customer else "Walk-in",
                "customer_name_ar": s.customer.name_ar if s.customer else "عميل نقدي",
                "cashier_name": s.cashier.full_name_en if s.cashier else "",
                "total_amount": s.total_amount,
                "payment_method": s.payment_method,
                "status": s.status,
                "created_at": s.created_at.isoformat(),
            }
            for s in recent_sales
        ],
        "notifications": [
            {
                "id": n.id,
                "title_en": n.title_en,
                "title_ar": n.title_ar,
                "message_en": n.message_en,
                "message_ar": n.message_ar,
                "category": n.category,
                "severity": n.severity,
                "is_read": n.is_read,
                "created_at": n.created_at.isoformat(),
            }
            for n in recent_alerts
        ],
    }


def dashboard_summary(branch_id: Optional[int], period: str, db: Session, current_user: User):
    if current_user.role == "delivery":
        return {"role_view": "hours"}
    if branch_id is not None and (not 0 < branch_id < 2 ** 31 or db.get(Branch, branch_id) is None):  # an unknown branch (or an id past the integer column, a 500 on Postgres) is an error, not an all-zero branch
        raise ApiError(404, "branch_not_found", "الفرع غير موجود.")
    # Roles that work the counter get their own sales dashboard instead of the pharmacy-wide one.
    if current_user.role in ("pharmacist", "assistant", "cashier"):
        return my_sales_dashboard(db, current_user, period)
    if current_user.role == "shift_manager" and not can_see_profit(current_user):
        return my_shift_dashboard(db, current_user, period)
    data = dashboard_data(branch_id, period, db, current_user)
    data["role_view"] = {"admin": "owner", "shift_manager": "shift", "delivery": "hours"}.get(current_user.role, "stock")
    if current_user.role == "shift_manager":
        data["shift_results"] = shift_results(db, current_user)
    if not can_see_profit(current_user):
        # Only the owner sees profit, cost and stock value.
        for key in ("total_profit_today", "inventory_value_cost"):
            data["kpis"].pop(key, None)
        for row in data.get("sales_chart", []):
            row.pop("profit", None)
    return data

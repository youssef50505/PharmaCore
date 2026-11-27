import csv
import io
import math
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional
from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Request, Response, UploadFile
from sqlalchemy import and_, case, false, func, or_, update
from sqlalchemy.orm import Session, joinedload, selectinload

from ..concurrency import PRECONDITION_DETAIL, if_match_ok
from ..database import WRITE_LOCK, get_db
from ..models import (
    Branch,
    Customer,
    Driver,
    Medicine,
    MedicineBatch,
    MedicineImage,
    Notification,
    PurchaseOrder,
    Sale,
    SaleItem,
    SaleReturn,
    Shift,
    ShiftMember,
    StockMovement,
    Supplier,
    User,
)
from ..search import escape_like, normalize_query
from ..permissions import can_see_cost, can_see_profit, effective_roles, permissions_for
from ..schemas import MAX_MONEY, BatchCreate, LoginRequest, MedicineCreate, MedicineUpdate, SaleCreate
from ..schemas import ChangePasswordRequest
from ..sessions import device_id_of, login_session, shared_mode_on
from ..alerts import visible_notifications
from ..security import (
    DUMMY_PASSWORD_HASH,
    check_login_rate_limit,
    check_login_throttles,
    clear_login_throttles,
    login_keys,
    record_failed_logins,
    clear_failed_logins,
    create_access_token,
    get_current_user,
    in_own_branch,
    hash_password,
    needs_rehash,
    log_audit,
    record_failed_login,
    require_roles,
    verify_password,
)
from ..services import (
    medicine_etag,
    D,
    allocate_fefo_batches,
    allocate_fefo_tablets,
    deduct_tablets,
    restore_tablets,
    tablets_per_box,
    unit_size,
    atomic_deduct_batch,
    build_sale_receipt_pdf,
    get_settings_dict,
    money_float,
    money_round,
    next_sequence_number,
    sanitize_csv_cell,
    serialize_medicine,
    strip_medicine_cost,
)
from .. import clock

router = APIRouter()


# =========================
# 1. AUTHENTICATION
# =========================
FAILED_LOGIN_NOTE_WINDOW = timedelta(minutes=15)
FAILED_LOGIN_NOTE_CAP = 20  # per window, across all usernames, so spraying names cannot flood the bell


def _notify_failed_login(db: Session, uname: str) -> None:
    """One owner notification per username per window, and a global cap per window.
    Every failure is still written to the audit log; this only keeps the bell readable."""
    since = clock.now() - FAILED_LOGIN_NOTE_WINDOW
    base = db.query(Notification).filter(Notification.category == "security", Notification.created_at >= since,
                                         Notification.title_en == "Failed Login Attempt")
    msg = f"Failed authentication attempt for username '{uname}'."
    if base.filter(Notification.message_en == msg).first() is not None:
        return
    if base.count() >= FAILED_LOGIN_NOTE_CAP:
        return
    db.add(
        Notification(
            title_en="Failed Login Attempt",
            title_ar="محاولة تسجيل دخول فاشلة",
            message_en=msg,
            message_ar=f"فشلت محاولة تسجيل الدخول لاسم المستخدم '{uname}'.",
            category="security",
            severity="warning",
        )
    )



@router.post("/api/auth/login")
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    uname = payload.username.strip()
    rate_keys = login_keys(uname, request)
    check_login_throttles(rate_keys)

    user = db.query(User).filter(User.username == uname).first()
    # Verify against the dummy hash for unknown usernames, so both paths cost the same
    # work and response time cannot reveal whether a username exists.
    password_ok = verify_password(payload.password, user.password_hash if user else DUMMY_PASSWORD_HASH)
    if user is None or not password_ok:
        record_failed_logins(rate_keys)
        log_audit(
            db,
            action="LOGIN_FAILED",
            entity_type="user",
            details=f"Failed login attempt for username '{uname}'",
            username=uname,
            severity="warning",
            request=request,
        )
        _notify_failed_login(db, uname)
        db.commit()
        raise HTTPException(status_code=401, detail="Invalid username or password.")

    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is deactivated. Contact administrator.")

    clear_login_throttles(rate_keys)
    if needs_rehash(user.password_hash):
        # Upgrade an older, cheaper hash now that we hold the correct password.
        user.password_hash = hash_password(payload.password)
    user.last_login = clock.now()
    log_audit(
        db,
        action="LOGIN_SUCCESS",
        entity_type="user",
        entity_id=str(user.id),
        details=f"User {user.username} ({user.role}) logged in.",
        user=user,
        request=request,
    )
    sess = None
    with WRITE_LOCK:  # check-then-insert of the work session must be committed before the next login looks
        if shared_mode_on(db):
            sess = login_session(db, user, device_id_of(request), request=request)
        db.commit()

    token = create_access_token(user, sess.id if sess else None)
    return {
        "access_token": token,
        "token_type": "bearer",
        "session": ({"id": sess.id, "started_at": sess.started_at.isoformat(), "device_id": sess.device_id} if sess else None),
        "user": {
            "id": user.id,
            "username": user.username,
            "full_name_en": user.full_name_en,
            "full_name_ar": user.full_name_ar,
            "role": user.role,
            "branch_id": user.branch_id,
            "branch_name_en": user.branch.name_en if user.branch else "",
            "branch_name_ar": user.branch.name_ar if user.branch else "",
            "email": user.email,
            "permissions": permissions_for(user, get_settings_dict(db)),
        },
    }


@router.post("/api/auth/change-password")
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Any signed-in user changes his own password. Needs the current one."""
    key = f"pwchange:{current_user.id}"
    check_login_rate_limit(key)
    if not verify_password(payload.current_password, current_user.password_hash):
        record_failed_login(key)
        log_audit(db, "PASSWORD_CHANGE_FAILED", "user", str(current_user.id), "Wrong current password.", user=current_user, severity="warning", request=request)
        db.commit()
        raise HTTPException(status_code=400, detail="Current password is wrong.")
    if payload.new_password == payload.current_password:
        raise HTTPException(status_code=400, detail="The new password must be different.")
    clear_failed_logins(key)
    current_user.password_hash = hash_password(payload.new_password)
    current_user.token_version = int(current_user.token_version or 0) + 1  # end every earlier session
    log_audit(db, "PASSWORD_CHANGED", "user", str(current_user.id), f"{current_user.username} changed his password.", user=current_user, request=request)
    db.commit()
    return {"status": "changed"}


@router.get("/api/auth/me")
def get_me(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {
        "id": current_user.id,
        "username": current_user.username,
        "full_name_en": current_user.full_name_en,
        "full_name_ar": current_user.full_name_ar,
        "role": current_user.role,
        "branch_id": current_user.branch_id,
        "branch_name_en": current_user.branch.name_en if current_user.branch else "",
        "branch_name_ar": current_user.branch.name_ar if current_user.branch else "",
        "email": current_user.email,
        "permissions": permissions_for(current_user, get_settings_dict(db)),
    }


# =========================
# 2. DASHBOARD
# =========================
@router.get("/api/dashboard/summary")
def dashboard_summary(
    branch_id: Optional[int] = Query(default=None),
    period: str = Query(default="daily", pattern="^(daily|weekly|monthly)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Delivery gets an empty hours-view shell: the UI renders only his own attendance,
    # so the pharmacy-wide numbers, stock value and customer names never leave the server.
    if current_user.role == "delivery":
        return {"role_view": "hours"}
    # Roles that work the counter get their own sales dashboard instead of the pharmacy-wide one.
    if current_user.role in ("pharmacist", "assistant", "cashier"):
        return _my_sales_dashboard(db, current_user, period)
    if current_user.role == "shift_manager" and not can_see_profit(current_user):
        return _my_shift_dashboard(db, current_user, period)
    data = _dashboard_data(branch_id, period, db, current_user)
    data["role_view"] = {"admin": "owner", "shift_manager": "shift", "delivery": "hours"}.get(current_user.role, "stock")
    if current_user.role == "shift_manager":
        data["shift_results"] = _shift_results(db, current_user)
    if not can_see_profit(current_user):
        # Only the owner sees profit, cost and stock value.
        for key in ("total_profit_today", "inventory_value_cost"):
            data["kpis"].pop(key, None)
        for row in data.get("sales_chart", []):
            row.pop("profit", None)
    return data


def _sales_chart(sales_q, today: date, period: str, with_profit: bool = True) -> list:
    """Revenue/transactions buckets for the chart. Profit rows only for the owner view.
    One grouped query over the whole rendered range instead of a query per bucket."""
    if period == "daily":
        range_start = today - timedelta(days=13)
    elif period == "weekly":
        range_start = today - timedelta(days=41)
    else:
        range_start = (today.replace(day=1) - timedelta(days=150)).replace(day=1)
    lo = datetime.combine(range_start, datetime.min.time())
    hi = datetime.combine(today + timedelta(days=1), datetime.min.time())
    rows = (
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

    def bucket(d0: date, d1: date):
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

    chart_data = []
    if period == "daily":
        for i in range(13, -1, -1):
            d = today - timedelta(days=i)
            row = bucket(d, d)
            row["label"] = d.strftime("%b %d")
            chart_data.append(row)
    elif period == "weekly":
        for w in range(5, -1, -1):
            end_d = today - timedelta(days=w * 7)
            start_d = end_d - timedelta(days=6)
            row = bucket(start_d, end_d)
            row["label"] = f"{start_d.strftime('%b %d')}"
            chart_data.append(row)
    else:
        for m_offset in range(5, -1, -1):
            ref = today.replace(day=1) - timedelta(days=m_offset * 30)
            m_start = ref.replace(day=1)
            next_m = (m_start + timedelta(days=32)).replace(day=1)
            row = bucket(m_start, next_m - timedelta(days=1))
            row["label"] = m_start.strftime("%b %Y")
            chart_data.append(row)
    # keep the original key order: label first, then sales/transactions[/profit]
    return [{"label": r.pop("label"), **r} for r in chart_data]


def _recent_transactions(sales_q, limit: int = 8) -> list:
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


def _own_shift_ids(db: Session, user: User) -> list:
    """Shifts this person opened or worked in as a member."""
    opened = [r[0] for r in db.query(Shift.id).filter(Shift.opened_by == user.id).all()]
    member = [r[0] for r in db.query(ShiftMember.shift_id).filter(ShiftMember.user_id == user.id).all()]
    return sorted(set(opened) | set(member))


def _shift_results(db: Session, current_user: User, limit: int = 7) -> list:
    """Recent shifts the shift manager took part in, with their sales result.
    Cash drawer figures (expected/counted/difference) stay owner-only on purpose."""
    q = db.query(Shift).options(joinedload(Shift.opener)).order_by(Shift.opened_at.desc())
    q = q.filter(Shift.id.in_(_own_shift_ids(db, current_user) or [0]))
    if current_user.branch_id:
        q = q.filter(Shift.branch_id == current_user.branch_id)
    out = []
    for s in q.limit(limit).all():
        end = s.closed_at or clock.now()
        sales = (
            db.query(Sale)
            .filter(
                Sale.status == "completed",
                Sale.branch_id == s.branch_id,
                Sale.created_at >= s.opened_at,
                Sale.created_at <= end,
            )
            .all()
        )
        out.append(
            {
                "id": s.id,
                "status": s.status,
                "opened_at": s.opened_at.isoformat() if s.opened_at else None,
                "closed_at": s.closed_at.isoformat() if s.closed_at else None,
                "opened_by_en": s.opener.full_name_en if s.opener else "",
                "opened_by_ar": s.opener.full_name_ar if s.opener else "",
                "sales_total": money_float(sum((D(x.total_amount) for x in sales), Decimal("0"))),
                "transactions": len(sales),
            }
        )
    return out


def _my_sales_dashboard(db: Session, current_user: User, period: str) -> dict:
    """Own-sales dashboard for the counter roles: only what this employee sold, never profit or cost."""
    today = clock.today()
    today_start = datetime.combine(today, datetime.min.time())
    sales_q = db.query(Sale).filter(Sale.status == "completed", Sale.cashier_id == current_user.id)
    today_sales = sales_q.filter(Sale.created_at >= today_start).all()
    return {
        "role_view": "sales",
        "kpis": {
            "total_sales_today": money_float(sum((D(s.total_amount) for s in today_sales), Decimal("0"))),
            "transactions_today": len(today_sales),
        },
        "sales_chart": _sales_chart(sales_q, today, period, with_profit=False),
        "recent_transactions": _recent_transactions(sales_q),
    }


def _my_shift_dashboard(db: Session, current_user: User, period: str) -> dict:
    """Shift manager dashboard: sales totals of his own shifts only. No profit, cost or stock figures."""
    today = clock.today()
    today_start = datetime.combine(today, datetime.min.time())
    shifts = db.query(Shift).filter(Shift.id.in_(_own_shift_ids(db, current_user) or [0])).all()
    windows = [
        and_(Sale.branch_id == s.branch_id, Sale.created_at >= s.opened_at, Sale.created_at <= (s.closed_at or clock.now()))
        for s in shifts if s.opened_at
    ]
    sales_q = db.query(Sale).filter(Sale.status == "completed", or_(*windows) if windows else false())
    today_sales = sales_q.filter(Sale.created_at >= today_start).all()
    return {
        "role_view": "shift",
        "kpis": {
            "total_sales_today": money_float(sum((D(s.total_amount) for s in today_sales), Decimal("0"))),
            "transactions_today": len(today_sales),
        },
        "sales_chart": _sales_chart(sales_q, today, period, with_profit=False),
        "recent_transactions": _recent_transactions(sales_q),
        "shift_results": _shift_results(db, current_user),
    }


def _dashboard_data(branch_id, period, db, current_user):
    today = clock.today()
    today_start = datetime.combine(today, datetime.min.time())

    sales_q = db.query(Sale).filter(Sale.status == "completed")
    if branch_id:
        sales_q = sales_q.filter(Sale.branch_id == branch_id)

    today_sales = sales_q.filter(Sale.created_at >= today_start).all()
    total_sales_today = money_float(sum((D(s.total_amount) for s in today_sales), Decimal("0")))
    total_profit_today = money_float(sum((D(s.total_amount) - D(s.tax_amount) - D(s.total_cost) for s in today_sales), Decimal("0")))
    transactions_today = len(today_sales)

    # One grouped pass over batches per medicine instead of joinedloading every batch row.
    sellable = and_(MedicineBatch.status == "active", MedicineBatch.quantity > 0, MedicineBatch.expiry_date > today)
    bq = db.query(
        MedicineBatch.medicine_id,
        func.coalesce(func.sum(case((sellable, MedicineBatch.quantity), else_=0)), 0).label("avail"),
        func.min(case((sellable, MedicineBatch.expiry_date), else_=None)).label("nearest"),
    )
    if branch_id:
        bq = bq.filter(MedicineBatch.branch_id == branch_id)
    bstats = {r.medicine_id: r for r in bq.group_by(MedicineBatch.medicine_id).all()}

    meds = db.query(Medicine).filter(Medicine.is_active == True).all()
    total_medicines = len(meds)
    total_stock_units = 0
    low_stock_items = []
    near_expiry_items = []
    for m in meds:
        st = bstats.get(m.id)
        avail = int(st.avail) if st else 0
        days_to = (st.nearest - today).days if st and st.nearest else None
        total_stock_units += avail
        if avail <= m.min_stock:
            low_stock_items.append(m)
        if days_to is not None and days_to <= 60:
            near_expiry_items.append(m)

    cnt_q = db.query(
        func.coalesce(func.sum(case((or_(MedicineBatch.expiry_date <= today, MedicineBatch.status == "expired"), 1), else_=0)), 0),
        func.coalesce(func.sum(case((and_(MedicineBatch.status == "active", MedicineBatch.expiry_date > today, MedicineBatch.expiry_date <= today + timedelta(days=60)), 1), else_=0)), 0),
        func.coalesce(func.sum(case((and_(MedicineBatch.status == "active", MedicineBatch.expiry_date > today), MedicineBatch.quantity * MedicineBatch.purchase_price), else_=0)), 0.0),
    ).filter(MedicineBatch.quantity > 0)
    if branch_id:
        cnt_q = cnt_q.filter(MedicineBatch.branch_id == branch_id)
    expired_batches_count, near_expiry_batches_count, inv_value = cnt_q.one()
    inventory_value_cost = money_float(D(str(inv_value)))

    po_q = db.query(PurchaseOrder).filter(PurchaseOrder.status.in_(["pending", "partial", "ordered"]))
    if branch_id:
        po_q = po_q.filter(PurchaseOrder.branch_id == branch_id)
    pending_orders = po_q.count()

    chart_data = _sales_chart(sales_q, today, period)

    best_q = (
        db.query(
            SaleItem.medicine_id,
            SaleItem.medicine_name_en,
            SaleItem.medicine_name_ar,
            func.sum(SaleItem.quantity).label("units_sold"),
            func.sum(SaleItem.line_total).label("revenue"),
        )
        .join(Sale, Sale.id == SaleItem.sale_id)
        .filter(Sale.status == "completed")
    )
    if branch_id:
        best_q = best_q.filter(Sale.branch_id == branch_id)
    best_sellers = [
        {
            "medicine_id": r.medicine_id,
            "name_en": r.medicine_name_en,
            "name_ar": r.medicine_name_ar,
            "units_sold": int(r.units_sold or 0),
            "revenue": money_float(D(r.revenue or 0)),
        }
        for r in best_q.group_by(SaleItem.medicine_id, SaleItem.medicine_name_en, SaleItem.medicine_name_ar)
        .order_by(func.sum(SaleItem.quantity).desc())
        .limit(7)
        .all()
    ]

    recent_sales = (
        sales_q.options(joinedload(Sale.cashier), joinedload(Sale.customer), joinedload(Sale.branch))
        .order_by(Sale.created_at.desc())
        .limit(8)
        .all()
    )

    unread_notifications = visible_notifications(db, current_user).filter(Notification.is_read == False).count()
    recent_alerts = visible_notifications(db, current_user).order_by(Notification.created_at.desc()).limit(5).all()

    return {
        "kpis": {
            "total_sales_today": total_sales_today,
            "total_profit_today": total_profit_today,
            "transactions_today": transactions_today,
            "total_medicines": total_medicines,
            "total_stock_units": total_stock_units,
            "inventory_value_cost": inventory_value_cost,
            "low_stock_count": len(low_stock_items),
            "expired_batches_count": expired_batches_count,
            "near_expiry_batches_count": near_expiry_batches_count,
            "pending_orders": pending_orders,
            "unread_notifications": unread_notifications,
        },
        "sales_chart": chart_data,
        "best_sellers": best_sellers,
        "low_stock_alerts": [serialize_medicine(m, branch_id) for m in low_stock_items[:6]],
        "near_expiry_alerts": [serialize_medicine(m, branch_id) for m in near_expiry_items[:6]],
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


# =========================
# 3. MEDICINE MANAGEMENT
# =========================
MEDICINES_DEFAULT_LIMIT = 100
MEDICINES_MAX_LIMIT = 500


def _for_viewer(user: User, items: list) -> list:
    """Serialized medicines as this user may see them: no cost for assistants and cashiers."""
    return items if can_see_cost(user) else [strip_medicine_cost(i) for i in items]


@router.get("/api/medicines")
def list_medicines(
    response: Response,
    search: str = Query(default=""),
    category: str = Query(default=""),
    dosage_form: str = Query(default=""),
    branch_id: Optional[int] = Query(default=None),
    include_inactive: bool = Query(default=False),
    low_stock_only: bool = Query(default=False),
    limit: int = Query(default=MEDICINES_DEFAULT_LIMIT, ge=1, le=MEDICINES_MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """One page of the catalogue, ordered by name then id (stable, so pages never overlap).

    The body stays a plain list. `X-Total-Count` is the number of matches over all pages.
    Search treats % and _ literally and reads Arabic-Indic digits as ASCII digits.
    """
    q = db.query(Medicine)
    if not include_inactive:
        q = q.filter(Medicine.is_active == True)
    term = normalize_query(search)
    if term:
        like = f"%{escape_like(term)}%"
        q = q.filter(
            or_(
                Medicine.name_en.ilike(like, escape="\\"),
                Medicine.name_ar.ilike(like, escape="\\"),
                Medicine.brand_name.ilike(like, escape="\\"),
                Medicine.active_ingredient.ilike(like, escape="\\"),
                Medicine.barcode.ilike(like, escape="\\"),
            )
        )
    if category:
        q = q.filter(Medicine.category == category)
    if dosage_form:
        q = q.filter(Medicine.dosage_form == dosage_form)

    load_batches = selectinload(Medicine.batches).joinedload(MedicineBatch.branch)
    ordered = q.order_by(Medicine.name_en.asc(), Medicine.id.asc())
    if low_stock_only:
        # "low" depends on the batches, so it is decided after loading: filter first, then page.
        items = [serialize_medicine(m, branch_id) for m in ordered.options(load_batches).all()]
        items = [i for i in items if i["is_low_stock"]]
        response.headers["X-Total-Count"] = str(len(items))
        return _for_viewer(current_user, items[offset:offset + limit])

    response.headers["X-Total-Count"] = str(q.order_by(None).count())
    rows = ordered.options(load_batches).limit(limit).offset(offset).all()
    return _for_viewer(current_user, [serialize_medicine(m, branch_id) for m in rows])


MAX_IMAGE_BYTES = 100 * 1024
MAX_CSV_IMPORT_BYTES = 5 * 1024 * 1024


@router.get("/api/medicines/{medicine_id}/image")
def get_medicine_image(medicine_id: int, db: Session = Depends(get_db)):
    """Public on purpose: <img> tags cannot send the login token. Box photos are not sensitive."""
    row = db.query(MedicineImage).filter(MedicineImage.medicine_id == medicine_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="No image.")
    import base64
    header, _, b64 = row.data_url.partition(",")
    mime = header.split(";")[0].replace("data:", "") or "image/jpeg"
    return Response(content=base64.b64decode(b64), media_type=mime, headers={"Cache-Control": "public, max-age=86400"})


@router.put("/api/medicines/{medicine_id}/image")
def set_medicine_image(
    medicine_id: int,
    payload: dict,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    import base64
    med = db.query(Medicine).filter(Medicine.id == medicine_id).first()
    if not med:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    data_url = str(payload.get("data_url") or "")
    if not data_url.startswith(("data:image/jpeg;base64,", "data:image/png;base64,", "data:image/webp;base64,")):
        raise HTTPException(status_code=400, detail="Image must be JPEG, PNG or WebP.")
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1], validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid image data.")
    if len(raw) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=400, detail="Image is larger than 100 KB after resizing.")
    row = db.query(MedicineImage).filter(MedicineImage.medicine_id == medicine_id).first()
    if row:
        row.data_url = data_url
    else:
        db.add(MedicineImage(medicine_id=medicine_id, data_url=data_url))
    med.image_url = f"/api/medicines/{medicine_id}/image?v={int(clock.now().timestamp())}"
    log_audit(db, "MEDICINE_IMAGE_SET", "medicine", str(medicine_id), "Box photo updated", user=current_user)
    db.commit()
    return {"image_url": med.image_url}


@router.delete("/api/medicines/{medicine_id}/image")
def delete_medicine_image(
    medicine_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    med = db.query(Medicine).filter(Medicine.id == medicine_id).first()
    if not med:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    db.query(MedicineImage).filter(MedicineImage.medicine_id == medicine_id).delete()
    med.image_url = ""
    log_audit(db, "MEDICINE_IMAGE_REMOVED", "medicine", str(medicine_id), "Box photo removed", user=current_user)
    db.commit()
    return {"image_url": ""}


@router.get("/api/medicines/barcode/{barcode}")
def lookup_medicine_by_barcode(
    barcode: str,
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    med = (
        db.query(Medicine)
        .options(joinedload(Medicine.batches).joinedload(MedicineBatch.branch))
        .filter(Medicine.barcode == barcode.strip())
        .first()
    )
    if not med:
        raise HTTPException(status_code=404, detail="No medicine found matching this barcode.")
    return _for_viewer(current_user, [serialize_medicine(med, branch_id)])[0]


def _csv_cost_columns(show_cost: bool, row: list) -> list:
    """The catalog CSV has the purchase price in column 11 (index 10); viewers without cost get no such column."""
    return row if show_cost else row[:10] + row[11:]


@router.get("/api/medicines/export/csv")
def export_medicines_csv(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    meds = db.query(Medicine).options(joinedload(Medicine.batches)).order_by(Medicine.id.asc()).all()
    buf = io.StringIO()
    writer = csv.writer(buf)
    show_cost = can_see_cost(current_user)
    writer.writerow(
        _csv_cost_columns(show_cost, [
            "barcode",
            "name_en",
            "name_ar",
            "brand_name",
            "active_ingredient",
            "category",
            "manufacturer",
            "dosage_form",
            "strength",
            "package_size",
            "purchase_price",
            "selling_price",
            "min_stock",
            "requires_prescription",
            "storage_requirements",
        ])
    )
    for m in meds:
        writer.writerow(
            _csv_cost_columns(show_cost, [
                sanitize_csv_cell(m.barcode),
                sanitize_csv_cell(m.name_en),
                sanitize_csv_cell(m.name_ar),
                sanitize_csv_cell(m.brand_name),
                sanitize_csv_cell(m.active_ingredient),
                sanitize_csv_cell(m.category),
                sanitize_csv_cell(m.manufacturer),
                sanitize_csv_cell(m.dosage_form),
                sanitize_csv_cell(m.strength),
                sanitize_csv_cell(m.package_size),
                m.purchase_price,
                m.selling_price,
                m.min_stock,
                m.requires_prescription,
                sanitize_csv_cell(m.storage_requirements),
            ])
        )
    return Response(
        content=buf.getvalue().encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=medicines_catalog.csv"},
    )


@router.post("/api/medicines/import/csv")
async def import_medicines_csv(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    # Stream the upload with a hard cap so an oversized file is never held in memory in full.
    chunks: list[bytes] = []
    size = 0
    while True:
        chunk = await file.read(256 * 1024)
        if not chunk:
            break
        size += len(chunk)
        if size > MAX_CSV_IMPORT_BYTES:
            raise HTTPException(status_code=400, detail="CSV file exceeds 5 MB limit.")
        chunks.append(chunk)
    try:
        raw = b"".join(chunks).decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="CSV must be UTF-8 encoded.")

    rows = list(csv.DictReader(io.StringIO(raw)))
    # One batched lookup for every barcode in the file instead of one query per row.
    wanted = {(r.get("barcode") or "").strip() for r in rows} - {""}
    known: dict[str, Medicine] = {}
    wanted_list = list(wanted)
    for k in range(0, len(wanted_list), 500):
        for m in db.query(Medicine).filter(Medicine.barcode.in_(wanted_list[k:k + 500])).all():
            known[m.barcode] = m
    seen_rows: dict[str, int] = {}
    created = 0
    updated = 0
    for idx, row in enumerate(rows, start=2):
        barcode = (row.get("barcode") or "").strip()
        name_en = (row.get("name_en") or "").strip()
        if not barcode or not name_en:
            continue
        if barcode in seen_rows:
            raise HTTPException(status_code=400, detail=f"Duplicate barcode {barcode} in CSV rows {seen_rows[barcode]} and {idx}.")
        seen_rows[barcode] = idx
        try:
            p_price = float(row.get("purchase_price") or 0)
            s_price = float(row.get("selling_price") or 0)
            m_stock = int(row.get("min_stock") or 15)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid numeric value in CSV row {idx}.")
        if not (math.isfinite(p_price) and math.isfinite(s_price)):
            raise HTTPException(status_code=400, detail=f"Invalid numeric value in CSV row {idx}.")
        if p_price < 0 or s_price < 0 or m_stock < 0:
            raise HTTPException(status_code=400, detail=f"Negative price or stock not allowed in CSV row {idx}.")
        if p_price > MAX_MONEY or s_price > MAX_MONEY:
            raise HTTPException(status_code=400, detail=f"Price is too large in CSV row {idx}.")

        existing = known.get(barcode)
        if existing:
            existing.name_en = name_en
            existing.name_ar = (row.get("name_ar") or existing.name_ar).strip()
            existing.active_ingredient = (row.get("active_ingredient") or existing.active_ingredient).strip()
            existing.purchase_price = p_price
            existing.selling_price = s_price
            updated += 1
        else:
            db.add(
                Medicine(
                    barcode=barcode,
                    name_en=name_en,
                    name_ar=(row.get("name_ar") or name_en).strip(),
                    brand_name=(row.get("brand_name") or "").strip(),
                    active_ingredient=(row.get("active_ingredient") or "").strip(),
                    category=(row.get("category") or "General").strip(),
                    manufacturer=(row.get("manufacturer") or "").strip(),
                    dosage_form=(row.get("dosage_form") or "Tablet").strip(),
                    strength=(row.get("strength") or "").strip(),
                    package_size=(row.get("package_size") or "").strip(),
                    purchase_price=p_price,
                    selling_price=s_price,
                    min_stock=m_stock,
                    requires_prescription=str(row.get("requires_prescription", "")).lower() in ("true", "1", "yes"),
                    storage_requirements=(row.get("storage_requirements") or "Room temp (<25°C)").strip(),
                )
            )
            created += 1
    log_audit(db, "MEDICINES_IMPORTED", "medicine", details=f"CSV import: {created} created, {updated} updated.", user=current_user)
    db.commit()
    return {"created": created, "updated": updated}


@router.post("/api/medicines")
def create_medicine(
    payload: MedicineCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    if db.query(Medicine).filter(Medicine.barcode == payload.barcode.strip()).first():
        raise HTTPException(status_code=400, detail="A medicine with this barcode already exists.")
    if payload.manufacture_date and payload.expiry_date and payload.expiry_date <= payload.manufacture_date:
        raise HTTPException(status_code=400, detail="Expiry date must be after manufacture date.")

    med = Medicine(
        name_en=payload.name_en.strip(),
        name_ar=payload.name_ar.strip(),
        brand_name=payload.brand_name.strip(),
        active_ingredient=payload.active_ingredient.strip(),
        barcode=payload.barcode.strip(),
        category=payload.category.strip(),
        manufacturer=payload.manufacturer.strip(),
        dosage_form=payload.dosage_form.strip(),
        strength=payload.strength.strip(),
        package_size=payload.package_size.strip(),
        purchase_price=money_float(D(payload.purchase_price)),
        selling_price=money_float(D(payload.selling_price)),
        min_stock=payload.min_stock,
        storage_requirements=payload.storage_requirements.strip(),
        image_url=payload.image_url.strip(),
        requires_prescription=payload.requires_prescription,
        strips_per_box=payload.strips_per_box,
        tablets_per_strip=payload.tablets_per_strip,
    )
    db.add(med)
    db.flush()

    if payload.initial_quantity > 0:
        branch_id = payload.branch_id or current_user.branch_id
        if not branch_id:
            main_b = db.query(Branch).first()
            branch_id = main_b.id if main_b else 1
        exp = payload.expiry_date or (clock.today() + timedelta(days=365))
        batch_status = "expired" if exp <= clock.today() else "active"
        batch = MedicineBatch(
            medicine_id=med.id,
            branch_id=branch_id,
            batch_number=payload.batch_number or f"B{clock.now().strftime('%y%m%d')}-{med.id}",
            manufacture_date=payload.manufacture_date or clock.today(),
            expiry_date=exp,
            quantity=payload.initial_quantity,
            initial_quantity=payload.initial_quantity,
            purchase_price=med.purchase_price,
            selling_price=med.selling_price,
            status=batch_status,
        )
        db.add(batch)
        db.flush()
        db.add(
            StockMovement(
                medicine_id=med.id,
                batch_id=batch.id,
                branch_id=branch_id,
                movement_type="adjustment_in",
                quantity_change=payload.initial_quantity,
                unit_cost=med.purchase_price,
                reason="Initial stock on medicine creation",
                user_id=current_user.id,
            )
        )

    log_audit(db, "MEDICINE_CREATED", "medicine", str(med.id), f"Added {med.name_en} ({med.barcode})", user=current_user)
    db.commit()
    db.refresh(med)
    return serialize_medicine(med)


@router.put("/api/medicines/{medicine_id}")
def update_medicine(
    medicine_id: int,
    payload: MedicineUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
    if_match: Optional[str] = Header(default=None),
):
    with WRITE_LOCK:  # tag check and write are one step (row lock on PostgreSQL, process lock on SQLite)
        return _update_medicine_locked(medicine_id, payload, db, current_user, if_match)


def _update_medicine_locked(medicine_id, payload, db, current_user, if_match):
    med = db.query(Medicine).filter(Medicine.id == medicine_id).with_for_update().first()
    if not med:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    if not if_match_ok(if_match, medicine_etag(med)):
        raise HTTPException(status_code=412, detail=PRECONDITION_DETAIL)

    update_data = payload.model_dump(exclude_unset=True)
    if "barcode" in update_data:
        existing = db.query(Medicine).filter(Medicine.barcode == update_data["barcode"], Medicine.id != medicine_id).first()
        if existing:
            raise HTTPException(status_code=400, detail="Another medicine already uses this barcode.")
    price_changes = [
        f"{f}: {getattr(med, f, None)} -> {update_data[f]}"
        for f in ("selling_price", "purchase_price")
        if f in update_data and D(getattr(med, f, None)) != money_round(D(update_data[f]))
    ]
    for k, v in update_data.items():
        setattr(med, k, money_float(D(v)) if k in ("purchase_price", "selling_price") else v)
    if price_changes:
        log_audit(db, "MEDICINE_PRICE_CHANGED", "medicine", str(med.id), f"{med.name_en}: " + "; ".join(price_changes), user=current_user, severity="warning")

    log_audit(db, "MEDICINE_UPDATED", "medicine", str(med.id), f"Updated fields: {', '.join(update_data.keys())}", user=current_user)
    db.commit()
    db.refresh(med)
    return serialize_medicine(med)


@router.delete("/api/medicines/{medicine_id}")
def deactivate_medicine(
    medicine_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "inventory_manager"])),
    if_match: Optional[str] = Header(default=None),
):
    with WRITE_LOCK:
        med = db.query(Medicine).filter(Medicine.id == medicine_id).with_for_update().first()
        if not med:
            raise HTTPException(status_code=404, detail="Medicine not found.")
        if not if_match_ok(if_match, medicine_etag(med)):
            raise HTTPException(status_code=412, detail=PRECONDITION_DETAIL)
        med.is_active = False
        log_audit(db, "MEDICINE_DEACTIVATED", "medicine", str(med.id), f"Deactivated {med.name_en}", user=current_user)
        db.commit()
    return {"status": "deactivated", "id": medicine_id}


@router.post("/api/medicines/batches")
def add_medicine_batch(
    payload: BatchCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    med = db.query(Medicine).filter(Medicine.id == payload.medicine_id).first()
    if not med:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    if payload.manufacture_date and payload.expiry_date <= payload.manufacture_date:
        raise HTTPException(status_code=400, detail="Expiry date must be after manufacture date.")
    if not db.query(Branch.id).filter(Branch.id == payload.branch_id).first():
        raise HTTPException(status_code=404, detail="Branch not found.")
    if payload.supplier_id is not None and not db.query(Supplier.id).filter(Supplier.id == payload.supplier_id).first():
        raise HTTPException(status_code=404, detail="Supplier not found.")
    if db.query(MedicineBatch.id).filter(
        MedicineBatch.medicine_id == payload.medicine_id,
        MedicineBatch.branch_id == payload.branch_id,
        MedicineBatch.batch_number == payload.batch_number,
        MedicineBatch.status == "active",
    ).first():
        raise HTTPException(status_code=400, detail=f"Batch '{payload.batch_number}' already exists for this medicine at this branch.")
    batch = MedicineBatch(
        medicine_id=payload.medicine_id,
        branch_id=payload.branch_id,
        supplier_id=payload.supplier_id,
        batch_number=payload.batch_number,
        manufacture_date=payload.manufacture_date,
        expiry_date=payload.expiry_date,
        quantity=payload.quantity,
        initial_quantity=payload.quantity,
        purchase_price=money_float(D(payload.purchase_price)),
        selling_price=money_float(D(payload.selling_price)) if payload.selling_price is not None else med.selling_price,
        status="expired" if payload.expiry_date <= clock.today() else "active",
    )
    db.add(batch)
    db.flush()
    db.add(
        StockMovement(
            medicine_id=med.id,
            batch_id=batch.id,
            branch_id=payload.branch_id,
            movement_type="purchase",
            quantity_change=payload.quantity,
            unit_cost=batch.purchase_price,
            reason=f"New batch {batch.batch_number} added",
            user_id=current_user.id,
        )
    )
    log_audit(db, "BATCH_ADDED", "batch", str(batch.id), f"Batch {batch.batch_number} (+{payload.quantity}) for {med.name_en}", user=current_user)
    db.commit()
    return {"id": batch.id, "batch_number": batch.batch_number, "quantity": batch.quantity}


@router.get("/api/medicines/{medicine_id}/history")
def medicine_history(
    medicine_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    movements = (
        db.query(StockMovement)
        .options(joinedload(StockMovement.branch), joinedload(StockMovement.user), joinedload(StockMovement.batch))
        .filter(StockMovement.medicine_id == medicine_id)
        .order_by(StockMovement.created_at.desc())
        .limit(50)
        .all()
    )
    return [
        {
            "id": mv.id,
            "movement_type": mv.movement_type,
            "quantity_change": mv.quantity_change,
            **({"unit_cost": mv.unit_cost} if can_see_cost(current_user) else {}),
            "batch_number": mv.batch.batch_number if mv.batch else "",
            "branch_name_en": mv.branch.name_en if mv.branch else "",
            "reason": mv.reason,
            "user_name": mv.user.full_name_en if mv.user else "System",
            "created_at": mv.created_at.isoformat(),
        }
        for mv in movements
    ]


# =========================
# 4. POINT OF SALE (POS)
# =========================
SALE_PAYMENT_METHODS = ("cash", "card", "instapay", "wallet", "credit")


@router.post("/api/sales")
def create_sale(
    payload: SaleCreate,
    idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not payload.items:
        raise HTTPException(status_code=400, detail="Cart cannot be empty.")
    if payload.payment_method not in SALE_PAYMENT_METHODS:
        raise HTTPException(status_code=400, detail="Payment method must be cash, card, instapay, wallet or credit.")
    if payload.payment_method == "credit" and not payload.customer_id:
        # an unpaid credit sale is booked as the customer's debt; with no customer the money is simply lost
        raise HTTPException(status_code=400, detail="A credit sale needs a registered customer.")

    idem_key = (idempotency_key_header or payload.idempotency_key or "").strip() or None

    with WRITE_LOCK:
        # Idempotency check (safe retry after network drop)
        if idem_key:
            existing_sale = (
                db.query(Sale)
                .options(
                    joinedload(Sale.items),
                    joinedload(Sale.branch),
                    joinedload(Sale.customer),
                    joinedload(Sale.cashier),
                )
                .filter(Sale.idempotency_key == idem_key)
                .first()
            )
            if existing_sale:
                return _serialize_sale(existing_sale)

        branch = db.query(Branch).filter(Branch.id == payload.branch_id, Branch.is_active == True).first()
        if not branch:
            raise HTTPException(status_code=400, detail="Invalid or inactive branch.")

        settings = get_settings_dict(db)
        pricing_policy = settings.get("pricing_policy", "default_price")

        gross_subtotal = Decimal("0")
        total_item_discounts = Decimal("0")
        net_subtotal = Decimal("0")
        total_cost = Decimal("0")
        prepared_allocations = []

        # A medicine may appear once per unit (e.g. boxes and strips together). Stock is checked pooled, in tablets.
        seen_pairs = set()
        need_tablets: dict = {}
        for item in payload.items:
            pair = (item.medicine_id, (item.unit or "box").lower())
            if pair in seen_pairs:
                raise HTTPException(status_code=400, detail="Each medicine can appear once per unit on the invoice. Add the quantities together.")
            seen_pairs.add(pair)
        for item in payload.items:
            med_chk = db.query(Medicine).filter(Medicine.id == item.medicine_id, Medicine.is_active == True).first()
            if not med_chk:
                raise HTTPException(status_code=404, detail=f"Medicine #{item.medicine_id} not found.")
            u_chk = (item.unit or "box").lower()
            try:
                size_chk = tablets_per_box(med_chk) if u_chk == "box" else unit_size(med_chk, u_chk)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"{med_chk.name_en}: {exc}")
            need_tablets[med_chk.id] = need_tablets.get(med_chk.id, 0) + item.quantity * size_chk
        for mid_chk, need_chk in need_tablets.items():
            med_chk = db.query(Medicine).filter(Medicine.id == mid_chk).first()
            have_chk = serialize_medicine(med_chk, payload.branch_id)["available_tablets"]
            if need_chk > have_chk:
                raise HTTPException(status_code=400, detail=f"{med_chk.name_en}: only {have_chk} tablets in stock for this invoice (boxes + strips + tablets together).")
        for item in payload.items:
            med = db.query(Medicine).filter(Medicine.id == item.medicine_id, Medicine.is_active == True).first()
            if not med:
                raise HTTPException(status_code=404, detail=f"Medicine #{item.medicine_id} not found.")
            unit = (item.unit or "box").lower()
            if unit == "box":
                try:
                    allocs = allocate_fefo_batches(db, med.id, payload.branch_id, item.quantity)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=f"{med.name_en}: {exc}")
                # Exact line gross respecting pricing policy (batch_price vs default_price)
                line_gross = Decimal("0")
                for batch, take_qty in allocs:
                    unit_sell = D(batch.selling_price) if (pricing_policy == "batch_price" and batch.selling_price is not None) else D(med.selling_price)
                    line_gross += money_round(unit_sell * D(take_qty))
            else:
                try:
                    usize = unit_size(med, unit)
                    allocs = allocate_fefo_tablets(db, med, payload.branch_id, item.quantity * usize)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=f"{med.name_en}: {exc}")
                price_per_unit = money_round(D(med.selling_price) * D(usize) / D(tablets_per_box(med)))
                line_gross = money_round(price_per_unit * D(item.quantity))

            item_disc = money_round(D(item.discount_amount))
            if item_disc > line_gross:
                raise HTTPException(status_code=400, detail=f"Item discount on {med.name_en} cannot exceed line subtotal.")

            gross_subtotal += line_gross
            total_item_discounts += item_disc
            net_subtotal += (line_gross - item_disc)
            prepared_allocations.append((med, item, allocs, item_disc, unit, line_gross))

        loyalty_discount = Decimal("0")
        customer = None
        if payload.customer_id:
            customer = db.query(Customer).filter(Customer.id == payload.customer_id).first()
            if not customer:
                raise HTTPException(status_code=404, detail="Selected customer not found.")
            if payload.redeem_loyalty_points > 0:
                if payload.redeem_loyalty_points > customer.loyalty_points:
                    raise HTTPException(status_code=400, detail="Insufficient customer loyalty points.")
                loyalty_discount = money_round(D(payload.redeem_loyalty_points) * Decimal("0.5"))

        invoice_disc = money_round(D(payload.discount_amount))
        combined_manual_discount = total_item_discounts + invoice_disc

        # Enforce cashier 10% cap across BOTH item-level AND invoice-level discounts combined!
        if "cashier" in effective_roles(current_user) and gross_subtotal > Decimal("0"):
            if (combined_manual_discount / gross_subtotal) > Decimal("0.10"):
                raise HTTPException(
                    status_code=403,
                    detail="Cashiers cannot apply combined discounts exceeding 10% without pharmacist/admin approval.",
                )

        # Pharmacists are capped at 20%; only admins may go higher. Nobody can discount more than the invoice is worth.
        if current_user.role in ("pharmacist", "shift_manager") and gross_subtotal > Decimal("0"):
            if (combined_manual_discount / gross_subtotal) > Decimal("0.20"):
                raise HTTPException(status_code=403, detail="Discounts above 20% need an admin.")
        if combined_manual_discount + loyalty_discount > gross_subtotal:
            raise HTTPException(status_code=400, detail="Total discount cannot exceed the invoice value.")

        total_invoice_discount = invoice_disc + loyalty_discount
        if total_invoice_discount > net_subtotal:
            total_invoice_discount = net_subtotal

        taxable = max(Decimal("0"), net_subtotal - total_invoice_discount)
        tax_amount = money_round(taxable * (D(payload.tax_rate) / Decimal("100")))
        total_amount = money_round(taxable + tax_amount)
        paid_dec = money_round(D(payload.amount_paid))

        # Vodafone/Orange Cash: the customer pays a fee on top (default 1%, setting wallet_fee_pct), shown as its own line.
        wallet_fee = Decimal("0")
        if payload.payment_method == "wallet":
            try:
                fee_pct = Decimal(str(settings.get("wallet_fee_pct", "1") or "0"))
            except Exception:
                fee_pct = Decimal("1")
            wallet_fee = money_round(total_amount * fee_pct / Decimal("100"))
        amount_due = total_amount + wallet_fee

        if payload.payment_method != "credit" and paid_dec < amount_due:
            raise HTTPException(status_code=400, detail="Amount paid is less than total amount.")

        change_amount = max(Decimal("0"), money_round(paid_dec - amount_due))

        seq_val = next_sequence_number(db, "invoice", start_at=1060)
        invoice_number = f"INV-{clock.today().year}-{seq_val}"

        order_type = "delivery" if (payload.order_type or "").lower() == "delivery" else "pickup"
        driver = None
        eff_address = (payload.customer_address.strip() or (customer.address if customer else "") or "").strip()
        if order_type == "delivery":
            if not payload.driver_id:
                raise HTTPException(status_code=400, detail="اختر سائق التوصيل.")
            driver = db.query(Driver).filter(Driver.id == payload.driver_id, Driver.is_active == True).first()
            if not driver:
                raise HTTPException(status_code=400, detail="السائق غير موجود أو غير نشط.")
            if not eff_address:
                raise HTTPException(status_code=400, detail="العنوان مطلوب للتوصيل.")
        sale = Sale(
            invoice_number=invoice_number,
            idempotency_key=idem_key,
            wallet_fee=money_float(wallet_fee),
            branch_id=payload.branch_id,
            customer_id=customer.id if customer else None,
            cashier_id=current_user.id,
            subtotal=money_float(net_subtotal),
            discount_amount=money_float(total_invoice_discount),
            tax_amount=money_float(tax_amount),
            total_amount=money_float(total_amount),
            total_cost=0.0,
            amount_paid=money_float(paid_dec),
            change_amount=money_float(change_amount),
            payment_method=payload.payment_method,
            status="completed",
            loyalty_points_earned=int(total_amount // Decimal("20")) if customer else 0,
            loyalty_points_redeemed=payload.redeem_loyalty_points if customer else 0,
            notes=payload.notes,
            customer_name=((customer.name_en or customer.name_ar) if customer else payload.customer_name.strip())[:140],
            customer_phone=((customer.phone or "") if customer else payload.customer_phone.strip())[:40],
            customer_address=(payload.customer_address.strip() or (customer.address if customer else "") or "")[:255],
            order_type=order_type,
            driver_id=driver.id if driver else None,
            driver_name=(driver.name if driver else "")[:140],
        )
        if customer and payload.customer_address.strip() and payload.customer_address.strip() != (customer.address or ""):
            customer.address = payload.customer_address.strip()[:255]
        db.add(sale)
        db.flush()

        for med, item_in, allocs, item_disc, unit, line_gross in prepared_allocations:
            if unit != "box":
                tpb = tablets_per_box(med)
                total_tabs = sum(t for _, t in allocs)
                line_net = line_gross - item_disc
                per_tab_sell = D(med.selling_price) / D(tpb)
                done_total = Decimal("0")
                done_disc = Decimal("0")
                for i, (batch, take_tabs) in enumerate(allocs):
                    try:
                        deduct_tablets(batch, take_tabs, tpb)
                    except ValueError as exc:
                        db.rollback()
                        raise HTTPException(status_code=409, detail=str(exc))
                    unit_cost = D(batch.purchase_price if batch.purchase_price is not None else med.purchase_price) / D(tpb)
                    total_cost += money_round(unit_cost * D(take_tabs))
                    if i == len(allocs) - 1:
                        portion_disc = item_disc - done_disc
                        portion_total = line_net - done_total
                    else:
                        portion_disc = money_round(item_disc * D(take_tabs) / D(total_tabs))
                        portion_total = money_round(line_net * D(take_tabs) / D(total_tabs))
                    done_disc += portion_disc
                    done_total += portion_total
                    db.add(
                        SaleItem(
                            sale_id=sale.id,
                            medicine_id=med.id,
                            batch_id=batch.id,
                            medicine_name_en=med.name_en,
                            medicine_name_ar=med.name_ar,
                            batch_number=batch.batch_number,
                            quantity=take_tabs,
                            unit="tablet",
                            unit_price=float(round(per_tab_sell, 4)),
                            unit_cost=float(round(unit_cost, 4)),
                            discount_amount=money_float(portion_disc),
                            line_total=money_float(max(Decimal("0"), portion_total)),
                        )
                    )
                    db.add(
                        StockMovement(
                            medicine_id=med.id,
                            batch_id=batch.id,
                            branch_id=payload.branch_id,
                            movement_type="sale",
                            quantity_change=-take_tabs,
                            unit_cost=float(round(unit_cost, 4)),
                            reference_type="SALE",
                            reference_id=sale.id,
                            reason=f"POS Sale {invoice_number} (FEFO, {take_tabs} tablets)",
                            user_id=current_user.id,
                        )
                    )
            box_disc_done = Decimal("0")
            for box_i, (batch, take_qty) in enumerate(allocs if unit == "box" else []):
                try:
                    atomic_deduct_batch(db, batch.id, take_qty)
                except ValueError as exc:
                    db.rollback()
                    raise HTTPException(status_code=409, detail=str(exc))

                unit_cost = D(batch.purchase_price if batch.purchase_price is not None else med.purchase_price)
                unit_sell = D(batch.selling_price) if (pricing_policy == "batch_price" and batch.selling_price is not None) else D(med.selling_price)
                total_cost += money_round(unit_cost * D(take_qty))
                if box_i == len(allocs) - 1:
                    portion_discount = item_disc - box_disc_done  # the last batch takes the rounding rest, so lines add up to the invoice
                else:
                    portion_discount = money_round(item_disc * (D(take_qty) / D(item_in.quantity)))
                box_disc_done += portion_discount
                line_total = max(Decimal("0"), money_round(unit_sell * D(take_qty) - portion_discount))

                db.add(
                    SaleItem(
                        sale_id=sale.id,
                        medicine_id=med.id,
                        batch_id=batch.id,
                        medicine_name_en=med.name_en,
                        medicine_name_ar=med.name_ar,
                        batch_number=batch.batch_number,
                        quantity=take_qty,
                        unit_price=money_float(unit_sell),
                        unit_cost=money_float(unit_cost),
                        discount_amount=money_float(portion_discount),
                        line_total=money_float(line_total),
                    )
                )
                db.add(
                    StockMovement(
                        medicine_id=med.id,
                        batch_id=batch.id,
                        branch_id=payload.branch_id,
                        movement_type="sale",
                        quantity_change=-take_qty,
                        unit_cost=money_float(unit_cost),
                        reference_type="SALE",
                        reference_id=sale.id,
                        reason=f"POS Sale {invoice_number} (FEFO)",
                        user_id=current_user.id,
                    )
                )

            # Deduplicated low-stock check
            rem = (
                db.query(func.coalesce(func.sum(MedicineBatch.quantity), 0))
                .filter(
                    MedicineBatch.medicine_id == med.id,
                    MedicineBatch.branch_id == payload.branch_id,
                    MedicineBatch.status == "active",
                    MedicineBatch.expiry_date > clock.today(),
                )
                .scalar()
            )
            if rem <= med.min_stock:
                alert_title_en = f"Low Stock: {med.name_en}"
                existing_unread = (
                    db.query(Notification)
                    .filter(
                        Notification.category == "low_stock",
                        Notification.title_en == alert_title_en,
                        Notification.branch_id == payload.branch_id,
                        Notification.is_read == False,
                    )
                    .first()
                )
                if not existing_unread:
                    db.add(
                        Notification(
                            title_en=alert_title_en,
                            title_ar=f"نقص مخزون: {med.name_ar}",
                            message_en=f"Remaining stock is {rem} units (minimum: {med.min_stock}).",
                            message_ar=f"الرصيد المتبقي {rem} عبوة (الحد الأدنى: {med.min_stock}).",
                            category="low_stock",
                            severity="warning",
                            branch_id=payload.branch_id,
                        )
                    )

        sale.total_cost = money_float(total_cost)

        if customer:
            customer.loyalty_points = customer.loyalty_points - payload.redeem_loyalty_points + sale.loyalty_points_earned
            if payload.payment_method == "credit":
                unpaid = max(Decimal("0"), total_amount - paid_dec)
                customer.debt_balance = money_float(D(customer.debt_balance) + unpaid)

        log_audit(
            db,
            "SALE_COMPLETED",
            "sale",
            str(sale.id),
            f"Invoice {invoice_number} — {sale.total_amount:.2f} EGP via {payload.payment_method}",
            user=current_user,
        )
        db.commit()
        db.refresh(sale)
        return _serialize_sale(sale)


def _serialize_sale(sale: Sale) -> dict:
    return {
        "id": sale.id,
        "invoice_number": sale.invoice_number,
        "branch_id": sale.branch_id,
        "branch_name_en": sale.branch.name_en if sale.branch else "",
        "branch_name_ar": sale.branch.name_ar if sale.branch else "",
        "customer_id": sale.customer_id,
        "customer_name_en": sale.customer.name_en if sale.customer else "Walk-in Customer",
        "customer_name_ar": sale.customer.name_ar if sale.customer else "عميل نقدي",
        "cashier_id": sale.cashier_id,
        "session_id": sale.session_id,
        "cashier_name_en": sale.cashier.full_name_en if sale.cashier else "",
        "cashier_name_ar": sale.cashier.full_name_ar if sale.cashier else "",
        "subtotal": sale.subtotal,
        "discount_amount": sale.discount_amount,
        "tax_amount": sale.tax_amount,
        "total_amount": sale.total_amount,
        "total_cost": sale.total_cost,
        "profit": money_float(D(sale.total_amount) - D(sale.total_cost)),
        "amount_paid": sale.amount_paid,
        "change_amount": sale.change_amount,
        "payment_method": sale.payment_method,
        "wallet_fee": sale.wallet_fee or 0.0,
        "status": sale.status,
        "loyalty_points_earned": sale.loyalty_points_earned,
        "loyalty_points_redeemed": sale.loyalty_points_redeemed,
        "notes": sale.notes,
        "order_type": sale.order_type or "pickup",
        "driver_id": sale.driver_id,
        "driver_name": sale.driver_name or "",
        "customer_code": str(sale.customer_id) if sale.customer_id else "",
        "customer_name": sale.customer_name or (((sale.customer.name_en or sale.customer.name_ar) if sale.customer else "")),
        "customer_phone": sale.customer_phone or (sale.customer.phone if sale.customer else ""),
        "customer_address": sale.customer_address or (sale.customer.address if sale.customer else "") or "",
        "created_at": sale.created_at.isoformat(),
        "items": [
            {
                "id": it.id,
                "medicine_id": it.medicine_id,
                "medicine_name_en": it.medicine_name_en,
                "medicine_name_ar": it.medicine_name_ar,
                "batch_number": it.batch_number,
                "quantity": it.quantity,
                "unit": it.unit or "box",
                "unit_price": it.unit_price,
                "unit_cost": it.unit_cost,
                "discount_amount": it.discount_amount,
                "line_total": it.line_total,
                "returned_quantity": sum(r.quantity for r in it.return_items),
            }
            for it in sale.items
        ],
    }


@router.get("/api/sales")
def list_sales(
    branch_id: Optional[int] = Query(default=None),
    status: str = Query(default=""),
    limit: int = Query(default=60, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "cashier", "inventory_manager"])),
):
    q = (
        db.query(Sale)
        .options(
            joinedload(Sale.items),
            joinedload(Sale.branch),
            joinedload(Sale.customer),
            joinedload(Sale.cashier),
        )
        .order_by(Sale.created_at.desc())
    )
    if branch_id:
        q = q.filter(Sale.branch_id == branch_id)
    if status:
        q = q.filter(Sale.status == status)
    return [_serialize_sale(s) for s in q.limit(limit).all()]


@router.post("/api/sales/{sale_id}/refund")
def refund_sale(
    sale_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "cashier"])),
):
    with WRITE_LOCK:
        owner = db.query(Sale.branch_id).filter(Sale.id == sale_id).first()
        if owner and not in_own_branch(current_user, owner[0]):
            raise HTTPException(status_code=404, detail="Sale not found.")  # another branch's invoice is not visible to staff
        if db.query(SaleReturn.id).filter(SaleReturn.sale_id == sale_id).first():
            raise HTTPException(status_code=400, detail="This invoice already has returns. Use a return for the rest.")
        # Atomic compare-and-swap prevents concurrent double-refund stock inflation!
        res = db.execute(
            update(Sale)
            .where(Sale.id == sale_id, Sale.status == "completed")
            .values(status="refunded")
        )
        if res.rowcount != 1:
            exists = db.query(Sale.id).filter(Sale.id == sale_id).first()
            if not exists:
                raise HTTPException(status_code=404, detail="Sale not found.")
            raise HTTPException(status_code=400, detail="Only completed sales can be refunded.")

        sale = (
            db.query(Sale)
            .options(joinedload(Sale.items), joinedload(Sale.branch), joinedload(Sale.customer), joinedload(Sale.cashier))
            .filter(Sale.id == sale_id)
            .first()
        )
        for it in sale.items:
            if it.batch_id and (it.unit or "box") == "tablet":
                rb = db.query(MedicineBatch).filter(MedicineBatch.id == it.batch_id).first()
                rm = db.query(Medicine).filter(Medicine.id == it.medicine_id).first()
                if rb and rm:
                    restore_tablets(rb, it.quantity, tablets_per_box(rm))
            elif it.batch_id:
                db.execute(
                    update(MedicineBatch)
                    .where(MedicineBatch.id == it.batch_id)
                    .values(quantity=MedicineBatch.quantity + it.quantity)
                )
            db.add(
                StockMovement(
                    medicine_id=it.medicine_id,
                    batch_id=it.batch_id,
                    branch_id=sale.branch_id,
                    movement_type="refund",
                    quantity_change=it.quantity,
                    unit_cost=it.unit_cost,
                    reference_type="REFUND",
                    reference_id=sale.id,
                    reason=f"Authorized refund of {sale.invoice_number}",
                    user_id=current_user.id,
                )
            )

        if sale.customer_id:
            cust = db.query(Customer).filter(Customer.id == sale.customer_id).first()
            if cust:
                cust.loyalty_points = max(0, cust.loyalty_points - sale.loyalty_points_earned + sale.loyalty_points_redeemed)
                if sale.payment_method == "credit":
                    unpaid = max(Decimal("0"), D(sale.total_amount) - D(sale.amount_paid))
                    cust.debt_balance = money_float(max(Decimal("0"), D(cust.debt_balance) - unpaid))

        log_audit(
            db,
            "SALE_REFUNDED",
            "sale",
            str(sale.id),
            f"Refunded invoice {sale.invoice_number} ({sale.total_amount:.2f} EGP)",
            user=current_user,
            severity="warning",
        )
        db.commit()
        db.refresh(sale)
        return _serialize_sale(sale)


@router.get("/api/sales/{sale_id}/receipt/pdf")
def download_sale_receipt_pdf(
    sale_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    sale = db.query(Sale).options(joinedload(Sale.items)).filter(Sale.id == sale_id).first()
    if not sale:
        raise HTTPException(status_code=404, detail="Sale not found.")
    if not in_own_branch(current_user, sale.branch_id):
        raise HTTPException(status_code=404, detail="Sale not found.")  # another branch's receipt is not visible to staff
    settings = get_settings_dict(db)
    pdf_bytes = build_sale_receipt_pdf(sale, settings)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={sale.invoice_number}.pdf"},
    )



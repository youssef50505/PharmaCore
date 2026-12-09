"""Alert rules: turn stock, expiry, payables and shift problems into notifications.

Each rule can be switched off in Settings. A rule keeps one unread notification per branch
(its message is refreshed), so the list does not fill up with repeats. Money uses Decimal.
"""
from __future__ import annotations

import time
from datetime import date, timedelta
from typing import Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, joinedload

from decimal import Decimal
from app.models import Branch, Medicine, MedicineBatch, Notification, Shift, SystemSetting, User
from app.models.system_audit import local_now
from app.core.permissions import effective_roles
from app.shared.services import D, get_settings_dict, money_ar, money_float, money_round, stock_qty_label
from app.core import clock

RULE_KEYS = {
    "low_stock": "alert_low_stock",
    "expiry": "alert_expiry",
    "payables": "alert_payables",
    "shift_difference": "alert_shift_difference",
    "opening_stock": "alert_opening_stock",
}
SCAN_EVERY_SECONDS = 600
_last_scan = 0.0


def _visible_base(db: Session, user: User, branch_id: Optional[int] = None):
    """Notifications this user may see. Owners see everything. Others see their own branch plus
    shared alerts, but not security or payables alerts (supplier money stays owner-only)."""
    q = db.query(Notification)
    roles = effective_roles(user)
    if "admin" in roles:
        if branch_id:
            q = q.filter(Notification.branch_id == branch_id)
        return q
    hidden = ["security", "payables_overdue"]
    own = user.branch_id
    q = q.filter(~Notification.category.in_(hidden))
    if own:
        q = q.filter((Notification.branch_id == own) | (Notification.branch_id.is_(None)))
    return q


MUTABLE_CATEGORIES = ("low_stock", "expiry", "payables_overdue", "shift_difference")


def _mute_key(user: User) -> str:
    return f"alert_mute_user_{user.id}"


def get_muted(db: Session, user: User) -> list[str]:
    row = db.query(SystemSetting).filter(SystemSetting.key == _mute_key(user)).first()
    items = [c for c in (row.value if row else "").split(",") if c in MUTABLE_CATEGORIES]
    return items


def set_muted(db: Session, user: User, categories: list[str]) -> list[str]:
    clean = [c for c in MUTABLE_CATEGORIES if c in categories]
    row = db.query(SystemSetting).filter(SystemSetting.key == _mute_key(user)).first()
    if row:
        row.value = ",".join(clean)
    else:
        db.add(SystemSetting(key=_mute_key(user), value=",".join(clean)))
    db.commit()
    return clean


def visible_notifications(db: Session, user: User, branch_id: Optional[int] = None):
    """What this user sees: their role and branch scope, minus the categories they muted for themselves."""
    q = _visible_base(db, user, branch_id)
    muted = get_muted(db, user)
    if muted:
        q = q.filter(~Notification.category.in_(muted))
    return q


def rule_enabled(settings: dict, rule: str) -> bool:
    return str(settings.get(RULE_KEYS[rule], "1")).strip() not in ("0", "false", "False", "")


def _int(settings: dict, key: str, default: int) -> int:
    try:
        return max(0, int(float(settings.get(key, default))))
    except (TypeError, ValueError):
        return default


def _find_alert(db: Session, *, category: str, title_en: str, branch_id: Optional[int], once: bool):
    """The alert this one would be: the unread row with the same category, title and branch, or any row at all when
    `once` says the event may never repeat. A query, not a result, so the conflict path can read it again."""
    q = db.query(Notification).filter(
        Notification.category == category, Notification.title_en == title_en, Notification.branch_id == branch_id
    )
    if not once:
        q = q.filter(Notification.is_read == False)  # noqa: E712
    return q


def _upsert(db: Session, *, category: str, title_en: str, title_ar: str, message_en: str, message_ar: str,
            severity: str, branch_id: Optional[int], once: bool = False) -> bool:
    """One notification per (category, title, branch). Unread ones are refreshed in place.
    once=True never repeats an event, even after it was read. Returns True when something new was added.

    The unread row is unique in the database (`uq_notifications_unread_alert`, #2423): two workers used to both pass
    the SELECT and both INSERT, so every alert was stored once per worker and the dashboard counter and the exported
    report printed it twice. The insert now runs inside a savepoint and a conflict is read back as "the alert is
    already there" - the same answer the single-worker path gives - so the row count matches the number of real
    alerts no matter how many processes scan at once."""
    existing = _find_alert(db, category=category, title_en=title_en, branch_id=branch_id, once=once).first()
    if existing:
        if not once:
            existing.message_en, existing.message_ar, existing.severity = message_en, message_ar, severity
        return False
    created = _insert_alert(db, dict(
        title_en=title_en, title_ar=title_ar, message_en=message_en, message_ar=message_ar,
        category=category, severity=severity, branch_id=branch_id,
    ))
    if not created and not once:
        # the other worker won the race between our SELECT and our INSERT: its row is the alert, refresh it in place
        again = _find_alert(db, category=category, title_en=title_en, branch_id=branch_id, once=once).first()
        if again:
            again.message_en, again.message_ar, again.severity = message_en, message_ar, severity
    return created


def _insert_alert(db: Session, values: dict) -> bool:
    """INSERT ... ON CONFLICT DO NOTHING, one statement (SQLite: INSERT OR IGNORE). True when the row was written.

    One statement rather than a savepoint around an insert: the payables report raises its own alert inside the
    request that computes it, and the savepoint cost it two extra round trips on a path with a pinned query budget
    (`tests/test_payables_aging_perf.py`). The conflict target is the whole row's unique index, so the losing worker
    of a race gets a no-op instead of an error and reads the winner's row afterwards."""
    values = dict(values, created_at=local_now())
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        stmt = pg_insert(Notification).values(**values).on_conflict_do_nothing()
    elif dialect == "sqlite":
        stmt = sqlite_insert(Notification).values(**values).on_conflict_do_nothing()
    else:  # a dialect with neither: let the unique index raise, the caller has no row to keep
        db.add(Notification(**values))
        db.flush()
        return True
    return db.execute(stmt).rowcount == 1


def _stock_rows(db: Session) -> list:
    """Columns of active medicines' batches in one joined query: no Medicine/batch objects and no IN list of
    medicine ids (SQLite refuses more than 32,766 bound values; the scan used to fail at 100k medicines)."""
    return (
        db.query(MedicineBatch.branch_id, MedicineBatch.medicine_id, MedicineBatch.quantity, MedicineBatch.status,
                 MedicineBatch.expiry_date, MedicineBatch.purchase_price, Medicine.min_stock, MedicineBatch.loose_units,
                 Medicine.strips_per_box, Medicine.tablets_per_strip)
        .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
        .filter(Medicine.is_active == True)  # noqa: E712
        .all()
    )


def _stock_index(rows: list, today: date, near_days: int):
    """Per (branch, medicine) the sellable tablets and minimum stock, and the expired and near-expiry batches per
    branch with the value share each carries. Loose tablets of an opened box are stock too, a pro-rata share of a box."""
    avail: dict[tuple[int, int], int] = {}  # sellable tablets, the same rule as serialize_medicine
    min_stock: dict[int, int] = {}
    tpb_of: dict[int, int] = {}
    expired: dict[int, list] = {}
    near: dict[int, list] = {}
    for bid_, mid_, qty, status, expiry, cost, mn, loose, spb, tps in rows:
        key = (bid_, mid_)
        avail.setdefault(key, 0)
        min_stock[mid_] = mn
        tpb = max(1, spb or 1) * max(1, tps or 1)
        tpb_of[mid_] = tpb
        if status in ("disposed", "returned") or (qty <= 0 and not (loose or 0) > 0):
            continue
        # loose tablets of an opened box are stock too, a pro-rata share of a box for the value
        share = D(qty) + D(loose or 0) / D(tpb)
        if expiry <= today:
            expired.setdefault(bid_, []).append((share, cost))
        else:
            if status == "active":
                avail[key] += qty * tpb + (loose or 0)
            if expiry <= today + timedelta(days=near_days):
                near.setdefault(bid_, []).append((share, cost))
    return avail, min_stock, tpb_of, expired, near


def _low_stock_names(db: Session, avail: dict, min_stock: dict, tpb_of: dict) -> dict:
    """Names only for the medicines that are actually low (the alert lists five and counts the rest)."""
    low_ids = sorted({mid for (_b, mid), q in avail.items() if q <= min_stock[mid] * tpb_of[mid]})
    meds: dict[int, tuple] = {}
    for i in range(0, len(low_ids), 500):
        for mid, ne, na in db.query(Medicine.id, Medicine.name_en, Medicine.name_ar).filter(Medicine.id.in_(low_ids[i:i + 500])).all():
            meds[mid] = (ne, na)
    return meds


def _low_stock_alert(db: Session, bid: int, br, avail: dict, min_stock: dict, tpb_of: dict, meds: dict) -> int:
    """One branch's low-stock notification, or nothing when no medicine in it is low."""
    bn_en, bn_ar = br.name_en, (br.name_ar or br.name_en)
    low = sorted(
        # the count is said in the unit the rule counted, the way the page says it: a lot left as loose tablets is
        # "(5 tablets)", never "(0)", which read as out of stock on the one surface that reaches a phone
        ((meds[mid], q, tpb_of[mid]) for (b2, mid), q in avail.items() if b2 == bid and q <= min_stock[mid] * tpb_of[mid]),
        key=lambda t: (t[1], t[0][0]),
    )
    if not low:
        return 0
    names_en = ", ".join(f"{name[0]} ({stock_qty_label(q, per_box, 'en')})" for name, q, per_box in low[:5])
    names_ar = "، ".join(f"{name[1]} ({stock_qty_label(q, per_box, 'ar')})" for name, q, per_box in low[:5])
    more = len(low) - 5
    return _upsert(
        db, category="low_stock", branch_id=bid, severity="warning",
        title_en=f"Low stock alert: {bn_en}", title_ar=f"تنبيه نواقص: {bn_ar}",
        message_en=f"{len(low)} medicines at or below minimum stock: {names_en}" + (f" and {more} more." if more > 0 else "."),
        message_ar=f"{len(low)} صنف وصل للحد الأدنى أو أقل: {names_ar}" + (f" و{more} أصناف أخرى." if more > 0 else "."),
    )


def _expiry_alerts(db: Session, bid: int, br, expired: dict, near: dict, near_days: int) -> int:
    """One branch's expired-stock and near-expiry notifications, each only when that branch has such batches."""
    created = 0
    bn_en, bn_ar = br.name_en, (br.name_ar or br.name_en)
    exp = expired.get(bid, [])
    if exp:
        value = sum((D(qty) * D(cost) for qty, cost in exp), Decimal("0"))
        created += _upsert(
            db, category="expiry", branch_id=bid, severity="critical",
            title_en=f"Expired stock: {bn_en}", title_ar=f"مخزون منتهي الصلاحية: {bn_ar}",
            message_en=f"{len(exp)} batches are expired and still in stock, cost value {money_float(value):,.2f} EGP. Remove them from sale and dispose or return.",
            message_ar=f"{len(exp)} تشغيلة منتهية الصلاحية ولسه في المخزون، قيمتها بالتكلفة {money_float(value):,.2f} ج.م. اسحبها من البيع وتخلص منها أو رجّعها.",
        )
    nr = near.get(bid, [])
    if nr:
        value = sum((D(qty) * D(cost) for qty, cost in nr), Decimal("0"))
        created += _upsert(
            db, category="expiry", branch_id=bid, severity="warning",
            title_en=f"Expiring within {near_days} days: {bn_en}", title_ar=f"قرب انتهاء الصلاحية خلال {near_days} يوم: {bn_ar}",
            message_en=f"{len(nr)} batches expire within {near_days} days, cost value {money_float(value):,.2f} EGP.",
            message_ar=f"{len(nr)} تشغيلة تنتهي خلال {near_days} يوم، قيمتها بالتكلفة {money_float(value):,.2f} ج.م.",
        )
    return created


def _stock_and_expiry(db: Session, settings: dict, today: date) -> int:
    near_days = _int(settings, "near_expiry_days", 60)
    want_low = rule_enabled(settings, "low_stock")
    want_exp = rule_enabled(settings, "expiry")
    if not (want_low or want_exp):
        return 0
    # a closed branch holds no stock (deactivation refuses otherwise) but keeps its emptied batch rows: no alerts for it
    branches = {b.id: b for b in db.query(Branch).filter(Branch.is_active == True).all()}  # noqa: E712
    # #188 (kept): medicines with no batch rows never alert. A catalog import of tens of thousands of
    # items must not flood the bell, and batches are never hard-deleted, so a medicine that ever had
    # stock keeps its emptied rows and still alerts at zero. Reversal: also scan batch-less medicines
    # behind a had_stock marker (e.g. StockMovement history).
    avail, min_stock, tpb_of, expired, near = _stock_index(_stock_rows(db), today, near_days)
    meds = _low_stock_names(db, avail, min_stock, tpb_of)

    created = 0
    for bid, br in branches.items():
        if want_low:
            created += _low_stock_alert(db, bid, br, avail, min_stock, tpb_of, meds)
        if want_exp:
            created += _expiry_alerts(db, bid, br, expired, near, near_days)
    return created




def _payables(db: Session) -> int:
    from app.modules.purchasing.purchases_service import compute_payables_aging as _payables_aging

    aging = _payables_aging(db)
    total = sum((D(a["overdue_total"]) for a in aging), Decimal("0"))
    overdue = [a for a in aging if a["overdue_total"] > 0]
    if total <= 0:
        return 0
    worst = max(overdue, key=lambda a: a["max_days_overdue"])
    return _upsert(
        db, category="payables_overdue", branch_id=None, severity="warning",
        title_en="Overdue supplier payables", title_ar="مستحقات موردين متأخرة",
        message_en=f"{len(overdue)} suppliers are overdue, total {money_float(total):,.2f} EGP. Longest: {worst['name_en']} ({worst['max_days_overdue']} days).",
        message_ar=f"{len(overdue)} مورد متأخر سداده، الإجمالي {money_float(total):,.2f} ج.م. الأطول تأخيرا: {worst['name_ar']} ({worst['max_days_overdue']} يوم).",
    )


def _shift_differences(db: Session, settings: dict) -> int:
    threshold = D(settings.get("shift_difference_threshold", "1") or "1")
    since = clock.now() - timedelta(days=7)
    created = 0
    shifts = (
        db.query(Shift)
        .options(joinedload(Shift.branch))
        .filter(Shift.status == "closed", Shift.closed_at >= since, Shift.difference.isnot(None))
        .all()
    )
    for sh in shifts:
        diff = D(sh.difference)
        if abs(diff) < threshold or abs(diff) == 0:
            continue
        short = diff < 0
        bn_en = sh.branch.name_en if sh.branch else ""
        bn_ar = (sh.branch.name_ar if sh.branch else "") or bn_en
        amt = f"{abs(money_float(diff)):,.2f}"
        reason = (sh.difference_reason or "").strip()
        created += _upsert(
            db, category="shift_difference", branch_id=sh.branch_id, once=True,
            severity="critical" if short else "warning",
            title_en=f"Shift #{sh.id} cash {'shortage' if short else 'overage'}: {amt} EGP",
            title_ar=f"{'عجز' if short else 'زيادة'} في درج الشيفت #{sh.id}: {amt} ج.م",
            message_en=f"{bn_en}: counted cash differs from expected by {amt} EGP ({'short' if short else 'over'})." + (f" Reason given: {reason}" if reason else " No reason recorded."),
            message_ar=f"{bn_ar}: الكاش المعدود مختلف عن المتوقع بمقدار {amt} ج.م ({'عجز' if short else 'زيادة'})." + (f" السبب المسجل: {reason}" if reason else " مفيش سبب مسجل."),
        )
    return created


def _opening_stock(db: Session) -> int:
    """The owner's opening stock figure against the stock the records already carried before it, as a report warning.

    The figure is the opening balance of the stock records (#1516), so a shop that starts from nothing has nothing to
    warn about. The warning is for the real case - stock recorded before the opening date - and it belongs in the
    reports, not only on the opening screen where the figure was typed."""
    from app.modules.finance.ledger import inventory_opening_warning

    warning = inventory_opening_warning(db)
    if not warning:
        return 0
    return 1 if _upsert(
        db, category="opening_stock", branch_id=None, once=False, severity="warning",
        # the title names the anomaly, not the difference: the difference is a signed number and a title that reads
        # "differs by -600.00" makes the reader work out which side is which
        title_en=(f"Opening stock: the records already carried {warning['records_before_opening']:,.2f} EGP before "
                  "the opening date"),
        title_ar=(f"المخزون الافتتاحي: السجلات كان فيها {money_ar(warning['records_before_opening'])} ج.م قبل تاريخ "
                  "الافتتاح"),
        message_en=warning["message_en"],
        message_ar=warning["message_ar"],
    ) else 0


def scan_alerts(db: Session) -> int:
    """Run every enabled rule. Returns the number of new notifications."""
    settings = get_settings_dict(db)
    today = clock.today()
    created = _stock_and_expiry(db, settings, today)
    if rule_enabled(settings, "payables"):
        created += _payables(db)
    if rule_enabled(settings, "shift_difference"):
        created += _shift_differences(db, settings)
    if rule_enabled(settings, "opening_stock"):
        created += _opening_stock(db)
    db.commit()
    return created


def scan_if_due(db: Session) -> int:
    global _last_scan
    now = time.monotonic()
    if _last_scan and now - _last_scan < SCAN_EVERY_SECONDS:
        return 0
    _last_scan = now
    return scan_alerts(db)


NOTIFICATION_RETENTION_DAYS = 90
NOTIFICATION_PRUNE_BATCH = 5000


def prune_old_notifications(db=None, now=None) -> int:
    """Delete notifications older than 90 days (one batch of at most 5000 rows per call, so the
    write lock is never held long; the hourly tick finishes a backlog over a few ticks).
    Audit logs and business records are never touched. Returns the number of rows deleted."""
    from datetime import timedelta
    from app.core import clock
    from app.core.database import SessionLocal, WRITE_LOCK
    cutoff = (now or clock.now()) - timedelta(days=NOTIFICATION_RETENTION_DAYS)
    own = db is None
    db = db or SessionLocal()
    try:
        with WRITE_LOCK:
            ids = [r[0] for r in db.query(Notification.id).filter(Notification.created_at < cutoff)
                   .order_by(Notification.id).limit(NOTIFICATION_PRUNE_BATCH).all()]
            if not ids:
                return 0
            db.query(Notification).filter(Notification.id.in_(ids)).delete(synchronize_session=False)
            db.commit()
            return len(ids)
    except Exception:
        db.rollback()
        raise
    finally:
        if own:
            db.close()

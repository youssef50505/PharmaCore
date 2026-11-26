"""Alert rules: turn stock, expiry, payables and shift problems into notifications.

Each rule can be switched off in Settings. A rule keeps one unread notification per branch
(its message is refreshed), so the list does not fill up with repeats. Money uses Decimal.
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session, joinedload

from .models import Branch, Medicine, MedicineBatch, Notification, Shift, SystemSetting, User
from .permissions import effective_roles
from .services import D, get_settings_dict, money_float

RULE_KEYS = {
    "low_stock": "alert_low_stock",
    "expiry": "alert_expiry",
    "payables": "alert_payables",
    "shift_difference": "alert_shift_difference",
}
SCAN_EVERY_SECONDS = 600
_last_scan = 0.0


def _visible_base(db: Session, user: User, branch_id: Optional[int] = None):
    """Notifications this user may see. Owners see everything. Others see their own branch plus
    shared alerts, but not security alerts (owner only) and payables (owner and inventory manager)."""
    q = db.query(Notification)
    roles = effective_roles(user)
    if "admin" in roles:
        if branch_id:
            q = q.filter(Notification.branch_id == branch_id)
        return q
    hidden = ["security"]
    if "inventory_manager" not in roles:
        hidden.append("payables_overdue")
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


def _upsert(db: Session, *, category: str, title_en: str, title_ar: str, message_en: str, message_ar: str,
            severity: str, branch_id: Optional[int], once: bool = False) -> bool:
    """One notification per (category, title, branch). Unread ones are refreshed in place.
    once=True never repeats an event, even after it was read. Returns True when something new was added."""
    q = db.query(Notification).filter(
        Notification.category == category, Notification.title_en == title_en, Notification.branch_id == branch_id
    )
    if not once:
        q = q.filter(Notification.is_read == False)  # noqa: E712
    existing = q.first()
    if existing:
        if not once:
            existing.message_en, existing.message_ar, existing.severity = message_en, message_ar, severity
        return False
    db.add(Notification(title_en=title_en, title_ar=title_ar, message_en=message_en, message_ar=message_ar,
                        category=category, severity=severity, branch_id=branch_id))
    return True


def _stock_and_expiry(db: Session, settings: dict, today: date) -> int:
    created = 0
    near_days = _int(settings, "near_expiry_days", 60)
    want_low = rule_enabled(settings, "low_stock")
    want_exp = rule_enabled(settings, "expiry")
    if not (want_low or want_exp):
        return 0
    meds = {m.id: m for m in db.query(Medicine).filter(Medicine.is_active == True).all()}  # noqa: E712
    branches = {b.id: b for b in db.query(Branch).all()}
    batches = db.query(MedicineBatch).filter(MedicineBatch.medicine_id.in_(meds.keys())).all() if meds else []

    avail: dict[tuple[int, int], int] = {}
    expired: dict[int, list] = {}
    near: dict[int, list] = {}
    for b in batches:
        key = (b.branch_id, b.medicine_id)
        avail.setdefault(key, 0)
        if b.quantity <= 0 or b.status in ("disposed", "returned"):
            continue
        if b.expiry_date <= today:
            expired.setdefault(b.branch_id, []).append(b)
        else:
            if b.status == "active":
                avail[key] += b.quantity
            if b.expiry_date <= today + timedelta(days=near_days):
                near.setdefault(b.branch_id, []).append(b)

    for bid, br in branches.items():
        bn_en, bn_ar = br.name_en, (br.name_ar or br.name_en)
        if want_low:
            low = sorted(
                ((meds[mid], q) for (b2, mid), q in avail.items() if b2 == bid and q <= meds[mid].min_stock),
                key=lambda t: (t[1], t[0].name_en),
            )
            if low:
                names_en = ", ".join(f"{m.name_en} ({q})" for m, q in low[:5])
                names_ar = "، ".join(f"{m.name_ar} ({q})" for m, q in low[:5])
                more = len(low) - 5
                created += _upsert(
                    db, category="low_stock", branch_id=bid, severity="warning",
                    title_en=f"Low stock alert: {bn_en}", title_ar=f"تنبيه نواقص: {bn_ar}",
                    message_en=f"{len(low)} medicines at or below minimum stock: {names_en}" + (f" and {more} more." if more > 0 else "."),
                    message_ar=f"{len(low)} صنف وصل للحد الأدنى أو أقل: {names_ar}" + (f" و{more} أصناف أخرى." if more > 0 else "."),
                )
        if want_exp:
            exp = expired.get(bid, [])
            if exp:
                value = sum((D(b.quantity) * D(b.purchase_price) for b in exp), Decimal("0"))
                created += _upsert(
                    db, category="expiry", branch_id=bid, severity="critical",
                    title_en=f"Expired stock: {bn_en}", title_ar=f"مخزون منتهي الصلاحية: {bn_ar}",
                    message_en=f"{len(exp)} batches are expired and still in stock, cost value {money_float(value):,.2f} EGP. Remove them from sale and dispose or return.",
                    message_ar=f"{len(exp)} تشغيلة منتهية الصلاحية ولسه في المخزون، قيمتها بالتكلفة {money_float(value):,.2f} ج.م. اسحبها من البيع وتخلص منها أو رجّعها.",
                )
            nr = near.get(bid, [])
            if nr:
                value = sum((D(b.quantity) * D(b.purchase_price) for b in nr), Decimal("0"))
                created += _upsert(
                    db, category="expiry", branch_id=bid, severity="warning",
                    title_en=f"Expiring within {near_days} days: {bn_en}", title_ar=f"قرب انتهاء الصلاحية خلال {near_days} يوم: {bn_ar}",
                    message_en=f"{len(nr)} batches expire within {near_days} days, cost value {money_float(value):,.2f} EGP.",
                    message_ar=f"{len(nr)} تشغيلة تنتهي خلال {near_days} يوم، قيمتها بالتكلفة {money_float(value):,.2f} ج.م.",
                )
    return created


def _payables(db: Session) -> int:
    from .routers.operations import _payables_aging  # local import: avoids a router import cycle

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
    since = datetime.now() - timedelta(days=7)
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


def scan_alerts(db: Session) -> int:
    """Run every enabled rule. Returns the number of new notifications."""
    settings = get_settings_dict(db)
    today = date.today()
    created = _stock_and_expiry(db, settings, today)
    if rule_enabled(settings, "payables"):
        created += _payables(db)
    if rule_enabled(settings, "shift_difference"):
        created += _shift_differences(db, settings)
    db.commit()
    return created


def scan_if_due(db: Session) -> int:
    global _last_scan
    now = time.monotonic()
    if _last_scan and now - _last_scan < SCAN_EVERY_SECONDS:
        return 0
    _last_scan = now
    return scan_alerts(db)

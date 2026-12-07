"""The operations exports: attendance and rota, the notification log, daily profit and payables aging.

Moved out of report_export.py without a change of behaviour. report_export imports these names back, so
anything that imported or patched them there still resolves.
"""
from datetime import date, timedelta
from decimal import Decimal

from app.models import Notification
from app.modules.finance.accounting import sale_effects, totals as acct_totals
from app.modules.platform.alerts import visible_notifications
from app.shared.services import D
from app.modules.analytics import report_export_core
from app.modules.analytics.report_export_core import (
    ExportRequest, Sheet, _AR_NOTIF_CATEGORY, _AR_SEVERITY, _money, _pct, _sum, ar_payment_terms,
    ar_shift_schedule, ar_weekdays, day_bounds, report_period,
)

def _rota_cells(e: dict) -> list[str]:
    """Rota columns of the attendance export (owner only); "-" for an employee with no rota slots."""
    if e.get("rota_scheduled_hours") is None:
        return ["-", "-", "-", "-"]
    return [f"{e['rota_scheduled_hours']:.2f}", f"{e['rota_difference']:+.2f}", str(e["rota_late_count"]), str(e["rota_absent_count"])]


def _attendance_sheet(req: ExportRequest) -> Sheet:
    from app.modules.hr.attendance_report_service import build_report
    rep = build_report(req.db, req.user, req.month, req.branch_id, grace=10)
    emps = rep["employees"]
    with_rota = bool(emps) and "rota_difference" in emps[0]  # owner only
    headers = ["Employee", "Schedule", "Day Off", "Days", "Hours", "Late (min)", "Early Leave (min)", "Overtime (min)", "Leave (days)", "Absent (days)", "Missing Checkout", "Session Hours", "Manual Hours", "Forgotten Logouts"]
    if with_rota:
        headers += ["Rota Scheduled (h)", "Rota Diff (h)", "Rota Late (days)", "Rota Absent (days)"]
    rows = [
        [
            (e["name_ar"] or e["name_en"]) if req.ar else e["name_en"],
            (ar_shift_schedule(e["schedule"]) if req.ar else e["schedule"]) if e["schedule_known"] else req.pick("not set", "غير محدد"),
            ar_weekdays(e["weekly_off"]) if req.ar else e["weekly_off"],
            str(e["days_worked"]),
            f"{e['hours']:.2f}",
            str(e["late_minutes"]),
            str(e["early_leave_minutes"]),
            str(e["overtime_minutes"]),
            str(e["leave_count"]),
            str(e["absent_count"]) if e["schedule_known"] else "-",
            ",".join(e["unclosed_days"]) if e["unclosed_days"] else "-",
            f"{e['session_hours']:.2f}",
            f"{e['manual_hours']:.2f}",
            str(e["needs_review_count"]),
        ] + (_rota_cells(e) if with_rota else [])
        for e in emps
    ]
    if emps:
        rows.append([
            req.total_label(), "", "",
            str(sum(e["days_worked"] for e in emps)),
            f"{sum(e['hours'] for e in emps):.2f}",
            str(sum(e["late_minutes"] for e in emps)),
            str(sum(e["early_leave_minutes"] for e in emps)),
            str(sum(e["overtime_minutes"] for e in emps)),
            str(sum(e["leave_count"] for e in emps)),
            str(sum(e["absent_count"] for e in emps)),
            "",
            f"{sum(e['session_hours'] for e in emps):.2f}",
            f"{sum(e['manual_hours'] for e in emps):.2f}",
            str(sum(e["needs_review_count"] for e in emps)),
        ] + ([f"{sum(e['rota_scheduled_hours'] or 0 for e in emps):.2f}", f"{sum(e['rota_difference'] or 0 for e in emps):+.2f}",
              str(sum(e['rota_late_count'] or 0 for e in emps)), str(sum(e['rota_absent_count'] or 0 for e in emps))] if with_rota else []))
    return Sheet(headers, rows, text_cols=[1, 2, 10], period=rep["month"])


def _notifications_sheet(req: ExportRequest) -> Sheet:
    start, end = report_period(30, req.date_from, req.date_to)
    lo, hi = day_bounds(start, end)
    query = (
        visible_notifications(req.db, req.user, req.branch_id)
        .filter(Notification.created_at >= lo, Notification.created_at < hi)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
    )
    rows = [
        [
            n.created_at.strftime("%Y-%m-%d %H:%M"),
            _AR_NOTIF_CATEGORY.get(n.category, n.category) if req.ar else n.category,
            _AR_SEVERITY.get(n.severity, n.severity) if req.ar else n.severity,
            (n.title_ar or n.title_en) if req.ar else n.title_en,
            (n.message_ar or n.message_en) if req.ar else n.message_en,
            req.pick("Yes" if n.is_read else "No", "نعم" if n.is_read else "لا"),
        ]
        for n in query.limit(report_export_core.NOTIFICATIONS_EXPORT_CAP).all()
    ]
    total = query.order_by(None).count()
    if total > report_export_core.NOTIFICATIONS_EXPORT_CAP:
        rows.append([req.cut_note(report_export_core.NOTIFICATIONS_EXPORT_CAP, total, "notifications", "إشعار")] + [""] * 5)
    return Sheet(["Date", "Type", "Severity", "Title", "Message", "Read"], rows, text_cols=[0, 1, 2, 3, 4, 5],
                 period=req.range_title(start, end))


def _daily_profit_sheet(req: ExportRequest) -> Sheet:
    start, end = report_period(30, req.date_from, req.date_to)
    lo, hi = day_bounds(start, end)
    # Same ledger rows as the analytics daily series and the finance page (accounting.sale_effects): a refund
    # counts negative on the day it was made and takes its tax and cost back; the sale keeps its sale day.
    per_day: dict[date, dict] = {
        start + timedelta(days=i): {"sales": Decimal("0"), "profit": Decimal("0"), "n": 0} for i in range((end - start).days + 1)
    }
    by_day: dict[date, list] = {}
    for r in sale_effects(req.db, lo, hi, req.branch_id or None, by_day=True):
        by_day.setdefault(r["day"], []).append(r)
    for d, day_rows in by_day.items():
        t = acct_totals(day_rows)
        if d in per_day:
            per_day[d]["sales"] = t["sales_total"] - t["refund_total"]
            per_day[d]["profit"] = t["revenue"] - t["cogs"]
            per_day[d]["n"] = t["invoices"] - sum(r["count"] for r in day_rows if r["sign"] < 0 and r.get("whole"))
    rows = [[d.isoformat(), str(v["n"]), _money(v["sales"]), _money(v["profit"]), f"{_pct(v['profit'], v['sales'])}"]
            for d, v in per_day.items()]
    tot_s = _sum(v["sales"] for v in per_day.values())
    tot_p = _sum(v["profit"] for v in per_day.values())
    rows.append([req.total_label(), str(sum(v["n"] for v in per_day.values())), _money(tot_s), _money(tot_p), f"{_pct(tot_p, tot_s)}"])
    return Sheet(["Date", "Invoices", "Sales (EGP)", "Profit (EGP)", "Margin %"], rows, money_cols=[2, 3], text_cols=[0],
                 period=req.range_title(start, end))


def _payables_aging_sheet(req: ExportRequest) -> Sheet:
    from app.modules.purchasing.purchases_service import compute_payables_aging as _payables_aging
    aging = _payables_aging(req.db)
    buckets = ("current", "1-30", "31-60", "61-90", "90+")
    rows = [
        [(a["name_ar"] or a["name_en"]) if req.ar else a["name_en"], (ar_payment_terms(a["payment_terms"]) if req.ar else a["payment_terms"])]
        + [f"{a['buckets'][k]:.2f}" for k in buckets] + [f"{a['balance_due']:.2f}"]
        for a in aging
    ]
    if aging:
        rows.append([req.total_label(), ""] + [_money(_sum(D(a["buckets"][k]) for a in aging)) for k in buckets]
                    + [_money(_sum(D(a["balance_due"]) for a in aging))])
    headers = ["Supplier", "Payment Terms", "Not due (EGP)", "1-30 days (EGP)", "31-60 days (EGP)", "61-90 days (EGP)", "90+ days (EGP)", "Total Due (EGP)"]
    return Sheet(headers, rows, money_cols=[2, 3, 4, 5, 6, 7], text_cols=[1])

"""Audit trail viewer and export."""
from datetime import date, datetime, timedelta
from typing import Optional
from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.core.database import get_db
from app.core.guards import export_guard_dependency
from app.models import AuditLog, User
from app.shared.search import escape_like, normalize_query
from app.core.security import log_audit, require_roles
from app.shared.services import build_excel_report, sanitize_csv_cell

router = APIRouter()


AUDIT_GROUPS = {
    "sales": ("SALE_",),
    "refunds": ("SALE_REFUNDED", "SALE_RETURN"),
    "shifts": ("SHIFT_",),
    "prices": ("MEDICINE_PRICE",),
    "staff": ("USER_", "PASSWORD_", "LOGIN_"),
    "sessions": ("SESSION_",),
    "cashouts": ("SHIFT_CASH_OUT",),
    "money": ("EXPENSE_", "SUPPLIER_PAYMENT", "SUPPLIER_RETURN", "PO_", "ADVANCE_", "PAYROLL_BONUS"),
    "drivers": ("DRIVER_",),
    "attendance": ("ATTENDANCE_",),
    "denied": ("ACCESS_DENIED",),
}


def _audit_filtered_query(
    db: Session,
    action: Optional[str],
    group: Optional[str],
    username: Optional[str],
    severity: Optional[str],
    q: Optional[str],
    date_from: Optional[date],
    date_to: Optional[date],
    branch_id: Optional[int],
    before_id: Optional[int],
    session_id: Optional[int] = None,
):
    qry = db.query(AuditLog)
    if action:
        qry = qry.filter(AuditLog.action == action)
    if group:
        if group not in AUDIT_GROUPS:
            raise ApiError(400, "audit_group_invalid", "Unknown group")
        qry = qry.filter(or_(*[AuditLog.action.like(p + "%") for p in AUDIT_GROUPS[group]]))
    if username:
        qry = qry.filter(AuditLog.username == username)
    if session_id is not None:
        qry = qry.filter(AuditLog.session_id == session_id)
    if severity:
        qry = qry.filter(AuditLog.severity == severity)
    q = normalize_query(q)
    if q:
        like = f"%{escape_like(q)}%"
        qry = qry.filter((AuditLog.details.ilike(like, escape="\\")) | (AuditLog.entity_id == q))
    if date_from:
        qry = qry.filter(AuditLog.created_at >= datetime.combine(date_from, datetime.min.time()))
    if date_to:
        qry = qry.filter(AuditLog.created_at < datetime.combine(date_to + timedelta(days=1), datetime.min.time()))
    if branch_id:
        qry = qry.outerjoin(User, AuditLog.user_id == User.id).filter(
            or_(AuditLog.branch_id == branch_id, and_(AuditLog.branch_id.is_(None), User.branch_id == branch_id))
        )
    if before_id:
        qry = qry.filter(AuditLog.id < before_id)
    return qry.order_by(AuditLog.id.desc())


@router.get("/api/security/audit-logs")
def list_audit_logs(
    limit: int = Query(default=80, ge=1, le=250),
    action: Optional[str] = Query(default=None, max_length=80),
    group: Optional[str] = Query(default=None, max_length=20),
    username: Optional[str] = Query(default=None, max_length=60),
    severity: Optional[str] = Query(default=None, pattern="^(info|warning|error|critical)$"),
    q: Optional[str] = Query(default=None, max_length=80),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    session_id: Optional[int] = Query(default=None),
    before_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    logs = _audit_filtered_query(db, action, group, username, severity, q, date_from, date_to, branch_id, before_id, session_id).limit(limit).all()
    return [
        {
            "id": l.id,
            "username": l.username,
            "session_id": l.session_id,
            "branch_id": l.branch_id,
            "action": l.action,
            "entity_type": l.entity_type,
            "entity_id": l.entity_id,
            "details": l.details,
            "ip_address": l.ip_address,
            "severity": l.severity,
            "created_at": l.created_at.isoformat(),
        }
        for l in logs
    ]


@router.get("/api/security/audit-logs/verify")
def verify_audit_logs(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Replay the audit hash chain: any edit, delete or reorder of a sealed row fails the check.
    Rows from before migration 0020 are unsealed and reported as legacy. Owner only."""
    from app.core.audit_integrity import verify_audit_chain
    return verify_audit_chain(db)


@router.get("/api/security/audit-logs/export")
def export_audit_logs(
    fmt: str = Query(default="csv", pattern="^(csv|xlsx)$"),
    lang: str = Query(default="en", pattern="^(en|ar)$"),
    action: Optional[str] = Query(default=None, max_length=80),
    group: Optional[str] = Query(default=None, max_length=20),
    username: Optional[str] = Query(default=None, max_length=60),
    severity: Optional[str] = Query(default=None, pattern="^(info|warning|error|critical)$"),
    q: Optional[str] = Query(default=None, max_length=80),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    session_id: Optional[int] = Query(default=None),
    limit: int = Query(default=5000, ge=1, le=20000),
    request: Request = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
    _guard: None = Depends(export_guard_dependency)):
    """Download the audit trail (same filters as the viewer) as CSV or Excel. Admin only."""
    logs = _audit_filtered_query(db, action, group, username, severity, q, date_from, date_to, branch_id, None, session_id).limit(limit).all()
    # Reading the audit trail in bulk is itself worth a trace (who, which format, how many rows).
    log_audit(db, "AUDIT_LOG_EXPORTED", "system", "", f"{current_user.username} exported the audit log as {fmt}: {len(logs)} rows", user=current_user, request=request)
    db.commit()
    ar = lang == "ar"
    sev_labels = {"info": "معلومة", "warning": "تحذير", "error": "خطأ", "critical": "حرج"}
    headers = (
        ["التاريخ", "المستخدم", "الإجراء", "النوع", "العنصر", "الخطورة", "التفاصيل", "IP", "الجلسة", "الفرع"]
        if ar
        else ["Date", "User", "Action", "Entity Type", "Entity ID", "Severity", "Details", "IP", "Session", "Branch"]
    )
    rows = [
        [
            l.created_at.strftime("%Y-%m-%d %H:%M:%S"),
            l.username,
            l.action,
            l.entity_type,
            l.entity_id,
            (sev_labels.get(l.severity, l.severity) if ar else l.severity),
            l.details,
            l.ip_address,
            l.session_id if l.session_id is not None else "",
            l.branch_id if l.branch_id is not None else "",
        ]
        for l in logs
    ]
    if not rows:
        rows = [["لا توجد سجلات" if ar else "No records found"] + [""] * (len(headers) - 1)]
    if fmt == "xlsx":
        data = build_excel_report("سجل التدقيق" if ar else "audit_log", headers, rows, lang=lang, text_cols=[0, 1, 2, 3, 4, 7])
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=pharmacore_audit_log.xlsx"},
        )
    lines = [",".join('"' + str(sanitize_csv_cell(h)).replace('"', '""') + '"' for h in headers)]
    for r in rows:
        lines.append(",".join('"' + str(sanitize_csv_cell(c)).replace('"', '""') + '"' for c in r))
    data = ("\ufeff" + "\n".join(lines)).encode("utf-8")
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=pharmacore_audit_log.csv"},
    )

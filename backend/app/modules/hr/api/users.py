"""Employees and user accounts: list, create, edit, permissions, salary history."""
from typing import Optional
import json
from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.core.concurrency import PRECONDITION_DETAIL, if_match_ok, make_etag
from app.core.errors import ApiError
from app.core.database import WRITE_LOCK, get_db
from app.models import Branch, SalaryHistory, Sale, User
from app.core.permissions import (
    OVERRIDE_KEYS,
    OWNER_ROLES,
    PAGE_PREFIX,
    is_owner,
    parse_override_list,
    permissions_for,
    valid_role,
)
from app.schemas import PermissionOverridesUpdate, UserCreate, UserUpdate
from app.core.security import hash_password, log_audit, require_capability
from app.shared.services import D, money_float

router = APIRouter()


EMPLOYMENT_FIELDS = ("hire_date", "termination_date", "contract_type", "contract_end_date", "contract_notes", "insured_salary")


def employment_view(u: User, viewer: User) -> dict:
    """Hire/termination dates and contract terms are owner-only; everyone else gets empty values."""
    if not is_owner(viewer):
        return {"hire_date": None, "termination_date": None, "contract_type": "", "contract_end_date": None, "contract_notes": "",
                "insured_salary": None}
    return {
        "insured_salary": money_float(D(u.insured_salary)) if u.insured_salary is not None else None,
        "hire_date": u.hire_date.isoformat() if u.hire_date else None,
        "termination_date": u.termination_date.isoformat() if u.termination_date else None,
        "contract_type": u.contract_type or "",
        "contract_end_date": u.contract_end_date.isoformat() if u.contract_end_date else None,
        "contract_notes": u.contract_notes or "",
    }


@router.get("/api/users")
def list_users(
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("view_staff")),
):
    q = db.query(User).options(joinedload(User.branch))
    if not is_owner(current_user) and current_user.branch_id:
        q = q.filter(User.branch_id == current_user.branch_id)  # a shift manager sees his own branch only
    users = q.order_by(User.id.asc()).offset(offset).limit(limit).all()
    out = []
    # one grouped query for the page instead of one per user
    stats = {
        uid: (n, total)
        for uid, n, total in db.query(Sale.cashier_id, func.count(Sale.id), func.coalesce(func.sum(Sale.total_amount), 0.0))
        .filter(Sale.cashier_id.in_([u.id for u in users]), Sale.status == "completed")
        .group_by(Sale.cashier_id).all()
    } if users else {}
    for u in users:
        sales_stats = stats.get(u.id, (0, 0.0))
        out.append(
            {
                "id": u.id,
                "username": u.username,
                "full_name_en": u.full_name_en,
                "full_name_ar": u.full_name_ar,
                "email": u.email,
                "phone": u.phone,
                "role": u.role,
                "branch_id": u.branch_id,
                "branch_name_en": u.branch.name_en if u.branch else "",
                "branch_name_ar": u.branch.name_ar if u.branch else "",
                "salary": u.salary if is_owner(current_user) else 0.0,
                "allowance": (u.allowance or 0.0) if is_owner(current_user) else 0.0,
                "shift_schedule": u.shift_schedule,
                "weekly_off": u.weekly_off or "Friday",
                "overtime_limit_hours": u.overtime_limit_hours if is_owner(current_user) else None,
                "overtime_multiplier": u.overtime_multiplier if is_owner(current_user) else None,
                "is_active": u.is_active,
                "etag": user_etag(u),
                **employment_view(u, current_user),
                # Flags a non-admin account without a branch so the owner can fix it from the staff page.
                "needs_branch": u.branch_id is None and not is_owner(u),
                "perm_allow": sorted(parse_override_list(u.perm_allow)),
                "perm_deny": sorted(parse_override_list(u.perm_deny)),
                "last_login": u.last_login.isoformat() if u.last_login else None,
                "has_pin": bool(u.pin_hash),
                "sales_count": int(sales_stats[0] or 0),
                "sales_total": money_float(D(sales_stats[1] or 0)) if is_owner(current_user) else 0.0,
            }
        )
    return out


@router.post("/api/users")
def create_user(
    payload: UserCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
):
    if db.query(User).filter(func.lower(User.username) == payload.username.strip().lower()).first():
        raise ApiError(400, "username_taken", "Username already exists.")
    if not valid_role(payload.role):
        raise ApiError(400, "role_invalid", "Unknown role.")
    if payload.branch_id is not None:
        br = db.query(Branch).filter(Branch.id == payload.branch_id).first()
        if not br:
            raise ApiError(400, "branch_not_found", "Branch not found.")
        if not br.is_active:
            raise ApiError(400, "branch_inactive", "هذا الفرع موقوف. فعّله أولاً قبل إضافة موظفين له. (Branch is deactivated.)")
    # manage_staff is scoped: only the owner creates owner accounts or works across branches.
    # A non-owner manager creates staff inside his own branch only.
    branch_id = payload.branch_id
    if not is_owner(current_user):
        if current_user.branch_id is None:
            raise ApiError(403, "branch_forbidden", "تقدر تنشئ موظفين في فرعك فقط.")
        if payload.salary:
            raise ApiError(403, "owner_only", "فقط المالك يقدر يحدد المرتب.")
        if payload.insured_salary is not None:
            raise ApiError(403, "owner_only", "فقط المالك يقدر يحدد المرتب.")
        if payload.allowance:
            raise ApiError(403, "owner_only", "فقط المالك يقدر يحدد البدل.")
        if payload.role in ("admin", "owner"):
            raise ApiError(403, "owner_only", "فقط المالك يقدر ينشئ حساب مالك.")
        if branch_id is not None and branch_id != current_user.branch_id:
            raise ApiError(403, "branch_forbidden", "تقدر تنشئ موظفين في فرعك فقط.")
        branch_id = current_user.branch_id
    elif payload.role not in ("admin", "owner") and branch_id is None:
        # Owner decision: a non-admin account must always belong to a branch.
        raise ApiError(400, "branch_required", "يجب اختيار الفرع لهذا الدور قبل إنشاء الحساب.")
    u = User(
        username=payload.username.strip(),
        password_hash=hash_password(payload.password),
        full_name_en=payload.full_name_en.strip(),
        full_name_ar=payload.full_name_ar.strip(),
        email=payload.email.strip(),
        phone=payload.phone.strip(),
        role=payload.role,
        branch_id=branch_id,
        salary=money_float(D(payload.salary)),
        insured_salary=money_float(D(payload.insured_salary)) if payload.insured_salary is not None else None,
        allowance=money_float(D(payload.allowance)),
        shift_schedule=payload.shift_schedule,
        weekly_off=payload.weekly_off,
    )
    db.add(u)
    db.flush()
    if u.salary:
        db.add(SalaryHistory(user_id=u.id, old_salary=None, new_salary=u.salary, reason="Starting salary", changed_by=current_user.id))
    log_audit(db, "USER_CREATED", "user", str(u.id), f"Created user {u.username} ({u.role}), branch {u.branch_id}, salary {u.salary or 0}", user=current_user)
    db.commit()
    return {"id": u.id, "username": u.username}


@router.get("/api/users/{user_id}/salary-history")
def salary_history(
    user_id: int,
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
):
    if not is_owner(current_user):
        raise ApiError(403, "owner_only", "فقط المالك يقدر يشوف تاريخ المرتبات.")
    if not db.query(User.id).filter(User.id == user_id).first():
        raise ApiError(404, "user_not_found", "User not found.")
    rows = db.query(SalaryHistory).filter(SalaryHistory.user_id == user_id).order_by(SalaryHistory.id.desc()).offset(offset).limit(limit).all()
    names = {x.id: x.username for x in db.query(User).filter(User.id.in_({r.changed_by for r in rows if r.changed_by})).all()} if rows else {}
    return [
        {"id": r.id, "old_salary": r.old_salary, "new_salary": r.new_salary, "reason": r.reason or "",
         "changed_by": names.get(r.changed_by, ""), "changed_at": r.changed_at.isoformat() if r.changed_at else None}
        for r in rows
    ]


_USER_EDITABLE = ("full_name_en", "full_name_ar", "email", "phone", "role", "branch_id", "salary", "shift_schedule", "weekly_off",
                  "overtime_limit_hours", "overtime_multiplier", "is_active", "hire_date", "termination_date", "contract_type",
                  "contract_end_date", "contract_notes", "insured_salary", "allowance")


def user_etag(u: User) -> str:
    return make_etag(u, _USER_EDITABLE)


@router.put("/api/users/{user_id}")
def update_user(
    user_id: int,
    payload: UserUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
    if_match: Optional[str] = Header(default=None),
):
    with WRITE_LOCK:  # tag check and write are one step (row lock on PostgreSQL, process lock on SQLite)
        return _update_user_locked(user_id, payload, db, current_user, if_match)


def _check_user_edit_allowed(db: Session, u: User, data: dict, current_user: User) -> None:
    """Role, branch and ownership rules for editing another account; raises ApiError."""
    if "role" in data and not valid_role(data["role"]):
        raise ApiError(400, "role_invalid", "Unknown role.")
    if "branch_id" in data and data["branch_id"] is None and not is_owner(data.get("role", u.role)):
        raise ApiError(400, "branch_required", "يجب أن يكون لكل حساب غير المالك فرع. (A non-owner account must keep a branch.)")
    if data.get("branch_id") is not None:
        br = db.query(Branch).filter(Branch.id == data["branch_id"]).first()
        if not br:
            raise ApiError(400, "branch_not_found", "Branch not found.")
        if not br.is_active and br.id != u.branch_id:
            raise ApiError(400, "branch_inactive", "هذا الفرع موقوف. فعّله أولاً قبل نقل موظفين له. (Branch is deactivated.)")
    if not is_owner(current_user):
        # A non-owner manager edits only his own branch's staff: never an owner account,
        # never a promotion to owner, never a move to another branch.
        if current_user.branch_id is None or u.branch_id != current_user.branch_id:
            raise ApiError(403, "branch_forbidden", "تقدر تعدل موظفي فرعك فقط.")
        if u.role in ("admin", "owner") or data.get("role") in ("admin", "owner"):
            raise ApiError(403, "owner_only", "فقط المالك يقدر يعدل أو يعين حساب مالك.")
        if data.get("branch_id") is not None and data["branch_id"] != current_user.branch_id:
            raise ApiError(403, "branch_forbidden", "تقدر تنقل الموظف داخل فرعك فقط.")
    # Never leave the pharmacy without an active owner, and never let admins lock themselves out.
    removes_admin = is_owner(u) and (not is_owner(data.get("role", u.role)) or data.get("is_active") is False)
    if removes_admin:
        other_admins = db.query(User).filter(User.role.in_(list(OWNER_ROLES)), User.is_active == True, User.id != u.id).count()
        if other_admins == 0:
            raise ApiError(400, "last_admin_required", "At least one active admin is required.")
    if u.id == current_user.id and (data.get("role", u.role) != u.role or data.get("is_active") is False):
        raise ApiError(400, "self_role_change_forbidden", "You cannot change your own role or deactivate yourself.")


def _check_employment_edit(u: User, data: dict, current_user: User) -> None:
    """Hire/contract fields and overtime terms are owner-only; contract dates must be in order."""
    employment = {k: data[k] for k in EMPLOYMENT_FIELDS if k in data}
    if employment:
        if not is_owner(current_user):
            raise ApiError(403, "owner_only", "فقط المالك يقدر يعدل بيانات التعيين والعقد.")
        hire = employment.get("hire_date", u.hire_date)
        end = employment.get("termination_date", u.termination_date)
        if hire and end and end < hire:
            raise ApiError(400, "employment_dates_invalid", "تاريخ إنهاء الخدمة لا يمكن أن يسبق تاريخ التعيين.")
        cend = employment.get("contract_end_date", u.contract_end_date)
        if hire and cend and cend < hire:
            raise ApiError(400, "employment_dates_invalid", "تاريخ انتهاء العقد لا يمكن أن يسبق تاريخ التعيين.")
    if not is_owner(current_user) and any(data.get(k) is not None for k in ("overtime_limit_hours", "overtime_multiplier")):
        raise ApiError(403, "owner_only", "فقط المالك يقدر يغيّر شروط الأوفرتايم.")


def _audit_user_changes(db: Session, u: User, data: dict, current_user: User, salary_reason: str) -> list[str]:
    """Write the pay/privilege audit rows for this edit (before the values change) and return the change list."""
    watched = ("role", "branch_id", "is_active", "salary", "allowance") + EMPLOYMENT_FIELDS
    changes = [f"{k}: {getattr(u, k)} -> {data[k]}" for k in watched if k in data and getattr(u, k) != data[k]]
    # Pay and privilege changes get their own audit entries (warning level) so they can be found
    # and filtered without reading every USER_UPDATED line.
    if "role" in data and data["role"] != u.role:
        log_audit(db, "USER_ROLE_CHANGED", "user", str(u.id),
                  f"{current_user.username} changed the role of {u.username}: {u.role} -> {data['role']}",
                  user=current_user, severity="warning")
    if "salary" in data and data["salary"] is not None and float(data["salary"]) != float(u.salary or 0):
        log_audit(db, "USER_SALARY_CHANGED", "user", str(u.id),
                  f"{current_user.username} changed the salary of {u.username}: {u.salary or 0} -> {data['salary']}"
                  + (f" ({salary_reason})" if salary_reason else ""),
                  user=current_user, severity="warning")
    if "allowance" in data and data["allowance"] is not None and float(data["allowance"]) != float(u.allowance or 0):
        log_audit(db, "USER_ALLOWANCE_CHANGED", "user", str(u.id),
                  f"{current_user.username} changed the allowance of {u.username}: {u.allowance or 0} -> {data['allowance']}",
                  user=current_user, severity="warning")
    if data.get("is_active") is not None and bool(data["is_active"]) != bool(u.is_active):
        log_audit(db, "USER_REACTIVATED" if data["is_active"] else "USER_DEACTIVATED", "user", str(u.id),
                  f"{current_user.username} {'reactivated' if data['is_active'] else 'deactivated'} {u.username} (branch {u.branch_id}): active {bool(u.is_active)} -> {bool(data['is_active'])}",
                  user=current_user, severity="warning")
    if data.get("branch_id") is not None and data["branch_id"] != u.branch_id:
        log_audit(db, "USER_BRANCH_CHANGED", "user", str(u.id),
                  f"{current_user.username} moved {u.username}: branch {u.branch_id} -> {data['branch_id']}",
                  user=current_user, severity="warning")
    return changes


def _update_user_locked(user_id, payload, db, current_user, if_match):
    u = db.query(User).filter(User.id == user_id).with_for_update().first()
    if not u:
        raise ApiError(404, "user_not_found", "User not found.")
    if not if_match_ok(if_match, user_etag(u)):
        raise ApiError(412, "user_changed_elsewhere", PRECONDITION_DETAIL)
    data = payload.model_dump(exclude_unset=True)
    _check_user_edit_allowed(db, u, data, current_user)
    _check_employment_edit(u, data, current_user)
    pwd = data.pop("password", None)
    if pwd:
        u.password_hash = hash_password(pwd)
        u.token_version = int(u.token_version or 0) + 1  # an admin reset ends the user's earlier sessions too
        u.pin_hash = ""  # and the quick-switch PIN: the person sets a new one
        u.pin_set_at = None
        log_audit(db, "PASSWORD_RESET", "user", str(u.id),
                  f"{current_user.username} reset the password for {u.username}; all sessions and the PIN were ended.",
                  user=current_user, severity="warning")
    salary_reason = (data.pop("salary_reason", None) or "").strip()
    if "salary" in data and data["salary"] is not None and not is_owner(current_user):
        raise ApiError(403, "owner_only", "فقط المالك يقدر يغيّر المرتب.")
    if "allowance" in data and data["allowance"] is not None and not is_owner(current_user):
        raise ApiError(403, "owner_only", "فقط المالك يقدر يغيّر البدل.")
    if "salary" in data and data["salary"] is not None and float(data["salary"]) != float(u.salary or 0):
        db.add(SalaryHistory(user_id=u.id, old_salary=u.salary, new_salary=money_float(D(data["salary"])), reason=salary_reason, changed_by=current_user.id))
    changes = _audit_user_changes(db, u, data, current_user, salary_reason)
    if data.get("is_active") is False and u.is_active:
        # Deactivation ends every earlier token for good, so reactivating later cannot revive one.
        u.token_version = int(u.token_version or 0) + 1
    for k, v in data.items():
        setattr(u, k, v)
    detail = f"Updated user {u.username}" + (": " + "; ".join(changes) if changes else f": {', '.join(sorted(data)) or 'no field changes'}")
    log_audit(db, "USER_UPDATED", "user", str(u.id), detail, user=current_user)
    db.commit()
    return {"id": u.id, "username": u.username, "is_active": u.is_active, "etag": user_etag(u)}


@router.put("/api/users/{user_id}/permissions")
def update_user_permissions(
    user_id: int,
    payload: PermissionOverridesUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
):
    """Per-employee permission overrides on top of the role. Deny beats allow, allow beats the role default."""
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise ApiError(404, "user_not_found", "User not found.")
    if u.id == current_user.id:
        raise ApiError(400, "self_permission_change_forbidden", "You cannot change your own permissions.")
    if not is_owner(current_user) and (u.branch_id != current_user.branch_id or u.role in ("admin", "owner")):
        raise ApiError(403, "branch_forbidden", "تقدر تعدل صلاحيات موظفي فرعك فقط.")
    allow = sorted(set(payload.allow))
    deny = sorted(set(payload.deny))
    unknown = [k for k in allow + deny if k not in OVERRIDE_KEYS]
    if unknown:
        raise ApiError(400, "permission_key_invalid", f"Unknown permission keys: {', '.join(unknown)}")
    if is_owner(u) and "manage_staff" in deny:
        other_admins = db.query(User).filter(User.role.in_(list(OWNER_ROLES)), User.is_active == True, User.id != u.id).count()
        if other_admins == 0:
            raise ApiError(400, "last_admin_required", "The only active admin must keep staff management.")
    if not is_owner(current_user):
        # Nobody hands out more than he holds himself (a branch manager must not grant finance or profit access).
        mine = permissions_for(current_user)
        for key in allow:
            held = (key[len(PAGE_PREFIX):] in mine["pages"]) if key.startswith(PAGE_PREFIX) else bool(mine.get(key))
            if not held:
                raise ApiError(403, "permission_grant_exceeds_own", "تقدر تمنح فقط صلاحيات عندك أنت. (You can only grant permissions you hold.)")
    old_perms = f"allow={_safe_json_list(u.perm_allow)} deny={_safe_json_list(u.perm_deny)}"
    u.perm_allow = json.dumps(allow)
    u.perm_deny = json.dumps(deny)
    log_audit(
        db,
        "PERMISSIONS_UPDATED",
        "user",
        str(u.id),
        f"Permissions for {u.username}: {old_perms} -> allow={allow} deny={deny}",
        user=current_user,
    )
    db.commit()
    return {"id": u.id, "username": u.username, "perm_allow": allow, "perm_deny": deny}


def _safe_json_list(raw) -> list:
    try:
        v = json.loads(raw or "[]")
        return v if isinstance(v, list) else []
    except (TypeError, ValueError):
        return []

"""Shift lifecycle: open, close, reopen, handover, corrections, listings.

Business rules for the drawer live here; the router only binds HTTP to these functions.
Errors are `ApiError` with stable codes (app/core/error_codes.py).
"""
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.core.attribution import current_session_id
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.permissions import (
    can_close_shift,
    can_see_expected_cash,
    can_see_shift_figures,
    is_owner,
)
from app.core.security import log_audit
from app.models import (
    CashOutRequest, Register, Shift, ShiftCorrection, ShiftHandover,
    ShiftMember, User, WorkSession,
)
from app.modules.auth.sessions import close_session, shared_mode_on
from app.modules.finance.period_close import assert_expense_day_open
from app.shared.dedupe import pg_serialize, window_start
from app.shared.services import D, money_float, money_round
from app.modules.pos.shift_read_model import (
    CORRECTION_TYPES, prefetch_shift_lists, resolve_branch, shift_figures, person_name,
    close_slip, shift_out,
)
from app.modules.pos.schemas import ShiftCorrectionIn
from app.schemas import ShiftClose, ShiftHandoverIn, ShiftOpen, ShiftReopen

def branch_registers(db: Session, branch_id: int, active_only: bool = False) -> list:
    q = db.query(Register).filter(Register.branch_id == branch_id)
    if active_only:
        q = q.filter(Register.is_active == True)  # noqa: E712
    return q.order_by(Register.id).all()


def default_register(db: Session, branch_id: int):
    """The drawer a branch uses when the caller does not name one. A branch that never added a register gets
    a "Main" one on first use, so a single-drawer shop never notices registers exist."""
    regs = branch_registers(db, branch_id, active_only=True)
    if regs:
        return regs[0] if len(regs) == 1 else None
    reg = Register(branch_id=branch_id, name="Main", is_active=True)
    db.add(reg)
    db.flush()
    return reg


def resolve_register(db: Session, branch_id: int, register_id):
    """Which drawer the caller means: the one they named, or the branch's only one. A branch that runs several
    drawers has to say which one."""
    if register_id:
        reg = db.query(Register).filter(Register.id == register_id, Register.branch_id == branch_id).first()
        if not reg:
            raise ApiError(
                404,
                "register_not_found",
                "مفيش درج بالرقم ده في الفرع: حدّث قائمة الدرج واختار درج تاني. "
                "(No such drawer in this branch.)"
            )
        if not reg.is_active:
            raise ApiError(
                400,
                "register_inactive",
                "الدرج ده متوقف: شغّله من إعدادات الدرج أو اختار درج تاني. "
                "(This drawer is deactivated.)"
            )
        return reg
    reg = default_register(db, branch_id)
    if reg is None:
        raise ApiError(
            400,
            "register_required",
            "الفرع ده فيه أكتر من درج: اختار الدرج اللي الوردية دي عليه. "
            "(This branch has more than one drawer. Choose the drawer for this shift.)"
        )
    return reg


def last_closed_shift(db: Session, register_id: int):
    """The last count of this drawer, so the next opener starts from what is really in the till."""
    return (
        db.query(Shift)
        .options(joinedload(Shift.closer))
        .filter(Shift.register_id == register_id, Shift.status == "closed", Shift.counted_cash.isnot(None))
        .order_by(Shift.closed_at.desc(), Shift.id.desc())
        .first()
    )


def last_closed_out(db: Session, register_id: int):
    """What the last person counted in this drawer, who counted it and when. None before the first close."""
    shift = last_closed_shift(db, register_id)
    if shift is None:
        return None
    return {
        "shift_id": shift.id,
        "counted_cash": money_float(D(shift.counted_cash)),
        "closed_at": shift.closed_at.isoformat() if shift.closed_at else None,
        "closed_by": person_name(shift.closer),
    }


def float_notice(opening_cash, previous: Optional[dict]):
    """A non-blocking notice when the drawer is opened at a different figure than it was last counted at: the
    float may have been taken to the safe, so the shift still opens, but the two figures are named."""
    if previous is None:
        return None
    gap = money_float(money_round(D(opening_cash) - D(previous["counted_cash"])))
    if abs(gap) < 0.01:
        return None
    return {
        "opening_cash": money_float(D(opening_cash)),
        "last_counted_cash": previous["counted_cash"],
        "difference": gap,
        "last_closed_at": previous["closed_at"],
        "last_closed_by": previous["closed_by"],
        "last_closed_shift_id": previous["shift_id"],
        "blocking": False,
    }


def open_shift_for(db: Session, branch_id: int, current_user: User, lock: bool = False):
    """The open drawer a sale, return or payment belongs to.

    One drawer open in the branch: that one, exactly as before. Several: the drawer this user is working in
    (a person cannot be in two open shifts at once). Nobody to attribute it to means the caller has to pick.
    """
    q = db.query(Shift).filter(Shift.branch_id == branch_id, Shift.status == "open")
    if lock:
        q = q.with_for_update()
    rows = q.order_by(Shift.id).all()
    if not rows:
        raise ApiError(
            409,
            "shift_required",
            "مفيش وردية مفتوحة على الفرع ده: افتح وردية على درج الأول، وبعدين ابدأ البيع. "
            "(Open a shift for this branch before recording a sale.)",
        )
    if len(rows) == 1:
        return rows[0]
    mine = [s for s in rows if any(m.user_id == current_user.id for m in s.members)]
    if len(mine) == 1:
        return mine[0]
    raise ApiError(
        409,
        "shift_ambiguous",
        "في أكتر من درج مفتوح في الفرع ومش واضح أنهي واحد ليك: اختار درج انت عضو فيه أو اقفل واحد منهم. "
        "(More than one drawer is open in this branch. Work from a drawer you are a member of, or close one.)",
    )


def list_registers(db: Session, current_user: User, branch_id: Optional[int]) -> list:
    """The drawers of a branch with the shift open on each one. A branch that never added one gets "Main"."""
    bid = resolve_branch(current_user, branch_id, db)
    if not branch_registers(db, bid):
        default_register(db, bid)
        db.commit()
    out = []
    for reg in branch_registers(db, bid):
        open_row = db.query(Shift.id).filter(Shift.register_id == reg.id, Shift.status == "open").first()
        out.append({"id": reg.id, "branch_id": reg.branch_id, "name": reg.name, "is_active": bool(reg.is_active),
                    "open_shift_id": open_row[0] if open_row else None})
    return out


def create_register(db: Session, current_user: User, payload) -> dict:
    """Owner only: add a drawer to a branch (two counters, a second window). Nothing changes for a branch that
    keeps one drawer."""
    if not is_owner(current_user):
        raise ApiError(
            403,
            "register_forbidden",
            "إضافة درج جديد للمالك بس: كلّم المالك يضيفه. "
            "(Only the owner can add a cash drawer.)"
        )
    bid = resolve_branch(current_user, payload.branch_id, db)
    name = " ".join((payload.name or "").split())[:60].strip()  # what is stored is what is compared
    if len(name) < 1:
        raise ApiError(
            400,
            "register_name_required",
            "الدرج الجديد محتاج اسم: اكتب اسم الدرج. "
            "(Give the drawer a name.)"
        )
    # names are compared without case: "Main" and "MAIN" read as the same drawer in the list, the shift card and
    # the close slip, so a second one is refused
    if db.query(Register).filter(Register.branch_id == bid, func.lower(Register.name) == name.lower()).first():
        raise ApiError(
            409,
            "register_name_taken",
            f"في درج اسمه {name} في الفرع ده بالفعل: اختار اسم تاني. "
            f"(A drawer called {name} already exists in this branch.)"
        )
    reg = Register(branch_id=bid, name=name, is_active=True)
    db.add(reg)
    db.flush()  # the audit row names the drawer it created, so it needs the id
    log_audit(db, "REGISTER_CREATED", "register", str(reg.id), f"Drawer {reg.name}", user=current_user)
    db.commit()
    db.refresh(reg)
    return {"id": reg.id, "branch_id": reg.branch_id, "name": reg.name, "is_active": bool(reg.is_active),
            "open_shift_id": None}


def user_holds_drawer(db: Session, shift: Shift, current_user: User) -> bool:
    """Who holds a drawer: the owner, or the person who opened it or a member of the shift. Once the drawer has been
    handed over, only the person holding it (the responsible member) or the owner, so the person who handed it over
    cannot count or spend from a till they no longer hold."""
    if is_owner(current_user):
        return True
    member_ids = {m.user_id for m in shift.members}
    responsible = next((m.user_id for m in shift.members if m.is_responsible), None)
    handed_over = db.query(ShiftHandover.id).filter(ShiftHandover.shift_id == shift.id).first() is not None
    return (current_user.id == shift.opened_by or current_user.id in member_ids) and (not handed_over or current_user.id == responsible)


def open_drawer_or_none(db: Session, branch_id: int, current_user: User):
    """The drawer that clearly owns this money, or None. Used to tag rows that are allowed without a drawer
    (an expense paid from the office, a card payment): a tag is a bonus, never a new refusal."""
    try:
        return open_shift_for(db, branch_id, current_user)
    except ApiError:
        return None


def closed_view(db, shift, current_user, ended, fig=None):
    fig = fig or shift_figures(db, shift)
    out = shift_out(db, shift, current_user)
    owner = can_see_expected_cash(current_user)
    slip = close_slip(db, shift, fig, person_name(current_user), owner)
    if owner:  # the owner's copy carries the expected cash and the variance; the closer's copy never does
        return {**out, "slip": slip, "sessions_ended": ended}
    return {"id": shift.id, "status": "closed", "closed_at": out["closed_at"], "invoices": fig["invoices"], "slip": slip, "sessions_ended": ended}


def correction_out(c: ShiftCorrection) -> dict:
    return {
        "id": c.id,
        "shift_id": c.shift_id,
        "correction_type": c.correction_type,
        "adjustment_amount": money_float(D(c.adjustment_amount)),
        "reason": c.reason,
        "created_by": person_name(c.creator),
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


def current_shift(db: Session, current_user: User, branch_id: Optional[int]):
    bid = resolve_branch(current_user, branch_id, db)
    rows = (
        db.query(Shift).options(joinedload(Shift.branch), joinedload(Shift.register), joinedload(Shift.opener),
                                joinedload(Shift.closer), joinedload(Shift.members).joinedload(ShiftMember.user))
        .filter(Shift.branch_id == bid, Shift.status == "open").order_by(Shift.id).all()
    )
    mine = [s for s in rows if any(m.user_id == current_user.id for m in s.members)]
    shift = mine[0] if len(mine) == 1 else (rows[0] if len(rows) == 1 else None)
    return {"branch_id": bid, "shift": shift_out(db, shift, current_user) if shift else None,
            "can_open": can_close_shift(current_user),
            # what each drawer was last counted at: the opener confirms a figure instead of remembering one
            "registers": [{"id": r.id, "name": r.name, "is_active": bool(r.is_active),
                           "last_closed": last_closed_out(db, r.id)} for r in branch_registers(db, bid)],
            "open_shifts": [{"id": s.id, "register_id": s.register_id,
                             "register_name": s.register.name if s.register else "",
                             "opened_by": person_name(s.opener),
                             "opened_at": s.opened_at.isoformat() if s.opened_at else None}
                            for s in rows]}


def open_shift(db: Session, current_user: User, payload: ShiftOpen):
    if not can_close_shift(current_user):
        raise ApiError(
            403,
            "shift_open_forbidden",
            "مش مسموح لك تفتح وردية: افتحها من حساب مدير الفرع أو صاحب الصيدلية. "
            "(Permission denied. You do not have permission to open a shift.)",
        )
    bid = resolve_branch(current_user, payload.branch_id, db)
    with WRITE_LOCK:
        # WRITE_LOCK only covers one process; on PostgreSQL with several workers two opens could both pass the
        # "no open shift" check, so serialize per branch with a transaction-scoped advisory lock too.
        pg_serialize(db, f"shift-open:{bid}", "drawer", bid)
        register = resolve_register(db, bid, payload.register_id)
        if db.query(Shift.id).filter(Shift.register_id == register.id, Shift.status == "open").first():
            raise ApiError(
                400,
                "shift_already_open",
                f"الدرج {register.name} عليه وردية مفتوحة بالفعل: اقفلها قبل ما تفتح غيرها. "
                f"(The drawer {register.name} already has an open shift.)",
            )
        member_ids = list(dict.fromkeys([current_user.id] + list(payload.member_ids)))
        staff = db.query(User).filter(User.id.in_(member_ids)).all()
        if len(staff) != len(member_ids):
            raise ApiError(
                400,
                "staff_not_found",
                "الموظف ده مش موجود في الفرع: اختار موظف من القائمة اللي على الشاشة. "
                "(Unknown staff member.)"
            )
        for u in staff:
            if not u.is_active:
                raise ApiError(400, "staff_inactive", f"{u.username} is deactivated.")
            if u.branch_id and u.branch_id != bid:
                raise ApiError(
                    400,
                    "staff_wrong_branch",
                    f"{u.username} تابع لفرع تاني: شيله من الوردية أو كلّم المالك ينقله للفرع ده. "
                    f"({u.username} belongs to another branch.)"
                )
        busy = (
            db.query(ShiftMember, Shift).join(Shift, Shift.id == ShiftMember.shift_id)
            .filter(Shift.status == "open", ShiftMember.user_id.in_(member_ids)).first()
        )
        if busy:
            who = db.query(User).filter(User.id == busy[0].user_id).first()
            raise ApiError(
                400,
                "staff_in_open_shift",
                f"{who.username} عليه وردية مفتوحة بالفعل: اقفل ورديته الأول أو شيله من الوردية دي. "
                f"({who.username} is already in an open shift.)"
            )
        shift = Shift(branch_id=bid, register_id=register.id, opened_by=current_user.id,
                      opened_session_id=current_session_id(), opened_at=clock.now(),
                      opening_cash=money_float(D(payload.opening_cash)), status="open")
        shift.members = [ShiftMember(user_id=u.id, is_responsible=(u.id == current_user.id)) for u in staff]
        db.add(shift)
        db.flush()
        log_audit(db, "SHIFT_OPENED", "shift", str(shift.id),
                  f"Drawer {register.name}, opening cash {shift.opening_cash:.2f}, staff {len(shift.members)}", user=current_user)
        db.commit()
    db.refresh(shift)
    out = shift_out(db, shift, current_user)
    notice = float_notice(payload.opening_cash, last_closed_out(db, register.id))
    if notice:
        out["float_notice"] = notice
    return out


def close_shift(db: Session, current_user: User, shift_id: int, payload: ShiftClose):
    if not can_close_shift(current_user):
        raise ApiError(
            403,
            "shift_close_forbidden",
            "مش مسموح لك تقفل الوردية: يقفلها اللي فتحها أو المدير. (You are not allowed to close the "
            "shift.)",
        )
    with WRITE_LOCK:
        shift = db.query(Shift).filter(Shift.id == shift_id).with_for_update().first()
        if not shift:
            raise ApiError(
                404,
                "shift_not_found",
                "مفيش وردية بالرقم ده: حدّث قائمة الورديات واختار الوردية من الشاشة من تاني. "
                "(Shift not found.)"
            )
        if not is_owner(current_user) and current_user.branch_id and shift.branch_id != current_user.branch_id:
            raise ApiError(
                403,
                "shift_wrong_branch",
                "الوردية دي تابعة لفرع تاني: سجّل دخول من الفرع الصح أو كلّم المالك. "
                "(This shift belongs to another branch.)"
            )
        if shift.status != "open":
            # The same closer sending the same count again within seconds is a double-click: show the slip again.
            if (shift.closed_by == current_user.id and shift.closed_at and shift.closed_at >= window_start()
                    and abs(float(shift.counted_cash or 0) - float(payload.counted_cash)) < 0.005):
                return closed_view(db, shift, current_user, [])
            raise ApiError(
                400,
                "shift_closed",
                "الوردية دي مقفولة خلاص: افتح وردية جديدة قبل ما تكمل. (This shift is already closed.)",
            )
        # Who holds this drawer: the person who opened it, a member of this shift (after a handover, the person
        # holding it), or the owner counting it closed deliberately with a written reason. Anyone else counting it
        # would record a cash difference on a till they never touched.
        member_ids = {m.user_id for m in shift.members}
        owner_outside = (is_owner(current_user) and current_user.id != shift.opened_by
                         and current_user.id not in member_ids)
        # once the drawer has been handed over, only the person holding it (or the owner) may close it, so the
        # person who handed it over cannot count a till they no longer hold
        if not user_holds_drawer(db, shift, current_user):
            log_audit(db, "SHIFT_CLOSE_REFUSED", "shift", str(shift.id),
                      f"{current_user.username} tried to close a drawer they do not hold.",
                      user=current_user, severity="warning")
            db.commit()
            raise ApiError(
                403,
                "shift_not_your_drawer",
                "الدرج ده مش درجك: اللي بيقفله هو اللي فتحه، أو عضو في الوردية، أو المالك بسبب مكتوب. "
                "(Only the opener, a member of this shift, or the owner with a reason can count this drawer "
                "closed.)",
            )
        close_reason = (payload.close_reason or "").strip()
        if owner_outside and len(close_reason) < 5:
            # its own code: the page has to tell "this is someone else's drawer" apart from "the count does not
            # match", because the two ask for different reasons
            raise ApiError(
                409,
                "close_reason_required",
                "بتقفل درج حد تاني: اكتب سبب الإقفال (خمس حروف على الأقل). "
                "(close_reason_required: you are closing someone else's drawer, write the reason.)",
            )
        shift.closed_at = clock.now()
        fig = shift_figures(db, shift)
        counted = D(payload.counted_cash)
        expected = D(fig["expected_cash"])
        shift.expected_cash = money_float(expected)
        shift.counted_cash = money_float(counted)
        diff = money_float(money_round(counted - expected))
        reason = payload.difference_reason.strip()
        if abs(diff) >= 0.01 and len(reason) < 3:
            db.rollback()
            raise ApiError(409, "reason_required", "reason_required: the drawer does not match, write the reason.")
        shift.difference = diff
        shift.difference_reason = reason
        shift.last_closed_expected_cash = shift.last_closed_counted_cash = shift.last_closed_difference = None
        shift.closed_by = current_user.id
        shift.closed_session_id = current_session_id()
        shift.status = "closed"
        shift.notes = payload.notes.strip()
        for pend in db.query(CashOutRequest).filter(CashOutRequest.shift_id == shift.id, CashOutRequest.status == "pending").all():
            pend.status = "expired"
            pend.decided_at = clock.now()
            log_audit(db, "SHIFT_CASH_OUT_REQUEST_EXPIRED", "cash_out_request", str(pend.id),
                      f"Shift {shift.id} closed while {pend.amount:.2f} EGP ({pend.description}) was still waiting. It was not counted as paid out.",
                      user=current_user, severity="warning")
        ended: list = []
        if shared_mode_on(db):
            # the work day of the other members ends with the shift; the person closing keeps their own session
            ids = [m.user_id for m in shift.members if m.user_id != current_user.id]
            if ids:
                for ws in db.query(WorkSession).filter(WorkSession.user_id.in_(ids), WorkSession.status == "open").all():
                    close_session(db, ws, "shift_close", actor=current_user)
                    ended.append(person_name(ws.user) if getattr(ws, "user", None) else person_name(db.query(User).get(ws.user_id)))
        behalf = ""
        if owner_outside:
            opener = db.get(User, shift.opened_by) if shift.opened_by else None
            behalf = f" Closed on behalf of {opener.username if opener else 'the opener'}. Reason: {close_reason}"
        log_audit(db, "SHIFT_CLOSED", "shift", str(shift.id),
                  f"Expected {shift.expected_cash:.2f}, counted {shift.counted_cash:.2f}, difference {shift.difference:.2f}. Reason: {reason}{behalf}",
                  user=current_user, severity="warning" if abs(shift.difference) >= 0.01 else "info")
        db.commit()
    db.refresh(shift)
    return closed_view(db, shift, current_user, ended, fig)


def shift_summary(db: Session, current_user: User, shift_id: int):
    """The printable close summary of a closed shift. The owner's copy adds expected cash, the variance and
    per-person drawer movements; the staff copy (shift-figures roles) shows sales, the payment split, returns,
    top items and the counted cash, never the owner-only money rows."""
    if not can_see_shift_figures(current_user):
        # the message says what the guard allows (see_shift_figures: the owner, shift managers and pharmacists,
        # and anyone the owner grants it to), not a narrower set
        raise ApiError(
            403,
            "shift_owner_only",
            "ملخص الوردية بيطبعه المالك أو مدير الشيفت أو الصيدلي بس: نادي واحد منهم. "
            "(Only the owner, shift managers and pharmacists can print the shift summary.)",
        )
    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise ApiError(
            404,
            "shift_not_found",
            "مفيش وردية بالرقم ده: حدّث قائمة الورديات واختار الوردية من الشاشة من تاني. "
            "(Shift not found.)"
        )
    if not is_owner(current_user) and current_user.branch_id and shift.branch_id != current_user.branch_id:
        raise ApiError(
            403,
            "shift_wrong_branch",
            "الوردية دي تابعة لفرع تاني: سجّل دخول من الفرع الصح أو كلّم المالك. "
            "(This shift belongs to another branch.)"
        )
    if shift.status != "closed":
        raise ApiError(
            400,
            "shift_not_closed",
            "الوردية دي لسه مفتوحة: اقفلها الأول. (The shift is still open.)",
        )
    return close_slip(db, shift, shift_figures(db, shift), person_name(shift.closer), can_see_expected_cash(current_user))


def list_shift_corrections(db: Session, current_user: User, shift_id: int):
    """Corrections recorded on a shift, newest first, with their net effect on the drawer."""
    if not can_see_shift_figures(current_user):
        raise ApiError(
            403,
            "shift_corrections_forbidden",
            "مش مسموح لك تشوف تعديلات الوردية: كلّم المالك. (You are not allowed to see shift corrections.)",
        )
    shift = db.query(Shift).filter(Shift.id == shift_id).first()
    if not shift:
        raise ApiError(
            404,
            "shift_not_found",
            "مفيش وردية بالرقم ده: حدّث قائمة الورديات واختار الوردية من الشاشة من تاني. "
            "(Shift not found.)"
        )
    if not is_owner(current_user) and current_user.branch_id and shift.branch_id != current_user.branch_id:
        raise ApiError(
            403,
            "shift_wrong_branch",
            "الوردية دي تابعة لفرع تاني: سجّل دخول من الفرع الصح أو كلّم المالك. "
            "(This shift belongs to another branch.)"
        )
    rows = (
        db.query(ShiftCorrection)
        .options(joinedload(ShiftCorrection.creator))
        .filter(ShiftCorrection.shift_id == shift.id)
        .order_by(ShiftCorrection.created_at.desc(), ShiftCorrection.id.desc())
        .all()
    )
    net = sum((D(r.adjustment_amount) for r in rows), D(0))
    return {
        "shift_id": shift.id,
        "status": shift.status,
        "count": len(rows),
        "net_adjustment": money_float(net),
        "corrections": [correction_out(r) for r in rows],
    }


def add_shift_correction(db: Session, current_user: User, shift_id: int, payload: ShiftCorrectionIn):
    """Owner only: record an administrative correction on a closed shift.

    The shift's expected/counted/difference figures are never rewritten; the correction is an extra line so the
    books can be explained later without reopening the shift (a reopen unlocks the drawer and clears the count).
    """
    # the owner, not the grantable "see expected cash" capability: a correction rewrites what a closed shift's books
    # say, which is as strong as reopening the drawer (#1218 follow-up)
    if not is_owner(current_user):
        raise ApiError(
            403,
            "shift_owner_only",
            "تعديلات الوردية المقفولة بيسجلها المالك بس: كلّم المالك. "
            "(Only the owner can record corrections on a closed shift.)",
        )
    kind = (payload.correction_type or "cash_adjustment").strip()
    if kind not in CORRECTION_TYPES:
        raise ApiError(
                400,
                "correction_type_invalid",
                f"نوع التعديل مش معروف: استخدم واحد من دول - {', '.join(sorted(CORRECTION_TYPES))}. "
                f"(Unknown correction type. Use one of: {', '.join(sorted(CORRECTION_TYPES))}.)",
            )
    reason = payload.reason.strip()
    if len(reason) < 3:
        raise ApiError(
                400,
                "correction_reason_required",
                "التعديل لازم يكون معاه سبب (٣ حروف على الأقل). (A correction needs a reason (at least 3 "
                "characters).)",
            )
    amount = money_float(D(payload.adjustment_amount))  # what is stored is what is checked: never a silent 0.00
    if abs(amount) < 0.01:
        raise ApiError(400, "amount_too_small", "A correction must change the drawer by at least 0.01.")
    with WRITE_LOCK:
        shift = db.query(Shift).filter(Shift.id == shift_id).with_for_update().first()
        if not shift:
            raise ApiError(
                404,
                "shift_not_found",
                "مفيش وردية بالرقم ده: حدّث قائمة الورديات واختار الوردية من الشاشة من تاني. "
                "(Shift not found.)"
            )
        if not is_owner(current_user) and current_user.branch_id and shift.branch_id != current_user.branch_id:
            raise ApiError(
                403,
                "shift_wrong_branch",
                "الوردية دي تابعة لفرع تاني: سجّل دخول من الفرع الصح أو كلّم المالك. "
                "(This shift belongs to another branch.)"
            )
        if shift.status != "closed":
            raise ApiError(
                400,
                "shift_not_closed",
                "التعديلات بتتعمل على وردية مقفولة بس: اقفل الوردية الأول. "
                "(Corrections apply to closed shifts only. Close the shift first.)",
            )
        assert_expense_day_open(db, shift.opened_at.date() if shift.opened_at else None)  # a frozen month's drawer stays as counted
        pg_serialize(db, f"shift-correction:{shift.id}", "shift", shift.id)
        dup = (db.query(ShiftCorrection)
               .filter(ShiftCorrection.shift_id == shift.id, ShiftCorrection.created_by == current_user.id,
                       ShiftCorrection.correction_type == kind, ShiftCorrection.reason == reason,
                       ShiftCorrection.adjustment_amount == amount, ShiftCorrection.created_at >= window_start())
               .first())
        if dup:  # double-click or retry: report the correction the first request recorded, never double the books
            return correction_out(dup)
        correction = ShiftCorrection(
            shift_id=shift.id,
            branch_id=shift.branch_id,
            correction_type=kind,
            adjustment_amount=amount,
            reason=reason,
            created_by=current_user.id,
            created_at=clock.now(),
        )
        db.add(correction)
        db.flush()
        log_audit(
            db,
            "SHIFT_CORRECTION_ADDED",
            "shift",
            str(shift.id),
            f"{kind} {amount:+.2f} EGP on closed shift #{shift.id}: {reason}. "
            f"Shift figures unchanged (expected {shift.expected_cash}, counted {shift.counted_cash}, difference {shift.difference}).",
            user=current_user,
            severity="warning",
        )
        db.commit()
        db.refresh(correction)
    return correction_out(correction)


def list_shifts(db: Session, current_user: User, branch_id: Optional[int], limit: int):
    q = db.query(Shift).options(joinedload(Shift.branch), joinedload(Shift.register), joinedload(Shift.opener),
                                joinedload(Shift.closer), joinedload(Shift.members).joinedload(ShiftMember.user))
    if not is_owner(current_user) and current_user.branch_id:
        q = q.filter(Shift.branch_id == current_user.branch_id)
    elif branch_id:
        q = q.filter(Shift.branch_id == branch_id)
    rows = q.order_by(Shift.opened_at.desc()).limit(limit).all()
    pre = prefetch_shift_lists(db, rows)
    return [shift_out(db, s, current_user, with_figures=False, pre=pre[s.id]) for s in rows]


def reopen_shift(db: Session, current_user: User, shift_id: int, payload: ShiftReopen):
    """A closed shift is locked. Only the owner can reopen it, with a written reason that is logged."""
    # the owner, not whoever holds the grantable "see expected cash" capability: a reopen unlocks the drawer, voids
    # the live count and takes the day out of balance, which is not what that capability was handed over for
    if not is_owner(current_user):
        raise ApiError(
            403,
            "shift_owner_only",
            "إعادة فتح وردية مقفولة للمالك بس: كلّم المالك. (Only the owner can reopen a closed shift.)",
        )
    with WRITE_LOCK:
        shift = db.query(Shift).filter(Shift.id == shift_id).with_for_update().first()
        if not shift:
            raise ApiError(
                404,
                "shift_not_found",
                "مفيش وردية بالرقم ده: حدّث قائمة الورديات واختار الوردية من الشاشة من تاني. "
                "(Shift not found.)"
            )
        if not is_owner(current_user) and current_user.branch_id and shift.branch_id != current_user.branch_id:
            raise ApiError(
                403,
                "shift_wrong_branch",
                "الوردية دي تابعة لفرع تاني: سجّل دخول من الفرع الصح أو كلّم المالك. "
                "(This shift belongs to another branch.)"
            )
        pg_serialize(db, f"shift-open:{shift.branch_id}", "drawer", shift.branch_id)  # same key as open_shift: a reopen races an open of the same branch
        if shift.status != "closed":
            raise ApiError(
                400,
                "shift_not_closed",
                "الوردية دي مش مقفولة. (This shift is not closed.)",
            )
        assert_expense_day_open(db, shift.opened_at.date() if shift.opened_at else None)  # reopening wipes the count of a month the owner froze
        busy_drawer = db.query(Shift.id).filter(Shift.status == "open", Shift.id != shift.id)
        busy_drawer = busy_drawer.filter(Shift.register_id == shift.register_id) if shift.register_id \
            else busy_drawer.filter(Shift.branch_id == shift.branch_id)
        if busy_drawer.first():
            raise ApiError(
                400,
                "shift_already_open",
                "في وردية تانية مفتوحة على الدرج ده: اقفلها الأول. (Another shift is open on this drawer. "
                "Close it first.)",
            )
        busy = (
            db.query(ShiftMember).join(Shift, Shift.id == ShiftMember.shift_id)
            .filter(Shift.status == "open", ShiftMember.user_id.in_([m.user_id for m in shift.members] or [0])).first()
        )
        if busy:
            raise ApiError(
                400,
                "staff_in_open_shift",
                "في عضو من الوردية دي عليه وردية تانية مفتوحة: اقفلها الأول أو شيله من الوردية دي. "
                "(A member of this shift is already in another open shift.)"
            )
        before = f"expected {shift.expected_cash}, counted {shift.counted_cash}, difference {shift.difference}"
        shift.status = "open"
        shift.closed_at = None
        shift.closed_by = None
        # the drawer is counted again, so the live figures go; the ones it was closed on stay on the row for the
        # day the owner reviews (otherwise the day reads as a drawer that was never counted)
        if shift.counted_cash is not None:  # never overwrite a preserved count with the empty state of a reopen
            shift.last_closed_expected_cash = shift.expected_cash
            shift.last_closed_counted_cash = shift.counted_cash
            shift.last_closed_difference = shift.difference
        shift.expected_cash = shift.counted_cash = shift.difference = None
        shift.reopened_by = current_user.id
        shift.reopened_at = clock.now()
        shift.reopen_reason = payload.reason.strip()
        log_audit(db, "SHIFT_REOPENED", "shift", str(shift.id), f"Reason: {shift.reopen_reason}. Was: {before}",
                  user=current_user, severity="warning")
        db.commit()
    db.refresh(shift)
    return shift_out(db, shift, current_user)


def handover_shift(db: Session, current_user: User, shift_id: int, payload: ShiftHandoverIn):
    """Hand the drawer to the next person without closing the shift. The outgoing person counts blind."""
    if not can_close_shift(current_user):
        raise ApiError(
            403,
            "drawer_forbidden",
            "مش مسموح لك تسلّم الدرج: التسليم بيعمله اللي ماسك الدرج أو المدير. "
            "(You are not allowed to hand over the drawer.)",
        )
    with WRITE_LOCK:
        shift = db.query(Shift).filter(Shift.id == shift_id).with_for_update().first()
        if not shift:
            raise ApiError(
                404,
                "shift_not_found",
                "مفيش وردية بالرقم ده: حدّث قائمة الورديات واختار الوردية من الشاشة من تاني. "
                "(Shift not found.)"
            )
        if not is_owner(current_user) and current_user.branch_id and shift.branch_id != current_user.branch_id:
            raise ApiError(
                403,
                "shift_wrong_branch",
                "الوردية دي تابعة لفرع تاني: سجّل دخول من الفرع الصح أو كلّم المالك. "
                "(This shift belongs to another branch.)"
            )
        if shift.status != "open":
            raise ApiError(
                400,
                "shift_closed",
                "الوردية دي مقفولة. (This shift is closed.)",
            )
        responsible = next((m for m in shift.members if m.is_responsible), None)
        if not is_owner(current_user) and (not responsible or responsible.user_id != current_user.id):
            raise ApiError(
                403,
                "drawer_not_responsible",
                "تسليم الدرج بيعمله اللي مسؤول عنه بس: كلّم المسؤول عن الدرج. "
                "(Only the person responsible for the drawer can hand it over.)",
            )
        if payload.to_user_id == current_user.id:
            raise ApiError(
                400,
                "handover_same_user",
                "اختار شخص تاني ياخد الدرج، مش نفسك. (Choose another person to take the drawer.)",
            )
        nxt = db.query(User).filter(User.id == payload.to_user_id).first()
        if not nxt or not nxt.is_active:
            raise ApiError(
                400,
                "staff_not_found",
                "الموظف ده مش موجود أو متوقف: اختار موظف تاني من القائمة. "
                "(Unknown or deactivated staff member.)"
            )
        if nxt.branch_id and nxt.branch_id != shift.branch_id:
            raise ApiError(
                400,
                "staff_wrong_branch",
                f"{nxt.username} تابع لفرع تاني: اختار موظف تاني أو كلّم المالك ينقله للفرع ده. "
                f"({nxt.username} belongs to another branch.)"
            )
        if not can_close_shift(nxt):
            raise ApiError(
                400,
                "staff_cannot_hold_drawer",
                f"{nxt.username} مش مسموح له يبقى مسؤول عن الدرج: اختار موظف تاني. "
                f"({nxt.username} cannot be responsible for the drawer.)",
            )
        other = (db.query(ShiftMember).join(Shift, Shift.id == ShiftMember.shift_id)
                 .filter(Shift.status == "open", Shift.id != shift.id, ShiftMember.user_id == nxt.id).first())
        if other:
            raise ApiError(
                400,
                "staff_in_open_shift",
                f"{nxt.username} عليه وردية تانية مفتوحة: اقفلها الأول قبل ما تسلّمه الدرج. "
                f"({nxt.username} is already in another open shift.)"
            )
        expected = D(shift_figures(db, shift)["expected_cash"])
        counted = D(payload.counted_cash)
        diff = money_float(money_round(counted - expected))
        reason = payload.difference_reason.strip()
        if abs(diff) >= 0.01 and len(reason) < 3:
            raise ApiError(409, "reason_required", "reason_required: the drawer does not match, write the reason.")
        who = current_user.id
        row = ShiftHandover(shift_id=shift.id, from_user_id=who, to_user_id=nxt.id,
                            counted_cash=money_float(counted), expected_cash=money_float(expected),
                            difference=diff, reason=reason, notes=payload.notes.strip(), created_at=clock.now())
        db.add(row)
        for m in shift.members:
            m.is_responsible = False
        target = next((m for m in shift.members if m.user_id == nxt.id), None)
        if target:
            target.is_responsible = True
        else:
            shift.members.append(ShiftMember(user_id=nxt.id, is_responsible=True))
        db.flush()
        log_audit(db, "SHIFT_HANDOVER", "shift", str(shift.id),
                  f"Drawer handed from user {who} to {nxt.id}. Expected {row.expected_cash:.2f}, counted {row.counted_cash:.2f}, "
                  f"difference {diff:.2f}. Reason: {reason}",
                  user=current_user, severity="warning" if abs(diff) >= 0.01 else "info")
        db.commit()
    db.refresh(shift)
    out = shift_out(db, shift, current_user)
    if not can_see_expected_cash(current_user):
        return {"id": shift.id, "status": "open", "handed_over_to": person_name(nxt), "responsible": out["responsible"]}
    return out

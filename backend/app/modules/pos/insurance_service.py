"""Insurance and company accounts: profiles, customer policies, the claim on each sale, statements and settlements.

Coverage base: the invoice total (after discounts and tax). The company pays pct% of it, capped by the policy's
per-invoice limit; the customer pays the rest. The split is frozen on the sale (SaleClaim), so a later change to a
policy never moves an old invoice."""
from datetime import date, datetime, time, timedelta
from typing import Optional

from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload, selectinload

from decimal import Decimal
from app.core import clock
from app.core.concurrency import PRECONDITION_DETAIL, if_match_ok, make_etag
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.permissions import has_role, is_owner
from app.core.security import log_audit
from app.models import ClaimSettlement, ClaimSettlementAllocation, Customer, CustomerPolicy, InsuranceCompany, Sale, SaleClaim, SaleReturn, Shift, User
from app.shared.services import D, money_float, money_for_column, money_round

KINDS = ("insurer", "company")
SETTLEMENT_METHODS = ("bank", "cash", "cheque")  # what the page offers; the ledger books cash to 1000 and the rest to 1010
# What a person can edit on each record. The tag is a keyed hash of exactly these fields (app/core/concurrency.py),
# so two people editing the same company or policy cannot silently overwrite each other: the second save carries
# a stale If-Match and is refused with 412 instead.
_COMPANY_EDITABLE = ("name_en", "name_ar", "kind", "phone", "contact_person", "default_coverage_pct", "notes", "is_active")
_POLICY_EDITABLE = ("company_id", "member_no", "coverage_pct", "per_invoice_limit", "valid_from", "valid_to", "is_active")


def company_etag(c: InsuranceCompany) -> str:
    return make_etag(c, _COMPANY_EDITABLE)


def policy_etag(p: CustomerPolicy) -> str:
    return make_etag(p, _POLICY_EDITABLE)


def _require_owner(user: User) -> None:
    if not is_owner(user):
        raise ApiError(403, "role_forbidden", "Only the owner can manage insurance accounts.")


def _date(value: Optional[str], field: str) -> Optional[date]:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ApiError(400, "date_invalid", f"{field} must be YYYY-MM-DD.")


def company_out(c: InsuranceCompany) -> dict:
    return {"id": c.id, "name_en": c.name_en, "name_ar": c.name_ar or "", "kind": c.kind, "phone": c.phone or "",
            "contact_person": c.contact_person or "", "default_coverage_pct": money_float(D(c.default_coverage_pct)),
            "notes": c.notes or "", "is_active": bool(c.is_active), "etag": company_etag(c)}


def policy_out(p: CustomerPolicy) -> dict:
    return {"id": p.id, "customer_id": p.customer_id, "company_id": p.company_id,
            "company_name_en": p.company.name_en if p.company else "", "company_name_ar": (p.company.name_ar if p.company else "") or "",
            "member_no": p.member_no or "",
            "coverage_pct": None if p.coverage_pct is None else money_float(D(p.coverage_pct)),
            "per_invoice_limit": None if p.per_invoice_limit is None else money_float(D(p.per_invoice_limit)),
            "valid_from": p.valid_from.isoformat() if p.valid_from else None,
            "valid_to": p.valid_to.isoformat() if p.valid_to else None, "is_active": bool(p.is_active),
            "etag": policy_etag(p)}


def list_companies(db: Session, include_inactive: bool, user: User) -> list:
    if not has_role(user, "admin", "pharmacist", "assistant"):
        raise ApiError(403, "role_forbidden", "Your role cannot see insurance companies.")
    q = db.query(InsuranceCompany)
    if not include_inactive:
        q = q.filter(InsuranceCompany.is_active == True)  # noqa: E712
    return [company_out(c) for c in q.order_by(InsuranceCompany.name_en).all()]


def get_company(db: Session, company_id: int, user: User) -> dict:
    """One insurance company by id, in the shape the list returns, or 404."""
    if not has_role(user, "admin", "pharmacist", "assistant"):
        raise ApiError(403, "role_forbidden", "Your role cannot see insurance companies.")
    c = db.get(InsuranceCompany, company_id)
    if not c:
        raise ApiError(404, "insurance_company_not_found", "Insurance company not found.")
    return company_out(c)


def _apply_company(c: InsuranceCompany, payload) -> None:
    if payload.kind not in KINDS:
        raise ApiError(400, "insurance_kind_invalid", "Kind must be insurer or company.")
    c.name_en = payload.name_en.strip()
    c.name_ar = payload.name_ar.strip()
    c.kind = payload.kind
    c.phone = payload.phone.strip()
    c.contact_person = payload.contact_person.strip()
    c.default_coverage_pct = money_float(money_round(D(payload.default_coverage_pct)))
    c.notes = payload.notes
    c.is_active = payload.is_active


def create_company(db: Session, payload, user: User) -> dict:
    _require_owner(user)
    with WRITE_LOCK:
        if db.query(InsuranceCompany.id).filter(InsuranceCompany.name_en == payload.name_en.strip()).first():
            raise ApiError(409, "insurance_company_exists", "A company with this name already exists.")
        c = InsuranceCompany()
        _apply_company(c, payload)
        db.add(c)
        db.flush()
        log_audit(db, "INSURANCE_COMPANY_CREATED", "insurance_company", str(c.id), f"{c.name_en} ({c.default_coverage_pct}%)", user=user)
        db.commit()
        return company_out(c)


def update_company(db: Session, company_id: int, payload, user: User, if_match: Optional[str] = None) -> dict:
    _require_owner(user)
    with WRITE_LOCK:
        c = db.get(InsuranceCompany, company_id)
        if not c:
            raise ApiError(404, "insurance_company_not_found", "Insurance company not found.")
        if not if_match_ok(if_match, company_etag(c)):
            raise ApiError(412, "insurance_company_changed_elsewhere", PRECONDITION_DETAIL)
        if db.query(InsuranceCompany.id).filter(InsuranceCompany.name_en == payload.name_en.strip(), InsuranceCompany.id != c.id).first():
            raise ApiError(409, "insurance_company_exists", "A company with this name already exists.")
        _apply_company(c, payload)
        log_audit(db, "INSURANCE_COMPANY_UPDATED", "insurance_company", str(c.id), f"{c.name_en} ({c.default_coverage_pct}%)", user=user)
        db.commit()
        return company_out(c)


def list_policies(db: Session, customer_id: int, user: User) -> list:
    if not has_role(user, "admin", "pharmacist", "assistant"):
        raise ApiError(403, "role_forbidden", "Your role cannot see customer insurance policies.")
    if not db.get(Customer, customer_id):
        raise ApiError(404, "customer_not_found", "Customer not found.")
    rows = db.query(CustomerPolicy).filter(CustomerPolicy.customer_id == customer_id).order_by(CustomerPolicy.id).all()
    return [policy_out(p) for p in rows]


def _refuse_second_active_policy(db: Session, customer_id: int, company_id: int, keep_id: Optional[int] = None) -> None:
    """One active policy per customer and company.

    A sale picks the policy by id and splits the invoice by that policy's coverage, so two active policies with the
    same company mean the same customer can be billed under either one at the till, with no rule saying which is
    right. A second card for the same company has to be an edit of the first, or the first has to be switched off.
    `keep_id` is the policy being updated: it is not a duplicate of itself."""
    q = db.query(CustomerPolicy.id).filter(
        CustomerPolicy.customer_id == customer_id,
        CustomerPolicy.company_id == company_id,
        CustomerPolicy.is_active == True,  # noqa: E712
    )
    if keep_id is not None:
        q = q.filter(CustomerPolicy.id != keep_id)
    other = q.order_by(CustomerPolicy.id).first()
    if other:
        raise ApiError(409, "policy_already_active",
                       f"This customer already has an active policy with this company (policy #{other[0]}). "
                       f"Edit that one, or switch it off first.")


def _apply_policy(db: Session, p: CustomerPolicy, payload) -> None:
    company = db.get(InsuranceCompany, payload.company_id)
    if not company:
        raise ApiError(404, "insurance_company_not_found", "Insurance company not found.")
    vf, vt = _date(payload.valid_from, "valid_from"), _date(payload.valid_to, "valid_to")
    if vf and vt and vt < vf:
        raise ApiError(400, "policy_dates_invalid", "valid_to is before valid_from.")
    p.company_id = company.id
    p.member_no = payload.member_no.strip()
    p.coverage_pct = None if payload.coverage_pct is None else money_float(money_round(D(payload.coverage_pct)))
    p.per_invoice_limit = None if payload.per_invoice_limit is None else money_float(money_round(D(payload.per_invoice_limit)))
    p.valid_from, p.valid_to, p.is_active = vf, vt, payload.is_active


def create_policy(db: Session, customer_id: int, payload, user: User) -> dict:
    _require_owner(user)
    with WRITE_LOCK:
        if not db.get(Customer, customer_id):
            raise ApiError(404, "customer_not_found", "Customer not found.")
        if payload.is_active:
            _refuse_second_active_policy(db, customer_id, payload.company_id)
        p = CustomerPolicy(customer_id=customer_id)
        _apply_policy(db, p, payload)
        db.add(p)
        db.flush()
        log_audit(db, "POLICY_CREATED", "customer_policy", str(p.id), f"customer {customer_id}, company {p.company_id}", user=user)
        db.commit()
        db.refresh(p)
        return policy_out(p)


def update_policy(db: Session, policy_id: int, payload, user: User, if_match: Optional[str] = None) -> dict:
    _require_owner(user)
    with WRITE_LOCK:
        p = db.get(CustomerPolicy, policy_id)
        if not p:
            raise ApiError(404, "policy_not_found", "Policy not found.")
        if not if_match_ok(if_match, policy_etag(p)):
            raise ApiError(412, "policy_changed_elsewhere", PRECONDITION_DETAIL)
        if payload.is_active:  # switching a second card on is the same defect as adding one
            _refuse_second_active_policy(db, p.customer_id, payload.company_id, keep_id=p.id)
        _apply_policy(db, p, payload)
        log_audit(db, "POLICY_UPDATED", "customer_policy", str(p.id), f"customer {p.customer_id}, company {p.company_id}", user=user)
        db.commit()
        db.refresh(p)
        return policy_out(p)


def plan_claim(db: Session, customer_id: Optional[int], policy_id: int, total_amount: Decimal) -> dict:
    """The split of one invoice between the company and the customer. Changes nothing."""
    if not customer_id:
        raise ApiError(400, "insurance_needs_customer", "An insured sale needs a registered customer.")
    p = db.get(CustomerPolicy, policy_id)
    if not p or p.customer_id != customer_id:
        raise ApiError(404, "policy_not_found", "Policy not found for this customer.")
    company = p.company
    if not p.is_active or not company or not company.is_active:
        raise ApiError(400, "policy_inactive", "This policy or its company is not active.")
    today = clock.today()
    if (p.valid_from and today < p.valid_from) or (p.valid_to and today > p.valid_to):
        raise ApiError(400, "policy_expired", "This policy is outside its validity dates.")
    pct = D(p.coverage_pct) if p.coverage_pct is not None else D(company.default_coverage_pct)
    share = money_round(total_amount * pct / Decimal("100"))
    if p.per_invoice_limit is not None:
        share = min(share, money_round(D(p.per_invoice_limit)))
    share = min(share, total_amount)
    return {"policy": p, "company": company, "pct": pct, "company_share": share, "customer_share": total_amount - share}


def record_claim(db: Session, sale: Sale, plan: dict) -> None:
    db.add(SaleClaim(sale_id=sale.id, company_id=plan["company"].id, policy_id=plan["policy"].id, member_no=plan["policy"].member_no or "",
                     coverage_pct=money_for_column(SaleClaim.coverage_pct, plan["pct"]), company_share=money_for_column(SaleClaim.company_share, plan["company_share"]),
                     customer_share=money_for_column(SaleClaim.customer_share, plan["customer_share"])))


def claim_outstanding(c: SaleClaim) -> Decimal:
    return D(c.company_share) - D(c.reversed_amount) - D(c.settled_amount)


def sale_view(c: Optional[SaleClaim]) -> Optional[dict]:
    """The insurance block of the sale JSON and the receipt: both shares and what the company still owes."""
    if c is None:
        return None
    return {"company_id": c.company_id, "company_name_en": c.company.name_en if c.company else "",
            "company_name_ar": (c.company.name_ar if c.company else "") or "", "member_no": c.member_no or "",
            "coverage_pct": money_float(D(c.coverage_pct)), "company_share": money_float(D(c.company_share)),
            "customer_share": money_float(D(c.customer_share)), "reversed_amount": money_float(D(c.reversed_amount)),
            "settled_amount": money_float(D(c.settled_amount)), "outstanding": money_float(claim_outstanding(c))}


def company_part_of_return(sale: Sale, refund_total: Decimal, refunded_before: Decimal) -> Decimal:
    """The insurer's part of a return, read only: what `reverse_for_return` would take off the claim."""
    claim = sale.claim
    if claim is None or D(sale.total_amount) <= 0:
        return Decimal("0")
    after = refunded_before + refund_total
    if after >= D(sale.total_amount):
        target = D(claim.company_share)
    else:
        target = money_round(D(claim.company_share) * after / D(sale.total_amount))
    return max(Decimal("0"), min(target - D(claim.reversed_amount), refund_total))


def reverse_for_return(sale: Sale, refund_total: Decimal, refunded_before: Decimal) -> Decimal:
    """The company's part of a return: its share of the refund, so the claim shrinks in the same proportion as the invoice.
    The last piece takes the rounding rest. Returns the insurer part of refund_total (0 when the sale is not insured)."""
    part = company_part_of_return(sale, refund_total, refunded_before)
    if part and sale.claim is not None:
        sale.claim.reversed_amount = money_float(D(sale.claim.reversed_amount) + part)
    return part


def _insurer_movements(db: Session, company_id: int, start: Optional[datetime], end: Optional[datetime]) -> dict:
    """What moved on this company's claims between `start` and `end` (either may be open), each figure on its own date:
    a claim on the day it was made, a return's insurer part on the day of the return, and money from the company on the
    day the settlement was banked. The same dates the ledger posts 1110 on, so the sums tie to it (#1985)."""
    def window(col):
        out = []
        if start is not None:
            out.append(col >= start)
        if end is not None:
            out.append(col <= end)
        return out

    claims = sum((D(v) for (v,) in db.query(SaleClaim.company_share).filter(
        SaleClaim.company_id == company_id, *window(SaleClaim.created_at))), Decimal("0"))
    reversed_ = sum((D(v) for (v,) in db.query(SaleReturn.company_part).join(SaleClaim, SaleClaim.sale_id == SaleReturn.sale_id)
                     .filter(SaleClaim.company_id == company_id, *window(SaleReturn.created_at))), Decimal("0"))
    settled = sum((D(v) for (v,) in db.query(ClaimSettlementAllocation.amount)
                   .join(ClaimSettlement, ClaimSettlement.id == ClaimSettlementAllocation.settlement_id)
                   .filter(ClaimSettlement.company_id == company_id, *window(ClaimSettlement.created_at))), Decimal("0"))
    # a reversed settlement takes its money back off the period the reversal happened in, not off the period the
    # cheque was banked in: that month's statement was filed with the money in it (#1981)
    unsettled = sum((D(v) for (v,) in db.query(ClaimSettlementAllocation.amount)
                     .join(ClaimSettlement, ClaimSettlement.id == ClaimSettlementAllocation.settlement_id)
                     .filter(ClaimSettlement.company_id == company_id, ClaimSettlement.reversed_at.isnot(None),
                             *window(ClaimSettlement.reversed_at))), Decimal("0"))
    return {"claimed": claims, "reversed": reversed_, "settled": settled - unsettled}


def _claims_at(db: Session, claim_ids: list, end: Optional[datetime]) -> dict:
    """Per claim, what had been reversed and settled by the end of the statement: the same clock as the totals, so a
    line's outstanding is what the company owed on that claim on the closing date, not what it owes today."""
    if not claim_ids:
        return {}
    rev = {cid: Decimal("0") for cid in claim_ids}
    sett = {cid: Decimal("0") for cid in claim_ids}
    rq = (db.query(SaleClaim.id, SaleReturn.company_part).join(SaleReturn, SaleReturn.sale_id == SaleClaim.sale_id)
          .filter(SaleClaim.id.in_(claim_ids)))
    if end is not None:
        rq = rq.filter(SaleReturn.created_at <= end)
    for cid, v in rq:
        rev[cid] += D(v)
    sq = (db.query(ClaimSettlementAllocation.claim_id, ClaimSettlementAllocation.amount)
          .join(ClaimSettlement, ClaimSettlement.id == ClaimSettlementAllocation.settlement_id)
          .filter(ClaimSettlementAllocation.claim_id.in_(claim_ids)))
    if end is not None:
        sq = sq.filter(ClaimSettlement.created_at <= end,
                       or_(ClaimSettlement.reversed_at.is_(None), ClaimSettlement.reversed_at > end))
    else:
        sq = sq.filter(ClaimSettlement.reversed_at.is_(None))
    for cid, v in sq:
        sett[cid] += D(v)
    return {cid: (rev[cid], sett[cid]) for cid in claim_ids}


def statement(db: Session, company_id: int, date_from: Optional[str], date_to: Optional[str], user: User) -> dict:
    """What the company owes, as of the statement's last day, in one clock (#1985).

    `opening` is everything claimed, less returned, less settled, before the first day; the period's own claims,
    returns and settlements follow; `closing` = opening + claimed - reversed - settled, and it is the figure the ledger
    carries on 1110 on that day. Every line's reversed, settled and outstanding is read at the same closing date, so no
    column measures one period beside another that measures today. With no dates the statement is the whole book: the
    opening is 0.00 and the closing is what the company owes now."""
    _require_owner(user)
    company = db.get(InsuranceCompany, company_id)
    if not company:
        raise ApiError(404, "insurance_company_not_found", "Insurance company not found.")
    df, dt = _date(date_from, "from"), _date(date_to, "to")
    if df and dt and df > dt:
        raise ApiError(400, "date_range_invalid", "date_from must be before date_to")
    start = datetime.combine(df, time.min) if df else None
    end = datetime.combine(dt, time.max) if dt else None
    q = db.query(SaleClaim).filter(SaleClaim.company_id == company_id)
    if start:
        q = q.filter(SaleClaim.created_at >= start)
    if end:
        q = q.filter(SaleClaim.created_at <= end)
    # the invoice and the customer of every claim come with the claims query: one join each, not two reads per line
    claims = q.options(joinedload(SaleClaim.sale).joinedload(Sale.customer)).order_by(SaleClaim.id).all()
    dated = bool(df or dt)
    at = _claims_at(db, [c.id for c in claims], end) if dated else {}
    lines = []
    for c in claims:
        sale = c.sale
        cust = sale.customer if sale else None
        rev, sett = at[c.id] if dated else (D(c.reversed_amount), D(c.settled_amount))
        out = D(c.company_share) - rev - sett
        lines.append({"claim_id": c.id, "sale_id": c.sale_id, "invoice_number": sale.invoice_number if sale else "",
                      "date": c.created_at.isoformat() if c.created_at else None, "customer": cust.name_en if cust else "",
                      "member_no": c.member_no or "", "invoice_total": money_float(D(sale.total_amount)) if sale else 0.0,
                      "coverage_pct": money_float(D(c.coverage_pct)), "company_share": money_float(D(c.company_share)),
                      "reversed": money_float(rev), "settled": money_float(sett),
                      # the signed figure stays for every consumer that nets the line; a claim the company has
                      # already paid for and then reversed by a return is a credit, and the statement prints it as one
                      "outstanding": money_float(out), "credit": money_float(-out if out < 0 else Decimal("0"))})
    sq = db.query(ClaimSettlement).options(selectinload(ClaimSettlement.allocations)).filter(ClaimSettlement.company_id == company_id)
    if start:
        sq = sq.filter(ClaimSettlement.created_at >= start)
    if end:
        sq = sq.filter(ClaimSettlement.created_at <= end)
    sq = sq.order_by(ClaimSettlement.id).all()
    if dated:
        move = _insurer_movements(db, company_id, start, end)
        before = (_insurer_movements(db, company_id, None, start - timedelta(microseconds=1))
                  if start else {"claimed": Decimal("0"), "reversed": Decimal("0"), "settled": Decimal("0")})
        opening = before["claimed"] - before["reversed"] - before["settled"]
        tot = {"opening": opening, **move}
        tot["closing"] = opening + move["claimed"] - move["reversed"] - move["settled"]
    else:
        whole = {"claimed": sum((D(c.company_share) for c in claims), Decimal("0")),
                 "reversed": sum((D(c.reversed_amount) for c in claims), Decimal("0")),
                 "settled": sum((D(c.settled_amount) for c in claims), Decimal("0"))}
        tot = {"opening": Decimal("0"), **whole}
        tot["closing"] = whole["claimed"] - whole["reversed"] - whole["settled"]
    tot["outstanding"] = tot["closing"]  # one clock: what the company owes at the end of the statement
    return {"company": company_out(company), "from": df.isoformat() if df else None, "to": dt.isoformat() if dt else None,
            "lines": lines, "totals": {k: money_float(v) for k, v in tot.items()},
            "settlements": [settlement_out(s) for s in sq]}


def settlement_out(s: ClaimSettlement) -> dict:
    return {"id": s.id, "company_id": s.company_id, "amount": money_float(D(s.amount)), "method": s.method, "reference": s.reference or "",
            "note": s.note or "", "created_at": s.created_at.isoformat() if s.created_at else None,
            "branch_id": s.branch_id, "shift_id": s.shift_id,
            # a reversed settlement is history, not a deletion: the page shows it struck through with the reason (#1981)
            "reversed": s.reversed_at is not None,
            "reversed_at": s.reversed_at.isoformat() if s.reversed_at else None, "reversed_by": s.reversed_by,
            "reversal_reason": s.reversal_reason or "",
            "allocations": [{"claim_id": a.claim_id, "amount": money_float(D(a.amount))} for a in s.allocations]}


def _settlement_drawer(db: Session, method: str, branch_id, shift_id):
    """Which drawer took the cash, or (None, None) when the money went to the safe. A drawer is only meaningful for
    cash, and it has to be open: the drawer's expected cash counts the settlement, so a closed drawer would leave the
    money counted twice once its close had already posted."""
    if branch_id is None and shift_id is None:
        return None, None
    if method != "cash":
        raise ApiError(400, "settlement_drawer_not_cash", "A drawer can only be named for a cash settlement.")
    shift = db.get(Shift, shift_id) if shift_id is not None else None
    if shift is None or shift.status != "open" or (branch_id is not None and shift.branch_id != branch_id):
        raise ApiError(400, "settlement_shift_not_open", "The named drawer is not open.")
    return shift.branch_id, shift.id


def settle(db: Session, company_id: int, payload, user: User) -> dict:
    """Money received from the company, applied to its oldest open claims first. It can never exceed what is owed."""
    _require_owner(user)
    with WRITE_LOCK:
        company = db.get(InsuranceCompany, company_id)
        if not company:
            raise ApiError(404, "insurance_company_not_found", "Insurance company not found.")
        amount = money_round(D(payload.amount))
        if amount <= 0:
            raise ApiError(400, "settlement_amount_invalid", "The amount must be at least 0.01.")
        method = payload.method.strip() or "bank"
        if method not in SETTLEMENT_METHODS:
            raise ApiError(400, "settlement_method_invalid", "Method must be bank, cash or cheque.")
        branch_id, shift_id = _settlement_drawer(db, method, payload.branch_id, payload.shift_id)
        claims = db.query(SaleClaim).filter(SaleClaim.company_id == company_id).order_by(SaleClaim.id).with_for_update().all()
        open_claims = [c for c in claims if claim_outstanding(c) > 0]
        # a claim the company already paid for and then took back leaves a credit on its line: that money is owed back
        # to the company and nets against what it still owes elsewhere, so a settlement can only collect the net.
        owed = max(Decimal("0"), sum((claim_outstanding(c) for c in claims), Decimal("0")))
        if amount > owed:
            raise ApiError(400, "settlement_exceeds_outstanding", f"The company owes {money_float(owed):.2f}; cannot settle more.")
        s = ClaimSettlement(company_id=company_id, amount=money_float(amount), method=method,
                            reference=payload.reference.strip(), note=payload.note.strip(), user_id=user.id,
                            branch_id=branch_id, shift_id=shift_id)
        db.add(s)
        db.flush()
        left = amount
        touched = []
        for c in open_claims:
            if left <= 0:
                break
            take = min(left, claim_outstanding(c))
            db.add(ClaimSettlementAllocation(settlement_id=s.id, claim_id=c.id, amount=money_float(take)))
            touched.append(c.id)
            left -= take
        db.flush()  # the allocation rows must be there before the claim's figure is rebuilt from them
        _resync_settled(db, touched)
        log_audit(db, "CLAIM_SETTLED", "insurance_company", str(company_id), f"{money_float(amount):.2f} EGP from {company.name_en}", user=user)
        db.commit()
        db.refresh(s)
        return settlement_out(s)


def _live_settled(db: Session, claim_ids: list) -> dict:
    """Each claim's settled figure, read from its live allocation rows: the allocations of settlements still standing.

    The claim's `settled_amount` used to be an increment - `settled_amount + take` - and nothing could take a take
    back. The rows are the record; the column is rebuilt from them on every write, so a reversal takes the money off
    the claim exactly the way the settlement put it on (#1981)."""
    if not claim_ids:
        return {}
    rows = (db.query(ClaimSettlementAllocation.claim_id, func.sum(ClaimSettlementAllocation.amount))
            .join(ClaimSettlement, ClaimSettlement.id == ClaimSettlementAllocation.settlement_id)
            .filter(ClaimSettlementAllocation.claim_id.in_(claim_ids), ClaimSettlement.reversed_at.is_(None))
            .group_by(ClaimSettlementAllocation.claim_id).all())
    return {cid: D(v) for cid, v in rows}


def _resync_settled(db: Session, claim_ids: list) -> None:
    live = _live_settled(db, claim_ids)
    for cid in claim_ids:
        claim = db.get(SaleClaim, cid)
        if claim is not None:
            claim.settled_amount = money_float(live.get(cid, Decimal("0")))


def reverse_settlement(db: Session, company_id: int, settlement_id: int, payload, user: User) -> dict:
    """Take a settlement back: a cheque that bounced, a transfer that came back, a figure entered twice.

    The row stays and is marked with the day, the person and the reason - deleting it would erase the evidence of what
    the shop believed, and a payment that happened on a date is part of that date's history. What moves is what the
    settlement moved: its allocations stop counting, so the claim's settled figure (rebuilt from the live rows) goes
    back up, and the ledger gets the mirror of the settlement's own entry on the day of the reversal - 1110 back up and
    the bank/drawer back down - in the same transaction as the mark, so a reversal cannot leave a struck row with the
    money still banked (#1981)."""
    _require_owner(user)
    reason = (getattr(payload, "reason", "") or "").strip()
    if not reason:
        raise ApiError(400, "settlement_reason_required", "Give a reason for reversing this settlement.")
    with WRITE_LOCK:  # one writer at a time: a reversal racing a settlement cannot rebuild the same claim twice
        s = (db.query(ClaimSettlement)
             .filter(ClaimSettlement.id == settlement_id, ClaimSettlement.company_id == company_id)
             .with_for_update().populate_existing().first())
        if not s:
            raise ApiError(404, "settlement_not_found", "No such settlement for this company.")
        if s.reversed_at is not None:
            raise ApiError(409, "settlement_already_reversed", "This settlement was already reversed.")
        if s.shift_id is not None:
            drawer = db.get(Shift, s.shift_id)
            if drawer is not None and drawer.status != "open":
                # the cash was counted into a drawer that has since closed: taking it back out silently would leave the
                # till short with nothing to explain it. The owner reopens that drawer first, so the shortage is seen.
                raise ApiError(409, "settlement_drawer_closed",
                               f"The drawer of shift #{s.shift_id} is closed; reopen it before reversing this cash settlement.")
        claim_ids = [a.claim_id for a in s.allocations]
        s.reversed_at = clock.now()
        s.reversed_by = user.id
        s.reversal_reason = reason[:255]
        db.flush()
        _resync_settled(db, claim_ids)
        log_audit(db, "CLAIM_SETTLEMENT_REVERSED", "insurance_company", str(company_id),
                  f"settlement #{s.id} of {money_float(D(s.amount)):.2f} EGP reversed: {reason[:200]}",
                  user=user, severity="warning")
        db.commit()
        db.refresh(s)
        return settlement_out(s)

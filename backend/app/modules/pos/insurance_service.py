"""Insurance and company accounts: profiles, customer policies, the claim on each sale, statements and settlements.

Coverage base: the invoice total (after discounts and tax). The company pays pct% of it, capped by the policy's
per-invoice limit; the customer pays the rest. The split is frozen on the sale (SaleClaim), so a later change to a
policy never moves an old invoice."""
from datetime import date, datetime, time
from decimal import Decimal
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core import clock
from app.core.concurrency import PRECONDITION_DETAIL, if_match_ok, make_etag
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.permissions import has_role, is_owner
from app.core.security import log_audit
from app.models import ClaimSettlement, ClaimSettlementAllocation, Customer, CustomerPolicy, InsuranceCompany, Sale, SaleClaim, SaleReturn, Shift, User
from app.shared.services import D, money_float, money_round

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
                     coverage_pct=money_float(plan["pct"]), company_share=money_float(plan["company_share"]),
                     customer_share=money_float(plan["customer_share"])))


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


def _settled_by_claim(db: Session, company_id: int, hi: Optional[datetime]) -> dict:
    """What each claim had been paid by `hi`, counting only settlements dated on or before it."""
    q = (db.query(ClaimSettlementAllocation.claim_id, func.sum(ClaimSettlementAllocation.amount))
         .join(ClaimSettlement, ClaimSettlement.id == ClaimSettlementAllocation.settlement_id)
         .filter(ClaimSettlement.company_id == company_id))
    if hi is not None:
        q = q.filter(ClaimSettlement.created_at <= hi)
    return {claim_id: D(total) for claim_id, total in q.group_by(ClaimSettlementAllocation.claim_id).all()}


def _reversed_by_sale(db: Session, company_id: int, hi: Optional[datetime]) -> dict:
    """What each invoice's claim had been reversed by `hi`. A return stores the insurer's share it reversed and its
    own date, so a reversal lands in the period it was made in, not the period of the invoice it came from."""
    q = (db.query(SaleReturn.sale_id, func.sum(SaleReturn.company_part))
         .join(Sale, Sale.id == SaleReturn.sale_id)
         .join(SaleClaim, SaleClaim.sale_id == Sale.id)
         .filter(SaleClaim.company_id == company_id))
    if hi is not None:
        q = q.filter(SaleReturn.created_at <= hi)
    return {sale_id: D(total) for sale_id, total in q.group_by(SaleReturn.sale_id).all()}


def _returns_total(db: Session, company_id: int, lo: Optional[datetime], hi: Optional[datetime]) -> Decimal:
    q = (db.query(func.coalesce(func.sum(SaleReturn.company_part), 0))
         .join(Sale, Sale.id == SaleReturn.sale_id)
         .join(SaleClaim, SaleClaim.sale_id == Sale.id)
         .filter(SaleClaim.company_id == company_id))
    if lo is not None:
        q = q.filter(SaleReturn.created_at >= lo)
    if hi is not None:
        q = q.filter(SaleReturn.created_at <= hi)
    return D(q.scalar() or 0)


def _allocations_total(db: Session, company_id: int, lo: Optional[datetime], hi: Optional[datetime]) -> Decimal:
    q = (db.query(func.coalesce(func.sum(ClaimSettlementAllocation.amount), 0))
         .join(ClaimSettlement, ClaimSettlement.id == ClaimSettlementAllocation.settlement_id)
         .filter(ClaimSettlement.company_id == company_id))
    if lo is not None:
        q = q.filter(ClaimSettlement.created_at >= lo)
    if hi is not None:
        q = q.filter(ClaimSettlement.created_at <= hi)
    return D(q.scalar() or 0)


def statement_figures(db: Session, company_id: int, df: Optional[date], dt: Optional[date]) -> dict:
    """Every figure a company statement shows for a period, worked out once - the screen and the paper both read it.

    `opening + claimed - reversed - settled = closing`, and every movement is dated by the row that caused it: a claim
    by `SaleClaim.created_at`, a return by the return's own date, a settlement by `ClaimSettlement.created_at`. The
    balance is rebuilt as of the period's end, so money a company paid this month against last month's invoice lands
    in this month's statement and the equation still closes. Two calculations of the same money drift apart on the
    first change that touches one of them, which is exactly what the screen and the printed statement had done.

    `reversed_by_sale` and `settled_by_claim` are the same figures per line, as of the period's end, for the claims
    table."""
    lo = datetime.combine(df, time.min) if df else None
    hi = datetime.combine(dt, time.max) if dt else None
    window = db.query(SaleClaim.id, SaleClaim.sale_id, SaleClaim.company_share).filter(SaleClaim.company_id == company_id)
    if lo is not None:
        window = window.filter(SaleClaim.created_at >= lo)
    if hi is not None:
        window = window.filter(SaleClaim.created_at <= hi)
    claimed = sum((D(c.company_share) for c in window.all()), Decimal("0"))
    up_to = db.query(SaleClaim.id, SaleClaim.sale_id, SaleClaim.company_share).filter(SaleClaim.company_id == company_id)
    if hi is not None:
        up_to = up_to.filter(SaleClaim.created_at <= hi)
    reversed_by_sale = _reversed_by_sale(db, company_id, hi)
    settled_by_claim = _settled_by_claim(db, company_id, hi)
    closing = sum((D(c.company_share) - reversed_by_sale.get(c.sale_id, Decimal("0")) - settled_by_claim.get(c.id, Decimal("0"))
                   for c in up_to.all()), Decimal("0"))
    reversed_in_period = _returns_total(db, company_id, lo, hi)
    settled_in_period = _allocations_total(db, company_id, lo, hi)
    return {"opening": closing - claimed + reversed_in_period + settled_in_period, "claimed": claimed,
            "reversed": reversed_in_period, "settled": settled_in_period, "closing": closing,
            "reversed_by_sale": reversed_by_sale, "settled_by_claim": settled_by_claim}


def statement(db: Session, company_id: int, date_from: Optional[str], date_to: Optional[str], user: User) -> dict:
    _require_owner(user)
    company = db.get(InsuranceCompany, company_id)
    if not company:
        raise ApiError(404, "insurance_company_not_found", "Insurance company not found.")
    df, dt = _date(date_from, "from"), _date(date_to, "to")
    if df and dt and df > dt:
        raise ApiError(400, "date_range_invalid", "date_from must be before date_to")
    q = db.query(SaleClaim).filter(SaleClaim.company_id == company_id)
    if df:
        q = q.filter(SaleClaim.created_at >= datetime.combine(df, time.min))
    if dt:
        q = q.filter(SaleClaim.created_at <= datetime.combine(dt, time.max))
    # the invoice and the customer of every claim come with the claims query: one join each, not two reads per line
    claims = q.options(joinedload(SaleClaim.sale).joinedload(Sale.customer)).order_by(SaleClaim.id).all()
    # one calculation for the screen and for the paper (insurance_document reads these totals, it does not redo them)
    fig = statement_figures(db, company_id, df, dt)
    lines = []
    for c in claims:
        sale = c.sale
        cust = sale.customer if sale else None
        reversed_asof = fig["reversed_by_sale"].get(c.sale_id, Decimal("0"))
        settled_asof = fig["settled_by_claim"].get(c.id, Decimal("0"))
        out = D(c.company_share) - reversed_asof - settled_asof
        lines.append({"claim_id": c.id, "sale_id": c.sale_id, "invoice_number": sale.invoice_number if sale else "",
                      "date": c.created_at.isoformat() if c.created_at else None, "customer": cust.name_en if cust else "",
                      "member_no": c.member_no or "", "invoice_total": money_float(D(sale.total_amount)) if sale else 0.0,
                      "coverage_pct": money_float(D(c.coverage_pct)), "company_share": money_float(D(c.company_share)),
                      # as of the period's end, like the balance under them: a return made after the statement's last
                      # day belongs to the next statement, not to this one
                      "reversed": money_float(reversed_asof), "settled": money_float(settled_asof),
                      # the signed figure stays for every consumer that nets the line; a claim the company has
                      # already paid for and then reversed by a return is a credit, and the statement prints it as one
                      "outstanding": money_float(out), "credit": money_float(-out if out < 0 else Decimal("0"))})
    # the statement covers its own dates: money banked in another period belongs to that period's statement, and the
    # header totals already count only the claims inside the range.
    sq = db.query(ClaimSettlement).options(selectinload(ClaimSettlement.allocations)).filter(ClaimSettlement.company_id == company_id)
    if df:
        sq = sq.filter(ClaimSettlement.created_at >= datetime.combine(df, time.min))
    if dt:
        sq = sq.filter(ClaimSettlement.created_at <= datetime.combine(dt, time.max))
    sq = sq.order_by(ClaimSettlement.id).all()
    tot = {"opening": fig["opening"], "claimed": fig["claimed"], "reversed": fig["reversed"], "settled": fig["settled"],
           "closing": fig["closing"],
           # the balance the company owes as of the statement's end: the same figure as `closing`, under the name the
           # screen's card has always read
           "outstanding": fig["closing"]}
    return {"company": company_out(company), "from": df.isoformat() if df else None, "to": dt.isoformat() if dt else None,
            "lines": lines, "totals": {k: money_float(v) for k, v in tot.items()},
            "settlements": [settlement_out(s) for s in sq]}


def settlement_out(s: ClaimSettlement) -> dict:
    return {"id": s.id, "company_id": s.company_id, "amount": money_float(D(s.amount)), "method": s.method, "reference": s.reference or "",
            "note": s.note or "", "created_at": s.created_at.isoformat() if s.created_at else None,
            "branch_id": s.branch_id, "shift_id": s.shift_id,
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
        for c in open_claims:
            if left <= 0:
                break
            take = min(left, claim_outstanding(c))
            c.settled_amount = money_float(D(c.settled_amount) + take)
            db.add(ClaimSettlementAllocation(settlement_id=s.id, claim_id=c.id, amount=money_float(take)))
            left -= take
        log_audit(db, "CLAIM_SETTLED", "insurance_company", str(company_id), f"{money_float(amount):.2f} EGP from {company.name_en}", user=user)
        db.commit()
        db.refresh(s)
        return settlement_out(s)

"""Opening balance per supplier and per customer.

The opening ledger totals (2000 payables, 1100 receivables) are one number each. Suppliers and customers carry their own
balance (suppliers.balance_due, customers.debt_balance) and the reconciliation compares the two. Entering the opening
per party puts the same amount in both places, so reconciliation matches from day one.

Rules: one row per party ever (a second post of the same amount is skipped, a different amount is refused and goes through
`correct_party_opening`, which needs a reason and is audited as a warning). Every change writes a new version of the
opening ledger totals; earlier versions stay."""
from datetime import date
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from decimal import Decimal
from app.core.errors import ApiError
from app.core.security import log_audit
from app.models import Customer, OpeningBalance, PartyOpeningBalance, Supplier, User
from app.modules.finance import ledger
from app.modules.finance.period_close import assert_expense_day_open
from app.shared.services import money_float

D = lambda v: Decimal(str(v or 0))  # noqa: E731
ZERO = Decimal("0")
KINDS = {"supplier": ("2000", Supplier, "balance_due"), "customer": ("1100", Customer, "debt_balance")}


def _write_version(db: Session, user: User, as_of: date, deltas: dict, note: str) -> int:
    """Save a new opening version: the current amounts plus `deltas` (account -> Decimal)."""
    cur = ledger.current_opening(db)
    amounts = {k: D(v) for k, v in (cur["amounts"].items() if cur else [])}
    for acct, d in deltas.items():
        amounts[acct] = amounts.get(acct, ZERO) + d
    version = (cur["version"] if cur else 0) + 1
    for code in ledger.OPENING_ACCOUNTS:
        db.add(OpeningBalance(version=version, as_of=as_of, account=code, amount=money_float(amounts.get(code, ZERO)),
                              note=note, created_by=user.id))
    return version


def party_list(db: Session) -> dict:
    rows = db.query(PartyOpeningBalance).order_by(PartyOpeningBalance.kind, PartyOpeningBalance.party_id).all()
    names = {}
    for kind, (_, model, _f) in KINDS.items():
        for p in db.query(model).filter(model.id.in_([r.party_id for r in rows if r.kind == kind] or [0])).all():
            names[(kind, p.id)] = {"name_en": p.name_en, "name_ar": p.name_ar}
    out = [{"kind": r.kind, "party_id": r.party_id, "amount": money_float(r.amount), "as_of": r.as_of.isoformat(),
            **names.get((r.kind, r.party_id), {"name_en": "", "name_ar": ""})} for r in rows]
    tot = {k: money_float(sum((D(r.amount) for r in rows if r.kind == k), ZERO)) for k in KINDS}
    return {"parties": out, "suppliers_total": tot["supplier"], "customers_total": tot["customer"]}


def post_party_openings(db: Session, user: User, as_of: date, suppliers: list, customers: list, note: str,
                        already_in_balance: bool = False) -> dict:
    """Record openings for the listed parties. All or nothing. Parties that already have the same amount are skipped.
    `already_in_balance`: the amount was typed into the party's balance by hand before (a customer debt edited on the customer
    card). The balance is then left as it is and only the opening record and ledger totals are added; the amount may not be
    more than the balance now."""
    cur = ledger.current_opening(db)
    assert_expense_day_open(db, as_of)  # the opening is a dated ledger row: not into a month the owner closed
    if cur:
        assert_expense_day_open(db, cur["as_of"])
    if cur and cur["as_of"] != as_of:
        raise ApiError(409, "opening_as_of_mismatch",
                       f"Opening balances are already dated {cur['as_of'].isoformat()}; use that date.")
    lines = [("supplier", i, a) for i, a in suppliers] + [("customer", i, a) for i, a in customers]
    seen = set()
    for kind, pid, _ in lines:
        if (kind, pid) in seen:
            raise ApiError(422, "opening_duplicate_party", f"{kind} {pid} is listed twice.")
        seen.add((kind, pid))
    created, skipped, conflicts, deltas = [], 0, [], {"2000": ZERO, "1100": ZERO}
    for kind, pid, amount in lines:
        acct, model, field = KINDS[kind]
        party = db.query(model).filter(model.id == pid).first()
        if not party:
            raise ApiError(404, f"{kind}_not_found", f"{kind} {pid} not found.")
        existing = db.query(PartyOpeningBalance).filter_by(kind=kind, party_id=pid).first()
        if existing:
            if D(existing.amount) == amount:
                skipped += 1
            else:
                conflicts.append({"kind": kind, "party_id": pid, "recorded": money_float(existing.amount), "sent": money_float(amount)})
            continue
        if amount == ZERO:
            skipped += 1
            continue
        if already_in_balance:
            if amount > D(getattr(party, field)):
                raise ApiError(409, "opening_exceeds_balance", f"{kind} {pid}: the opening {money_float(amount)} is more than the balance {money_float(D(getattr(party, field)))}.")
        else:
            setattr(party, field, money_float(D(getattr(party, field)) + amount))
        db.add(PartyOpeningBalance(kind=kind, party_id=pid, as_of=as_of, amount=money_float(amount), note=note, created_by=user.id))
        deltas[acct] += amount
        created.append({"kind": kind, "party_id": pid, "amount": money_float(amount)})
    if conflicts:
        db.rollback()
        raise ApiError(409, "opening_already_recorded",
                       "Already recorded with a different amount: " + ", ".join(f"{c['kind']} {c['party_id']} ({c['recorded']} vs {c['sent']})" for c in conflicts)
                       + ". Nothing was saved. Use the correction to change a recorded opening.")
    version: Optional[int] = None
    if created:
        version = _write_version(db, user, as_of, deltas, note)
        log_audit(db, "OPENING_PARTY_BALANCES_SET", "opening_balances", str(version),
                  f"as of {as_of}: {len([c for c in created if c['kind'] == 'supplier'])} suppliers +{money_float(deltas['2000'])}, "
                  f"{len([c for c in created if c['kind'] == 'customer'])} customers +{money_float(deltas['1100'])}", user=user)
    try:
        db.commit()
    except IntegrityError:  # a parallel request posted the same party first
        db.rollback()
        raise ApiError(409, "opening_already_recorded", "Another request recorded one of these openings first. Nothing was saved.")
    return {"created": len(created), "skipped": skipped, "version": version, "lines": created,
            "suppliers_added": money_float(deltas["2000"]), "customers_added": money_float(deltas["1100"])}


def correct_party_opening(db: Session, user: User, kind: str, party_id: int, amount: Decimal, reason: str) -> dict:
    """The only way to change a recorded opening: new amount, a reason, a warning in the audit log with both figures."""
    acct, model, field = KINDS[kind]
    row = db.query(PartyOpeningBalance).filter_by(kind=kind, party_id=party_id).first()
    party = db.query(model).filter(model.id == party_id).first()
    if not row or not party:
        raise ApiError(404, "opening_not_recorded", "No opening balance is recorded for this party.")
    assert_expense_day_open(db, row.as_of)  # the correction rewrites the opening on its date
    old = D(row.amount)
    delta = amount - old
    new_balance = D(getattr(party, field)) + delta
    if new_balance < ZERO:
        raise ApiError(409, "opening_balance_negative",
                       f"The correction would take the balance to {money_float(new_balance)}. Settle or adjust the balance first.")
    if delta == ZERO:
        return {"changed": False, "version": None, "amount": money_float(old)}
    row.amount = money_float(amount)
    setattr(party, field, money_float(new_balance))
    version = _write_version(db, user, row.as_of, {acct: delta}, f"correction: {reason}"[:255])
    log_audit(db, "OPENING_PARTY_BALANCE_CORRECTED", kind, str(party_id),
              f"opening {money_float(old)} -> {money_float(amount)} (balance now {money_float(new_balance)}). Reason: {reason}",
              user=user, severity="warning")
    db.commit()
    return {"changed": True, "version": version, "amount": money_float(amount), "balance": money_float(new_balance)}

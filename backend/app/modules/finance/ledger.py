"""Double-entry ledger derived from the records the system already keeps (read only, no new tables).

Every sale, refund, goods receipt, supplier payment, supplier credit note, customer debt payment and expense is turned into a balanced journal
entry on its own day, so the trial balance always balances and each figure can be traced back to its source document.
Nothing here writes. Opening balances are entered by the owner (OpeningBalance); without them the asset accounts show only what the
records moved and the report says so (`opening_balances_recorded`).
Money is Decimal; floats appear only in the output. Sales and refunds come from accounting.sale_effects so the ledger
agrees with the profit and loss and the VAT report."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session, joinedload

from sqlalchemy import func, or_

from app.modules.purchasing.supplier_credit import unapplied_credit_total
from app.models import (Branch, ClaimSettlement, CustomerPayment, DeliveryRemittance, EmployeeAdvance, Expense,
                        MedicineBatch, OpeningBalance, PurchaseOrder, Sale, SaleReturn, Shift, ShiftHandover,
                        StatutorySettlement, SupplierCreditNote, SupplierPayment, StockMovement, User)
from app.modules.finance.accounting import ZERO, sale_effects
from app.modules.finance.payroll_paid import employer_insurance_parts, withheld_parts
from app.modules.purchasing.purchases_service import po_received_value
from app.shared.services import D, allocate_money, money_ar, money_float, money_round

ACCOUNTS = {
    "1000": ("Cash", "الخزنة", "asset"),
    "1010": ("Bank and cards", "البنك والبطاقات", "asset"),
    "1050": ("Cash with delivery drivers", "عهدة المناديب (كاش عند الباب)", "asset"),
    "1100": ("Accounts receivable (customers)", "العملاء (مدينون)", "asset"),
    "1110": ("Insurance and company receivables", "مستحقات شركات التأمين والشركات", "asset"),
    "1200": ("Inventory", "المخزون", "asset"),
    "1300": ("Employee advances", "سلف الموظفين", "asset"),
    "2000": ("Accounts payable (suppliers)", "الموردين (دائنون)", "liability"),
    "2100": ("VAT payable", "ضريبة القيمة المضافة المستحقة", "liability"),
    "2200": ("Insurance payable", "تأمينات مستحقة للموظفين", "liability"),
    "2210": ("Income tax payable", "ضرائب كسب العمل المستحقة", "liability"),
    "2220": ("Employer insurance payable", "تأمينات مستحقة على الشركة (حصة صاحب العمل)", "liability"),
    "3000": ("Owner equity (opening balance)", "حقوق الملكية (رصيد افتتاحي)", "equity"),
    "4000": ("Sales", "المبيعات", "income"),
    "4700": ("Cash drawer overage", "زيادة الصندوق", "income"),
    "4900": ("Sales returns", "مرتجعات المبيعات", "income"),
    "5000": ("Cost of goods sold", "تكلفة البضاعة المباعة", "expense"),
    "6100": ("Salaries", "المرتبات", "expense"),
    # A receivable the owner gave up collecting is a loss, not a payment: it belongs beside the operating expenses,
    # with a name that says what it is (issue #1484, owner's choice of code and name).
    "6110": ("Bad debt written off", "ديون معدومة", "expense"),
    "6150": ("Employer insurance share", "تأمينات الشركة (حصة صاحب العمل)", "expense"),
    "6200": ("Rent", "الإيجار", "expense"),
    "6300": ("Utilities", "المرافق", "expense"),
    "6400": ("Marketing", "التسويق", "expense"),
    "6500": ("Maintenance", "الصيانة", "expense"),
    "6600": ("Cash drawer shortage", "عجز الصندوق", "expense"),
    "6900": ("Other expenses", "مصروفات أخرى", "expense"),
}
EXPENSE_ACCOUNT = {"salaries": "6100", "rent": "6200", "utilities": "6300", "marketing": "6400", "maintenance": "6500",
                   # a debt the owner gave up collecting (issue #1484)
                   "bad_debt": "6110"}


RECEIVABLE_ACCOUNT = "1100"
# The category of the expense a customer debt write-off leaves behind (issue #1484): a loss against the receivable,
# never against a money account - nothing was paid and nothing was collected.
BAD_DEBT_CATEGORY = "bad_debt"


# A stock write-off is not a payment: nothing left a drawer or a bank, a box left the shelf. Its expense row carries
# this method so the ledger can credit inventory instead of money (issue #1478).
STOCK_LOSS_METHOD = "internal"
INVENTORY_ACCOUNT = "1200"


def money_account(method: Optional[str]) -> str:
    return "1000" if (method or "cash") == "cash" else "1010"


def _entry(day: date, source: str, memo: str, lines: list[tuple[str, Decimal, Decimal]]) -> Optional[dict]:
    lines = [(a, d, c) for a, d, c in lines if d != ZERO or c != ZERO]
    if not lines:
        return None
    assert sum(d for _, d, _ in lines) == sum(c for _, _, c in lines), f"unbalanced entry {source} {memo}"
    return {"date": day, "source": source, "memo": memo, "lines": lines}


def _dec(v) -> Decimal:
    return D(str(v or 0)).quantize(Decimal("0.01"))


OPENING_ASSETS = ("1000", "1010", "1100", "1110", "1200")
# The accounts the owner states a figure for and the ledger posts from that figure. 1200 is stated by the owner but
# never posted from it: inventory is the stock records, and a lump sum with no items behind it is not an asset (#1720).
OPENING_POSTED_ASSETS = ("1000", "1010", "1100", "1110")
OPENING_ACCOUNTS = OPENING_ASSETS + ("2000",)


def current_opening(db: Session) -> Optional[dict]:
    """The opening balances in use (highest version): {"version", "as_of", "note", "amounts": {account: Decimal}} or None."""
    v = db.query(func.max(OpeningBalance.version)).scalar()
    if not v:
        return None
    rows = db.query(OpeningBalance).filter(OpeningBalance.version == v).all()
    return {"version": v, "as_of": rows[0].as_of, "note": rows[0].note or "",
            "amounts": {r.account: _dec(r.amount) for r in rows}}


def _opening_entry(op: dict, amounts: dict, stock_before: Decimal) -> Optional[dict]:
    """The opening entry: the cash, bank, receivables and payables the owner states, plus the stock the records already
    carry, all against opening equity.

    The stated inventory figure is deliberately not posted. A value with no items behind it is not an asset: debiting
    1200 for it tells the books there is stock that cannot be sold, counted or recalled, and every inventory report
    then disagrees with the shelf (#1720). What debits 1200 here is the itemised opening - the value the stock records
    carry before the opening day - and from that day on every movement adds its own value, so 1200 equals the shelf by
    construction. When the owner's figure differs from that, the difference is his to settle and the screen says so."""
    assets = sum((amounts.get(k, ZERO) for k in OPENING_POSTED_ASSETS), ZERO) + stock_before
    debt = amounts.get("2000", ZERO)
    equity = assets - debt  # what the owner has in the business; negative means the shop starts in deficit
    lines = [(k, amounts.get(k, ZERO), ZERO) for k in OPENING_POSTED_ASSETS]
    if stock_before != ZERO:
        lines.append((INVENTORY_ACCOUNT, stock_before, ZERO))
    lines += [("2000", ZERO, debt), ("3000", ZERO if equity >= 0 else -equity, equity if equity >= 0 else ZERO)]
    return _entry(op["as_of"], "opening", "Opening balances", lines)


def opening_share(db: Session, amounts: dict, branch_id: int) -> dict:
    """One branch's share of the opening amounts the owner stated for the shop.

    The owner states one set of figures for the whole shop, and a branch view used to show none of them: a branch read
    0 while the shop read 2,000, and nothing said why (#1720). Each account is split across the branches with the same
    rule the rest of the books use, so the branches add back up to the shop exactly, until the owner states figures per
    branch. Inventory is not split here: it is the branch's own stock records."""
    ids = [r[0] for r in db.query(Branch.id).order_by(Branch.id).all()]
    if branch_id not in ids:
        return {}
    idx = ids.index(branch_id)
    return {k: allocate_money(v, [1] * len(ids))[idx] for k, v in amounts.items()
            if k in OPENING_POSTED_ASSETS or k == "2000"}


def _stock_value_until(db: Session, hi: datetime, branch_id: Optional[int]) -> Decimal:
    """The stock records' value from the beginning of time up to (not including) `hi`."""
    q = db.query(StockMovement).filter(StockMovement.created_at < hi)
    if branch_id:
        q = q.filter(StockMovement.branch_id == branch_id)
    return money_round(sum((_movement_value(m) for m in q.all()), ZERO))


def stock_value_before(db: Session, day: date, branch_id: Optional[int] = None) -> Decimal:
    """What the stock records say the shelf was worth at the start of `day`."""
    return _stock_value_until(db, datetime.combine(day, datetime.min.time()), branch_id)


def stock_value_at(db: Session, as_of: date, branch_id: Optional[int] = None) -> Decimal:
    """What the stock records say the shelf was worth at the end of `as_of`: quantities and cost, never a stated
    figure. This is the number 1200 carries (#1720)."""
    return _stock_value_until(db, datetime.combine(as_of + timedelta(days=1), datetime.min.time()), branch_id)


def inventory_opening_warning(db: Session) -> Optional[dict]:
    """The owner's opening stock figure against the stock the records carried on the opening date.

    The figure is what the owner says the shelf was worth; the records are what can be sold, counted and recalled.
    Inventory is read from the records, so when the two differ the books carry the records and the owner settles the
    difference: count the shelf by item, or correct the figure. Nothing is adjusted silently either way (#1720)."""
    op = current_opening(db)
    if not op:
        return None
    stated = money_round(D(op["amounts"].get(INVENTORY_ACCOUNT, 0)))
    records = stock_value_at(db, op["as_of"])
    diff = money_round(stated - records)
    if stated == ZERO and records == ZERO:
        return None
    if diff == ZERO:
        return None
    day = op["as_of"].isoformat()
    return {
        "as_of": day,
        "stated": money_float(stated),
        "records": money_float(records),
        "difference": money_float(diff),
        "message_en": (f"The opening stock figure for {day} is {money_float(stated):,.2f} EGP and the stock records "
                       f"carry {money_float(records):,.2f} EGP on that date: a difference of "
                       f"{money_float(abs(diff)):,.2f} EGP. Inventory is read from the records, so the books carry "
                       f"{money_float(records):,.2f}."),
        "message_ar": (f"رقم المخزون الافتتاحي المسجل في {day} هو {money_ar(stated)} ج.م، وسجلات المخزون فيها "
                       f"{money_ar(records)} ج.م في نفس التاريخ: الفرق {money_ar(abs(diff))} ج.م. "
                       f"المخزون بيتقرا من السجلات، فالدفاتر شايلة {money_ar(records)} ج.م."),
        "next_step_en": ("Count the shelf by item so every box has its own cost behind it, or correct the stated "
                         "figure. The difference closes when the two agree."),
        "next_step_ar": ("اعمل جرد بالأصناف عشان كل علبة يبقى لها تكلفة، أو صحح الرقم المسجل. الفرق بيقفل لما "
                         "الاتنين يتساووا."),
    }


def _rail_move(day: date, source: str, memo: str, to_cash: Decimal) -> Optional[dict]:
    """Move money between the cash drawer (1000) and the bank and card account (1010): to_cash > 0 moves it into cash."""
    if to_cash > 0:
        return _entry(day, source, memo, [("1000", to_cash, ZERO), ("1010", ZERO, to_cash)])
    return _entry(day, source, memo, [("1010", -to_cash, ZERO), ("1000", ZERO, -to_cash)])


def _split_to_cash(sale) -> Decimal:
    """How much of a split-tender sale's booked money must sit in cash instead of where the sales entry put it.
    The sales and refunds entries book the whole paid amount to the account of the sale's one stored method (a split
    sale stores its largest leg's method). The drawer and the bank rails really got the legs net of change and fee."""
    from app.modules.pos.shift_read_model import split_method_amounts  # local import: pos imports finance

    legs = {m: v for m, v in split_method_amounts(sale).items() if m != "insurance"}  # the company's share is 1110, not a rail
    cash = _dec(legs.get("cash", ZERO))
    noncash = _dec(sum((v for m, v in legs.items() if m != "cash"), ZERO))
    return -noncash if (sale.payment_method or "cash") == "cash" else cash


def _split_rail_entries(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> list[Optional[dict]]:
    from app.modules.pos.shift_read_model import is_split  # local import: pos imports finance

    q = (db.query(Sale).options(joinedload(Sale.payments))
         .filter(Sale.status.in_(("completed", "refunded")), Sale.created_at >= lo, Sale.created_at < hi))
    if branch_id:
        q = q.filter(Sale.branch_id == branch_id)
    by_day: dict[date, Decimal] = {}
    for sale in q.all():
        if is_split(sale):
            by_day[sale.created_at.date()] = by_day.get(sale.created_at.date(), ZERO) + _split_to_cash(sale)
    entries = [_rail_move(day, "sales", "Split-tender sales: cash and non-cash legs", amt) for day, amt in sorted(by_day.items())]

    # a refunded split invoice sends each leg back on its own rail, so the refund entry is corrected the opposite way
    first_refund = (db.query(StockMovement.reference_id.label("sale_id"), func.min(StockMovement.created_at).label("at"))
                    .filter(StockMovement.reference_type == "REFUND").group_by(StockMovement.reference_id).subquery())
    day_col = func.coalesce(first_refund.c.at, Sale.created_at)
    rq = (db.query(Sale, day_col).options(joinedload(Sale.payments)).outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
          .filter(Sale.status == "refunded", day_col >= lo, day_col < hi)
          .filter(~db.query(SaleReturn.id).filter(SaleReturn.sale_id == Sale.id).exists()))
    if branch_id:
        rq = rq.filter(Sale.branch_id == branch_id)
    back: dict[date, Decimal] = {}
    for sale, rday in rq.all():
        if is_split(sale):
            d_ = rday.date() if isinstance(rday, datetime) else date.fromisoformat(str(rday)[:10])
            back[d_] = back.get(d_, ZERO) - _split_to_cash(sale)
    entries += [_rail_move(day, "refunds", "Split-tender refunds: cash and non-cash legs", amt) for day, amt in sorted(back.items())]
    return entries


def _opening_entries(db: Session, first: date, last: date, branch_id: Optional[int]) -> list[dict]:
    """The opening-balance entry, when the opening was taken inside the window: the shop's, and every branch's share
    of it, so a branch report carries its own opening instead of reading 0 against the shop's figure (#1720)."""
    op = current_opening(db)
    if not op or not (first <= op["as_of"] <= last):
        return []
    amounts = op["amounts"] if branch_id is None else opening_share(db, op["amounts"], branch_id)
    stock_before = stock_value_before(db, op["as_of"], branch_id)
    entry = _opening_entry(op, amounts, stock_before)
    return [entry] if entry else []


def _sale_entries(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> list[dict]:
    """The day's sales and refunds, net of tax, with the cash, door, debt and insurance legs."""
    out: list[dict] = []
    for r in sale_effects(db, lo, hi, branch_id, by_day=True):
        total, tax, cost = _dec(r["total"]), _dec(r["tax"]), _dec(r["cost"])
        debt = _dec(r.get("debt"))  # credit sales: the unpaid part is owed by the customer (1100), not money received
        net = total - tax
        cash = "1000" if r["payment_method"] == "credit" else money_account(r["payment_method"])  # a down payment is drawer cash
        insured = _dec(r.get("insured"))  # the company's share (1110), the same kind of "owed to us" as a customer's debt
        paid = total - debt - insured
        door = _dec(r.get("door"))  # pay-at-the-door invoices: the cash is with the driver (1050) until he remits it
        short = min(_dec(r.get("door_short")), door)  # what the customer did not hand over is his debt
        if r["sign"] > 0:
            out.append(_entry(r["day"], "sales", f"Sales ({r['payment_method']}) x{r['count']}",
                              [(cash, paid - door, ZERO), ("1050", door - short, ZERO), ("1100", debt + short, ZERO), ("1110", insured, ZERO), ("4000", ZERO, net), ("2100", ZERO, tax), ("5000", cost, ZERO), ("1200", ZERO, cost)]))
        else:
            out.append(_entry(r["day"], "refunds", f"Refunds ({r['payment_method']}) x{r['count']}",
                              [("4900", net, ZERO), ("2100", tax, ZERO), (cash, ZERO, paid - _dec(r.get("door_out"))), ("1050", ZERO, _dec(r.get("door_out"))), ("1100", ZERO, debt), ("1110", ZERO, insured), ("1200", cost, ZERO), ("5000", ZERO, cost)]))

    return out


def _remittance_entries(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> list[dict]:
    """Driver remittances: the cash leaves the driver and reaches the drawer."""
    out: list[dict] = []
    rem = db.query(DeliveryRemittance).filter(DeliveryRemittance.created_at >= lo, DeliveryRemittance.created_at < hi)
    if branch_id:
        rem = rem.filter(DeliveryRemittance.branch_id == branch_id)
    for m in rem.all():
        a = _dec(m.amount)
        out.append(_entry(m.created_at.date(), "delivery_remittances", f"Driver remittance #{m.id}", [("1000", a, ZERO), ("1050", ZERO, a)]))

    return out


def _purchase_entries(db: Session, first: date, last: date, branch_id: Optional[int]) -> list[dict]:
    """Goods received, with the supplier's input VAT when the order carries it."""
    out: list[dict] = []
    pq = db.query(PurchaseOrder).options(joinedload(PurchaseOrder.items)).filter(
        PurchaseOrder.status.in_(("received", "partial")))
    if branch_id:
        pq = pq.filter(PurchaseOrder.branch_id == branch_id)
    for po in pq.all():
        day = po.received_date or po.order_date
        if day and first <= day <= last:
            v = _dec(po_received_value(po))
            # Input VAT (issue 242): unit costs are NET of the supplier invoice's VAT, so the payable is the
            # received value PLUS the tax (matching what receive adds to the supplier balance). The tax is a
            # 2100 debit - it nets against the output VAT credit - booked in full on the first receipt day,
            # the same day rule this entry already uses for the goods.
            tax = _dec(po.tax_amount) if po.tax_amount else ZERO
            out.append(_entry(day, "purchases", f"Goods received {po.po_number}",
                              [("1200", v, ZERO), ("2100", tax, ZERO), ("2000", ZERO, v + tax)] if tax else
                              [("1200", v, ZERO), ("2000", ZERO, v)]))

    return out


def _supplier_payment_entries(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> list[dict]:
    """Money paid to suppliers, out of the account the payment left."""
    out: list[dict] = []
    payq = db.query(SupplierPayment).filter(SupplierPayment.paid_at >= lo, SupplierPayment.paid_at < hi)
    if branch_id:
        payq = payq.filter(SupplierPayment.branch_id == branch_id)
    for p in payq.all():
        a = _dec(p.amount)
        out.append(_entry(p.paid_at.date(), "supplier_payments", f"Supplier payment #{p.id}",
                          [("2000", a, ZERO), (money_account(p.payment_method), ZERO, a)]))

    return out


def _note_branch(db: Session, n: SupplierCreditNote) -> Optional[int]:
    """The branch a credit note belongs to: the batch it took stock from, or its order's branch when the row has none.

    A return is one batch per request (`SupplierReturnIn.batch_id` is required), so a note never spans two branches.
    Older rows can have no batch; falling back to the order's branch keeps a branch's books adding up to the shop's
    instead of hiding those notes from every branch.
    """
    if n.batch_id:
        batch = db.query(MedicineBatch).filter(MedicineBatch.id == n.batch_id).first()
        if batch:
            return batch.branch_id
    if n.purchase_order_id:
        po = db.query(PurchaseOrder).filter(PurchaseOrder.id == n.purchase_order_id).first()
        if po:
            return po.branch_id
    return None


def _supplier_credit_entries(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> list[dict]:
    """Goods returned to a supplier: the mirror of the receipt, one entry per credit note.

    The receipt debits 1200 with the goods and 2100 with the tax and credits 2000 with both, so a return gives each of
    them back: 2000 debited with goods + tax, 1200 credited with the goods, 2100 credited with the tax. One entry per
    credit-note row, so a retried request cannot book it twice. A note has no branch of its own; it belongs to the
    branch of the batch it took the stock out of, which is what a branch's books need to match the shop's.
    """
    out: list[dict] = []
    for n in db.query(SupplierCreditNote).filter(SupplierCreditNote.created_at >= lo, SupplierCreditNote.created_at < hi).all():
        if branch_id and _note_branch(db, n) != branch_id:
            continue
        a = _dec(n.amount)
        tax = _dec(getattr(n, "tax_amount", 0) or 0)
        out.append(_entry(n.created_at.date(), "supplier_credit", f"Credit note {n.credit_number}",
                          [("2000", a + tax, ZERO), ("1200", ZERO, a), ("2100", ZERO, tax)]))
    return out


def _customer_payment_entries(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> list[dict]:
    """Money received from customers against their debt."""
    out: list[dict] = []
    cq = db.query(CustomerPayment).filter(CustomerPayment.created_at >= lo, CustomerPayment.created_at < hi)
    if branch_id:
        cq = cq.filter(CustomerPayment.branch_id == branch_id)
    for p in cq.all():
        a = _dec(p.amount)
        out.append(_entry(p.created_at.date(), "customer_payments", f"Customer payment #{p.id}",
                          [(money_account(p.method), a, ZERO), ("1100", ZERO, a)]))

    return out


def _claim_settlement_entries(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> list[dict]:
    """Insurance company settlements, in the account the money arrived in."""
    out: list[dict] = []
    sq_ = db.query(ClaimSettlement).filter(ClaimSettlement.created_at >= lo, ClaimSettlement.created_at < hi)
    if branch_id:
        # a settlement names a branch only when the cash went into that branch's drawer: that branch's cash account has
        # to see it, because the drawer's expected cash counts it. Everything else (a transfer, a cheque, the safe, or
        # a row recorded before drawers were recorded) has no branch and belongs to the shop's books only.
        sq_ = sq_.filter(ClaimSettlement.branch_id == branch_id)
    for st in sq_.all():
        a = _dec(st.amount)
        out.append(_entry(st.created_at.date(), "claim_settlements", f"Company settlement #{st.id}",
                          [(money_account(st.method), a, ZERO), ("1110", ZERO, a)]))

    return out


def _expense_entries(db: Session, first: date, last: date, branch_id: Optional[int]) -> list[dict]:
    """Expenses, each to its category account and out of the account it was paid from."""
    out: list[dict] = []
    eq = db.query(Expense).filter(Expense.expense_date >= first, Expense.expense_date <= last)
    if branch_id:
        eq = eq.filter(Expense.branch_id == branch_id)
    # A payroll run books its expense at the net it paid out, but the whole gross is the salary expense: what the
    # employee never received (his insurance, his income tax, the advance installment deducted from him) is spent on
    # his behalf, owed to the insurance and tax accounts or taken off his advance balance. The net stays the only
    # credit to the money account. A payment from before migration 0076 carries nothing withheld and books as before.
    parts = withheld_parts(db, first, last, branch_id)
    for e in eq.all():
        a = _dec(e.amount)
        account = EXPENSE_ACCOUNT.get(e.category, "6900")
        if e.category == BAD_DEBT_CATEGORY:
            # Checked before the payment method on purpose: a write-off and a stock loss both move no money (both
            # are booked with payment_method "internal"), so only the category says which asset came off the books -
            # the receivable, not the shelf. Money the pharmacy decided not to collect: the loss, and the receivable
            # it was. A money account here would say cash or a bank paid it, which is the opposite of what happened.
            out.append(_entry(e.expense_date, "expenses", f"Expense #{e.id} {e.category} (debt written off)",
                              [(account, a, ZERO), (RECEIVABLE_ACCOUNT, ZERO, a)]))
            continue
        if (e.payment_method or "") == STOCK_LOSS_METHOD:
            # Stock lost off the shelf: the loss is real and inventory is what it came out of. Crediting a money
            # account here was wrong twice over - it moved money that never moved and left 1200 holding stock the
            # pharmacy no longer has.
            out.append(_entry(e.expense_date, "expenses", f"Expense #{e.id} {e.category} (stock loss)",
                              [(account, a, ZERO), (INVENTORY_ACCOUNT, ZERO, a)]))
            continue
        p = parts.get(e.id)
        if not p:
            out.append(_entry(e.expense_date, "expenses", f"Expense #{e.id} {e.category}",
                              [(account, a, ZERO), (money_account(e.payment_method), ZERO, a)]))
            continue
        out.append(_entry(e.expense_date, "expenses", f"Expense #{e.id} {e.category} (gross pay)",
                          [(account, a + p["insurance"] + p["tax"] + p["advance"], ZERO),
                           (money_account(e.payment_method), ZERO, a),
                           ("2200", ZERO, p["insurance"]), ("2210", ZERO, p["tax"]), ("1300", ZERO, p["advance"])]))

    return out


# Stock that left the shelf with no sale behind it and no expense row of its own: a manual adjustment out and a
# stocktake count. Damage and an expired-batch disposal are NOT here - they carry an Expense, which _expense_entries
# books as a stock loss, and booking them twice would double the loss.
STOCK_LOSS_MOVEMENTS = ("adjustment_out", "stocktake")

# Stock found on the shelf is the mirror of that loss: an adjustment in from the stock adjustment screen, which is
# the one place a person corrects the shelf. Opening stock is NOT here - a new medicine's initial quantity and a CSV
# import both arrive with the medicine itself, and their value is stated once in the owner's opening balance; booking
# them here as well would count the same goods twice (#1516).
STOCK_GAIN_MOVEMENTS = ("adjustment_in",)
STOCK_ADJUSTMENT_REFERENCE = "ADJUSTMENT"


def _movement_value(m) -> Decimal:
    """What one stock movement was worth, from the cost stamp it was posted with. Zero when the row predates the
    stamp: a guessed value in the ledger is worse than a visible zero, and those rows are old."""
    per_tablet = m.unit_cost_per_tablet
    if per_tablet is None and m.unit_cost is not None and m.units_per_box:
        per_tablet = D(m.unit_cost) / D(m.units_per_box)
    if per_tablet is None:
        return ZERO
    return money_round(D(m.quantity_change) * D(per_tablet))


def _stock_loss_entries(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> list[dict]:
    """Stock that moved without a sale and without an expense row: a manual adjustment out, a stocktake count, or
    stock found on the shelf through the adjustment screen.

    All of them used to reach the shelf and nothing else, so the figure never appeared in any report (#1485, #1516).
    A stocktake is netted per session: a count that is short in one batch and over in another posts one line for the
    net, not two that cancel, because the session is the event the owner approved. A gain debits 1200 and credits
    6900, the same two accounts the loss moves the other way, so a month that both lost and found stock shows the net.
    """
    out: list[dict] = []
    # the itemised opening already carries what the shelf was worth before the opening day, so a movement dated before
    # it must not be booked twice - in any view, the shop's or a branch's (#1720)
    opening = current_opening(db)
    if opening:
        lo = max(lo, datetime.combine(opening["as_of"], datetime.min.time()))
    q = db.query(StockMovement).filter(StockMovement.movement_type.in_(STOCK_LOSS_MOVEMENTS + STOCK_GAIN_MOVEMENTS),
                                       StockMovement.created_at >= lo, StockMovement.created_at < hi)
    if branch_id:
        q = q.filter(StockMovement.branch_id == branch_id)
    per_session: dict = {}
    session_day: dict = {}
    for m in q.order_by(StockMovement.id).all():
        if m.movement_type in STOCK_GAIN_MOVEMENTS and m.reference_type != STOCK_ADJUSTMENT_REFERENCE:
            continue  # opening stock: the medicine's own starting value, not a correction of the shelf
        value = _movement_value(m)
        if m.movement_type == "stocktake":
            per_session[m.reference_id] = per_session.get(m.reference_id, ZERO) + value
            session_day.setdefault(m.reference_id, m.created_at.date())
            continue
        if value == ZERO:
            continue
        direction = "in" if m.movement_type in STOCK_GAIN_MOVEMENTS else "out"
        out.append(_entry(m.created_at.date(), "stock_loss", f"Stock adjustment {direction} #{m.id} ({m.reason or 'no reason'})",
                          [("6900", -value, ZERO), (INVENTORY_ACCOUNT, ZERO, -value)] if value < 0 else
                          [(INVENTORY_ACCOUNT, value, ZERO), ("6900", ZERO, value)]))
    for session_id, value in sorted(per_session.items(), key=lambda kv: (kv[0] is None, kv[0])):
        if value == ZERO:
            continue
        out.append(_entry(session_day.get(session_id) or lo.date(), "stock_loss", f"Stocktake #{session_id} variance",
                          [("6900", -value, ZERO), (INVENTORY_ACCOUNT, ZERO, -value)] if value < 0 else
                          [(INVENTORY_ACCOUNT, value, ZERO), ("6900", ZERO, value)]))
    return out


def _stock_opening_entries(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> list[dict]:
    """Stock that arrives without a supplier invoice: a catalog or CSV import, a medicine's initial quantity.

    It is real stock the shelf can sell, so it has to reach 1200 - on main it reached the shelf and nothing else, and
    the books drifted from the shelf (#1694). It is not profit: nobody bought it and nobody sold it, so crediting 6900
    would record a gain the shop never made (#1720). It books against the same opening equity the itemised opening
    uses, so the books say "this stock came in without a purchase"."""
    opening = current_opening(db)
    if opening:  # what arrived before the opening day is inside the itemised opening
        lo = max(lo, datetime.combine(opening["as_of"], datetime.min.time()))
    q = db.query(StockMovement).filter(
        StockMovement.movement_type == "adjustment_in",
        or_(StockMovement.reference_type.is_(None), StockMovement.reference_type != STOCK_ADJUSTMENT_REFERENCE),
        StockMovement.created_at >= lo, StockMovement.created_at < hi)
    if branch_id:
        q = q.filter(StockMovement.branch_id == branch_id)
    by_day: dict[date, Decimal] = {}
    for m in q.order_by(StockMovement.id).all():
        value = _movement_value(m)
        if value == ZERO:
            continue
        by_day[m.created_at.date()] = by_day.get(m.created_at.date(), ZERO) + value
    return [_entry(day, "opening_stock", "Stock received without a purchase (import or opening quantity)",
                   [(INVENTORY_ACCOUNT, value, ZERO), ("3000", ZERO, value)])
            for day, value in sorted(by_day.items())]


def _employer_insurance_entries(db: Session, first: date, last: date, branch_id: Optional[int]) -> list[dict]:
    """The employer's own insurance share for a period's pays: a cost of that month with no cash movement.

    It is accrued when the payroll is run, because the obligation is born with the pay, and stays on 2220 until the
    pharmacy pays the insurance authority (a separate entry that closes it). Only a payment made after migration 0077
    carries it, so an older month accrues nothing and keeps the figure it had."""
    out: list[dict] = []
    parts = employer_insurance_parts(db, first, last, branch_id)
    if not parts:
        return out
    for exp in db.query(Expense).filter(Expense.id.in_(list(parts))).all():
        amount = parts[exp.id]["amount"]
        out.append(_entry(exp.expense_date, "employer_insurance", f"Payroll {exp.reference_no or exp.id} employer share",
                          [("6150", amount, ZERO), ("2220", ZERO, amount)]))

    return out


def _advance_entries(db: Session, first: date, last: date, branch_id: Optional[int]) -> list[dict]:
    """An advance's money out of the drawer or the bank into the employee's advance balance (1300).

    Only an advance created after migration 0076 posts its own movement (`ledger_booked`); an older one was handed over
    without a ledger row and stays manual. Cancelling an advance takes it out of the books on its own date, so an
    advance cancelled before anything was recovered from pay never happened and posts nothing; one whose installment
    was already deducted keeps its movement and its credits, leaving the unrecovered part in 1300 for the owner to
    write off."""
    out: list[dict] = []
    q = (db.query(EmployeeAdvance).join(User, User.id == EmployeeAdvance.user_id)
         .options(joinedload(EmployeeAdvance.schedule))
         .filter(EmployeeAdvance.ledger_booked.is_(True), EmployeeAdvance.advance_date >= first,
                 EmployeeAdvance.advance_date <= last))
    if branch_id:
        q = q.filter(User.branch_id == branch_id)
    for a in q.all():
        if a.status == "cancelled" and not any(i.status == "paid" for i in a.schedule):
            continue
        amt = _dec(a.amount)
        out.append(_entry(a.advance_date, "advances", f"Advance #{a.id}",
                          [("1300", amt, ZERO), (money_account(a.payment_method), ZERO, amt)]))

    return out


def _statutory_settlement_entries(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> list[dict]:
    """Payments to the insurance and tax authority: they close the payables the payroll run credited and never touch the
    profit and loss, so remitting does not book the same cost twice."""
    out: list[dict] = []
    q = db.query(StatutorySettlement).filter(StatutorySettlement.paid_at >= lo, StatutorySettlement.paid_at < hi)
    if branch_id:
        q = q.filter(StatutorySettlement.branch_id == branch_id)
    for s in q.all():
        out.append(_entry(s.paid_at.date(), "statutory_settlements", f"Statutory remittance #{s.id}",
                          [("2200", _dec(s.insurance_amount), ZERO), ("2210", _dec(s.tax_amount), ZERO),
                           ("2220", _dec(s.employer_amount), ZERO), (money_account(s.payment_method), ZERO, _dec(s.amount))]))

    return out


def _shift_variance_entries(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> list[dict]:
    """A closed shift's drawer shortage or overage against cash."""
    out: list[dict] = []
    # a closed shift's drawer variance reconciles the book cash with what was counted: a shortage is an
    # expense against cash, an overage is income. Only closed shifts post (an open one's figures still move);
    # a reopened shift is open again, so its stored difference posts nothing until it is closed once more.
    vq = db.query(Shift).filter(Shift.status == "closed", Shift.closed_at >= lo, Shift.closed_at < hi,
                                Shift.difference.isnot(None), Shift.difference != 0)
    if branch_id:
        vq = vq.filter(Shift.branch_id == branch_id)
    for sh in vq.all():
        v = money_round(D(sh.difference))
        if abs(v) < Decimal("0.005"):
            continue
        a = abs(v)
        out.append(_entry(sh.closed_at.date(), "shift_variance", f"Shift #{sh.id} drawer {'shortage' if v < 0 else 'overage'}",
                          [("6600", a, ZERO), ("1000", ZERO, a)] if v < 0 else
                          [("1000", a, ZERO), ("4700", ZERO, a)]))

    return out


def drawer_variance(db: Session, first: date, last: date, branch_id: Optional[int] = None) -> dict:
    """The month's drawer differences, split four ways: shift and handover, shortage and overage.

    The same rows and the same rules as _shift_variance_entries and _handover_variance_entries below (a closed
    shift by closed_at, a handover count by created_at, rounded to the piastre, anything under half a piastre
    skipped), so a report that uses this ties to the trial balance exactly. Kept here, next to the entries it
    mirrors, because two copies of these rules drift apart."""
    lo = datetime.combine(first, datetime.min.time())
    hi = datetime.combine(last + timedelta(days=1), datetime.min.time())
    shift_shortage = shift_overage = handover_shortage = handover_overage = ZERO

    sq = db.query(Shift.difference).filter(Shift.status == "closed", Shift.closed_at >= lo, Shift.closed_at < hi,
                                           Shift.difference.isnot(None), Shift.difference != 0)
    if branch_id:
        sq = sq.filter(Shift.branch_id == branch_id)
    for (raw,) in sq.all():
        v = money_round(D(raw))
        if abs(v) < Decimal("0.005"):
            continue
        if v < 0:
            shift_shortage += -v
        else:
            shift_overage += v

    hq = (db.query(ShiftHandover.difference).join(Shift, Shift.id == ShiftHandover.shift_id)
          .filter(ShiftHandover.created_at >= lo, ShiftHandover.created_at < hi,
                  ShiftHandover.difference.isnot(None), ShiftHandover.difference != 0))
    if branch_id:
        hq = hq.filter(Shift.branch_id == branch_id)
    for (raw,) in hq.all():
        v = money_round(D(raw))
        if abs(v) < Decimal("0.005"):
            continue
        if v < 0:
            handover_shortage += -v
        else:
            handover_overage += v

    return {"shift_shortage": shift_shortage, "shift_overage": shift_overage,
            "handover_shortage": handover_shortage, "handover_overage": handover_overage,
            "net": shift_overage + handover_overage - shift_shortage - handover_shortage}


def stock_loss(db: Session, first: date, last: date, branch_id: Optional[int] = None) -> dict:
    """The stock the ledger books as lost or found in the window: an adjustment in or out and a stocktake's net.

    The same entries _stock_loss_entries posts (6900 against 1200), so the profit and loss can show the loss without
    inventing a second definition of it. Positive is a loss, negative is stock found on the shelf. Damage and an
    expired-batch disposal are not here: they carry an Expense, which the profit and loss already reads."""
    lo = datetime.combine(first, datetime.min.time())
    hi = datetime.combine(last + timedelta(days=1), datetime.min.time())
    net = ZERO
    for entry in _stock_loss_entries(db, lo, hi, branch_id):
        for account, debit, credit in entry["lines"]:
            if account == "6900":
                net += debit - credit
    return {"net": net}


def _handover_variance_entries(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> list[dict]:
    """A drawer counted at a handover, posted on the day it was counted."""
    out: list[dict] = []
    # a drawer counted at a handover reconciles the books the same way a closing count does. The shift's expected
    # cash restarts from the handover's counted amount, so a shortage or overage at that moment is never in the
    # shift's own closing difference: without this entry the cash account keeps money the drawer does not hold.
    # A handover row is never rewritten (the count already happened), so it posts on the day it was taken even
    # while the shift is still open; the closing difference covers only the segment after it.
    hq = (db.query(ShiftHandover).join(Shift, Shift.id == ShiftHandover.shift_id)
          .filter(ShiftHandover.created_at >= lo, ShiftHandover.created_at < hi,
                  ShiftHandover.difference.isnot(None), ShiftHandover.difference != 0))
    if branch_id:
        hq = hq.filter(Shift.branch_id == branch_id)
    for h in hq.all():
        v = money_round(D(h.difference))
        if abs(v) < Decimal("0.005"):
            continue
        a = abs(v)
        out.append(_entry(h.created_at.date(), "handover_variance",
                          f"Shift #{h.shift_id} handover drawer {'shortage' if v < 0 else 'overage'}",
                          [("6600", a, ZERO), ("1000", ZERO, a)] if v < 0 else
                          [("1000", a, ZERO), ("4700", ZERO, a)]))

    return out


def journal(db: Session, first: date, last: date, branch_id: Optional[int] = None) -> list[dict]:
    """Balanced entries for the days first..last (both included), oldest first."""
    lo = datetime.combine(first, datetime.min.time())
    hi = datetime.combine(last + timedelta(days=1), datetime.min.time())
    out: list[dict] = []
    out.extend(_opening_entries(db, first, last, branch_id))
    out.extend(_sale_entries(db, lo, hi, branch_id))
    # A split-tender sale is stored with payment_method "cash", so the sales entry above books all of it to cash.
    # Move what the non-cash legs really brought in (net of change and wallet fee, the same helper the drawer uses)
    # from cash to the bank and card account, on the sale day.
    out.extend(_split_rail_entries(db, lo, hi, branch_id))

    out.extend(_remittance_entries(db, lo, hi, branch_id))
    out.extend(_purchase_entries(db, first, last, branch_id))
    out.extend(_supplier_payment_entries(db, lo, hi, branch_id))
    out.extend(_supplier_credit_entries(db, lo, hi, branch_id))
    out.extend(_customer_payment_entries(db, lo, hi, branch_id))
    out.extend(_claim_settlement_entries(db, lo, hi, branch_id))
    out.extend(_expense_entries(db, first, last, branch_id))
    out.extend(_stock_loss_entries(db, lo, hi, branch_id))
    out.extend(_stock_opening_entries(db, lo, hi, branch_id))
    out.extend(_advance_entries(db, first, last, branch_id))
    out.extend(_employer_insurance_entries(db, first, last, branch_id))
    out.extend(_statutory_settlement_entries(db, lo, hi, branch_id))
    out.extend(_shift_variance_entries(db, lo, hi, branch_id))
    out.extend(_handover_variance_entries(db, lo, hi, branch_id))
    entries = [e for e in out if e]
    entries.sort(key=lambda e: (e["date"], e["source"], e["memo"]))
    return entries


def trial_balance(entries: list[dict]) -> dict:
    sums: dict[str, list[Decimal]] = {}
    for e in entries:
        for acct, d, c in e["lines"]:
            s = sums.setdefault(acct, [ZERO, ZERO])
            s[0] += d
            s[1] += c
    rows = []
    for code in sorted(sums):
        name_en, name_ar, kind = ACCOUNTS[code]
        d, c = sums[code]
        rows.append({"code": code, "name_en": name_en, "name_ar": name_ar, "type": kind,
                     "debit": money_float(d), "credit": money_float(c), "balance": money_float(d - c)})
    td = sum((sums[k][0] for k in sums), ZERO)
    tc = sum((sums[k][1] for k in sums), ZERO)
    income = sum((sums[k][1] - sums[k][0] for k in sums if ACCOUNTS[k][2] == "income"), ZERO)
    expense = sum((sums[k][0] - sums[k][1] for k in sums if ACCOUNTS[k][2] == "expense"), ZERO)
    return {"accounts": rows, "total_debit": money_float(td), "total_credit": money_float(tc), "balanced": td == tc,
            "net_income": money_float(income - expense)}


def balance_sheet(db: Session, as_of: date) -> dict:
    """Assets, liabilities and equity on `as_of` (shop wide): the opening balances plus every record from the opening
    date up to that day. Equity is the owner's opening equity plus the profit made since (before any payroll estimate).
    Without opening balances the sheet starts from nothing and `opening_balances_recorded` is false."""
    op = current_opening(db)
    start = op["as_of"] if op else date(2000, 1, 1)
    entries = journal(db, start, as_of) if start <= as_of else []
    tb = trial_balance(entries)
    bal = {r["code"]: D(str(r["balance"])) for r in tb["accounts"]}
    assets = {k: bal.get(k, ZERO) for k in ("1000", "1010", "1050", "1100", "1110", "1200", "1300")}
    liabilities = {k: -bal.get(k, ZERO) for k in ("2000", "2100", "2200", "2210", "2220")}
    equity_opening = -bal.get("3000", ZERO)
    profit = D(str(tb["net_income"]))
    total_assets, total_liab = sum(assets.values(), ZERO), sum(liabilities.values(), ZERO)

    def rows(d, sign=1):
        return [{"code": k, "name_en": ACCOUNTS[k][0], "name_ar": ACCOUNTS[k][1], "amount": money_float(v)} for k, v in d.items()]

    # the two numbers the owner has to reconcile, side by side: what he stated, and what the records say the shelf is
    # worth. 1200 above carries the records; the stated figure never becomes an asset on its own (#1720)
    stated_inventory = money_round(D(op["amounts"].get(INVENTORY_ACCOUNT, 0))) if op else ZERO
    return {"as_of": as_of.isoformat(), "opening_balances_recorded": bool(op), "opening_as_of": op["as_of"].isoformat() if op else None,
            "inventory_stated": money_float(stated_inventory),
            "inventory_records": money_float(stock_value_at(db, as_of)),
            "inventory_warning": inventory_opening_warning(db),
            "assets": rows(assets), "total_assets": money_float(total_assets),
            "liabilities": rows(liabilities), "total_liabilities": money_float(total_liab),
            "equity": {"opening_equity": money_float(equity_opening), "profit_since_opening": money_float(profit),
                       "total": money_float(equity_opening + profit)},
            "balanced": total_assets == total_liab + equity_opening + profit}


def cash_flow(db: Session, first: date, last: date, branch_id: Optional[int] = None) -> dict:
    """Money in and out of cash and bank accounts (1000 + 1010) for the period, grouped by the kind of record.
    Opening is what those accounts held on the day before `first` (shop wide only: with a branch filter the opening
    is not known and is reported as 0 with `opening_known` false)."""
    op = current_opening(db)
    opening, known = ZERO, bool(op) and not branch_id
    if known:
        pre_start = op["as_of"]
        if pre_start < first:
            pre = journal(db, pre_start, first - timedelta(days=1))
            opening = sum((d - c for e in pre for a, d, c in e["lines"] if a in ("1000", "1010")), ZERO)
        elif pre_start <= last:
            pass  # the opening entry itself is inside the period and is listed as its own line below
    by_source: dict[str, list[Decimal]] = {}
    for e in journal(db, first, last, branch_id):
        for a, d, c in e["lines"]:
            if a in ("1000", "1010"):
                s = by_source.setdefault(e["source"], [ZERO, ZERO])
                s[0] += d
                s[1] += c
    lines = [{"source": k, "inflow": money_float(v[0]), "outflow": money_float(v[1]), "net": money_float(v[0] - v[1])}
             for k, v in sorted(by_source.items())]
    net = sum((v[0] - v[1] for v in by_source.values()), ZERO)
    return {"date_from": first.isoformat(), "date_to": last.isoformat(), "branch_id": branch_id, "opening_known": known,
            "opening": money_float(opening), "lines": lines, "net_change": money_float(net), "closing": money_float(opening + net)}


def reconciliation(db: Session, as_of: date) -> dict:
    """Check the ledger against the subsidiary records on `as_of` (shop wide, today's balances for suppliers).
    Payables: the ledger's 2000 balance against the sum of every supplier's balance due. A difference is shown, never
    hidden: it points at a record the ledger does not see (a receipt with no date, an unapplied credit note).
    Receivables: the ledger's 1100 balance against the sum of every customer's debt balance.
    Insurance: the ledger's 1110 balance against what the companies still owe on their claims."""
    from app.models import Customer, SaleClaim, Supplier
    bs = balance_sheet(db, as_of)
    ledger_ap = next((D(str(a["amount"])) for a in bs["liabilities"] if a["code"] == "2000"), ZERO)
    subsidiary = sum((D(str(s.balance_due or 0)) for s in db.query(Supplier).all()), ZERO)
    diff = ledger_ap - subsidiary
    # A credit note books its full amount against 2000; the part not yet used against what we owe stays on the note and
    # is not in a supplier's balance due, so it is the known reason for a negative difference (shown, never netted in).
    unapplied = unapplied_credit_total(db)
    ledger_ar = next((D(str(a["amount"])) for a in bs["assets"] if a["code"] == "1100"), ZERO)
    owed = sum((D(str(c.debt_balance or 0)) for c in db.query(Customer).all()), ZERO)
    ar_diff = ledger_ar - owed
    ledger_ins = next((D(str(a["amount"])) for a in bs["assets"] if a["code"] == "1110"), ZERO)
    claims = sum((D(str(c.company_share)) - D(str(c.reversed_amount)) - D(str(c.settled_amount)) for c in db.query(SaleClaim).all()), ZERO)
    ins_diff = ledger_ins - claims
    return {"as_of": as_of.isoformat(), "opening_balances_recorded": bs["opening_balances_recorded"],
            "payables": {"ledger": money_float(ledger_ap), "suppliers": money_float(subsidiary), "difference": money_float(diff),
                         "matches": diff == ZERO, "unapplied_supplier_credit": money_float(unapplied),
                         "difference_without_unapplied_credit": money_float(diff + unapplied)},
            "receivables": {"ledger": money_float(ledger_ar), "customers": money_float(owed), "difference": money_float(ar_diff),
                            "matches": ar_diff == ZERO},
            "insurance": {"ledger": money_float(ledger_ins), "claims": money_float(claims), "difference": money_float(ins_diff),
                          "matches": ins_diff == ZERO},
            "balance_sheet_balanced": bs["balanced"]}

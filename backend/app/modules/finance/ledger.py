"""Double-entry ledger derived from the records the system already keeps (read only, no new tables).

Every sale, refund, goods receipt, supplier payment, supplier credit note, customer debt payment and expense is turned into a balanced journal
entry on its own day, so the trial balance always balances and each figure can be traced back to its source document.
Nothing here writes. Opening balances are entered by the owner (OpeningBalance); without them the asset accounts show only what the
records moved and the report says so (`opening_balances_recorded`).
Money is Decimal; floats appear only in the output. Sales and refunds come from accounting.sale_effects so the ledger
agrees with the profit and loss and the VAT report."""
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session, joinedload

from sqlalchemy import func

from decimal import Decimal
from app.modules.purchasing.supplier_credit import unapplied_credit_total
from app.models import (Branch, ClaimSettlement, ClaimSettlementAllocation, CustomerPayment, CustomerPaymentAllocation, DeliveryRemittance, EmployeeAdvance, Expense, Medicine, MedicineBatch,
                        OpeningBalance, PurchaseOrder, Sale, SaleClaim, SaleReturn, Shift, ShiftHandover, StatutorySettlement,
                        SupplierCreditNote, SupplierPayment, StockMovement, User)
from app.core import clock
from app.modules.finance.accounting import ZERO, sale_effects, totals
from app.modules.finance.payroll_paid import employer_insurance_parts, withheld_parts
from app.modules.purchasing.purchases_service import po_received_value, po_tax_share, tax_proportion
from app.shared.pack_cost import tablets_per_box
from app.shared.services import D, allocate_money, money_ar, money_float, money_round

# What counts as the stock line and the stock records disagreeing (#2078). Money is booked to the piaster, and a loose
# tablet's share of a box cost repeats: summing those shares over a shop's stock leaves a residue of a few piasters
# that says nothing about missing stock. One pound is above that arithmetic and far below any real gap - the shop in
# #2078 was out by 147,758.00 - so a difference under it is not reported.
STOCK_GAP_TOLERANCE = D("1.00")

ACCOUNTS = {
    "1000": ("Cash", "الخزنة", "asset"),
    # the change float's own home: the money sits here while it is outside the drawer, so the drawer account holds
    # exactly what is in the till at any moment (#1882)
    "1005": ("Change float safe", "خزنة الفكة", "asset"),
    "1010": ("Bank and cards", "البنك والبطاقات", "asset"),
    "1050": ("Cash with delivery drivers", "عهدة المناديب (كاش عند الباب)", "asset"),
    "1100": ("Accounts receivable (customers)", "العملاء (مدينون)", "asset"),
    "1110": ("Insurance and company receivables", "مستحقات شركات التأمين والشركات", "asset"),
    # Money one branch collected for an invoice another branch owns. The collecting branch carries the cash and
    # owes this account; the invoice's branch is owed it and credits its own receivable. It nets to zero across the
    # shop once the branches settle, and each branch's books balance on their own (#2006).
    "1150": ("Inter-branch current account", "حساب جاري بين الفروع", "asset"),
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
    # Three costs that used to sit together in "other expenses", each on its own line so the owner can see where the
    # money went without opening the rows one by one (owner's decision on the drawer categories).
    "6700": ("Supplies", "مستلزمات", "expense"),
    "6800": ("Transport and delivery", "مواصلات وتوصيل", "expense"),
    "6810": ("Backup and IT", "نسخ احتياطي ودعم فني", "expense"),
    "6900": ("Other expenses", "مصروفات أخرى", "expense"),
}
# A supplier payment written as an expense row is a payable paid down, never a cost of the month: the purchase that
# created the debt is already on the books, and the profit and loss and the drawer's read model both leave the row out.
# 2000 is the account the supplier payments module credits, so the two ways of recording the same money land together.
SUPPLIER_PAYMENT_CATEGORY = "supplier_payment"
EXPENSE_ACCOUNT = {"salaries": "6100", "rent": "6200", "utilities": "6300", "marketing": "6400", "maintenance": "6500",
                   "supplies": "6700", "transport": "6800", "backup": "6810",
                   # a debt the owner gave up collecting (issue #1484)
                   "bad_debt": "6110",
                   SUPPLIER_PAYMENT_CATEGORY: "2000"}
# Buying stock is not an expense and not a drawer payment: it is a receipt. Both spellings the screens used are refused
# by name, so the answer says where the purchase belongs instead of "unknown category".
PURCHASE_CATEGORIES = {"purchase", "purchases"}
# Where a category the chart does not name is booked. The write path says so in the audit rather than letting a cost
# sit in miscellaneous with nobody told.
DEFAULT_EXPENSE_ACCOUNT = "6900"
# The same row can be spelled a few ways - a hyphen, a space, the Arabic name of the payment - and only the canonical
# spelling was recognised, so a row typed as "سداد مورد" counted as a miscellaneous cost here while the P&L left it out.
_EXPENSE_CATEGORY_ALIASES = {
    "supplier_payments": SUPPLIER_PAYMENT_CATEGORY,
    "سداد_مورد": SUPPLIER_PAYMENT_CATEGORY,
    "سداد_المورد": SUPPLIER_PAYMENT_CATEGORY,
    "سداد_الموردين": SUPPLIER_PAYMENT_CATEGORY,
    "سداد_موردين": SUPPLIER_PAYMENT_CATEGORY,
}


def expense_category(raw: Optional[str]) -> str:
    """The category an expense row means, however it was typed: lower-cased, spaces and dashes read as underscores,
    and the Arabic name of a supplier payment read as the canonical one."""
    key = (raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    return _EXPENSE_CATEGORY_ALIASES.get(key, key)


def expense_account(category: Optional[str]) -> str:
    """The account an expense row is booked to; anything the chart does not name falls to 6900 (miscellaneous)."""
    return EXPENSE_ACCOUNT.get(expense_category(category), DEFAULT_EXPENSE_ACCOUNT)


def defaulted_expense_account(category: Optional[str]) -> bool:
    """True when the row's category has no account of its own and was classified as miscellaneous by default."""
    return expense_category(category) not in EXPENSE_ACCOUNT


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
OPENING_ACCOUNTS = OPENING_ASSETS + ("2000",)


def current_opening(db: Session) -> Optional[dict]:
    """The opening balances in use (highest version): {"version", "as_of", "note", "amounts": {account: Decimal}} or None."""
    v = db.query(func.max(OpeningBalance.version)).scalar()
    if v is None:
        return None
    rows = db.query(OpeningBalance).filter(OpeningBalance.version == v).all()
    return {"version": v, "as_of": rows[0].as_of, "note": rows[0].note or "",
            "amounts": {r.account: _dec(r.amount) for r in rows}}


def _opening_entry(op: dict) -> Optional[dict]:
    a = op["amounts"]
    assets = sum((a.get(k, ZERO) for k in OPENING_ASSETS), ZERO)
    debt = a.get("2000", ZERO)
    equity = assets - debt  # what the owner has in the business; negative means the shop starts in deficit
    lines = [(k, a.get(k, ZERO), ZERO) for k in OPENING_ASSETS]
    lines += [("2000", ZERO, debt), ("3000", ZERO if equity >= 0 else -equity, equity if equity >= 0 else ZERO)]
    return _entry(op["as_of"], "opening", "Opening balances", lines)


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
    """The opening-balance entry, when the opening was taken inside the window."""
    out: list[dict] = []
    out: list[Optional[dict]] = []
    op = current_opening(db) if not branch_id else None  # the opening balances belong to the whole shop
    if op and first <= op["as_of"] <= last:
        out.append(_opening_entry(op))

    return out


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


def _receipt_movements(db: Session, po_ids: list) -> dict:
    """The stock movements that record each order's receipts, oldest first (#2150)."""
    receipts: dict = {}
    if not po_ids:
        return receipts
    for m in (db.query(StockMovement)
              .filter(StockMovement.movement_type == "purchase", StockMovement.reference_type == "PO",
                      StockMovement.reference_id.in_(po_ids))
              .order_by(StockMovement.created_at, StockMovement.id).all()):
        receipts.setdefault(m.reference_id, []).append(m)
    return receipts


def receipt_tax_splits(po, moves) -> list:
    """One row per receipt of an order: its day, the value it brought, and the share of the order's input VAT that
    lands with it.

    The order's VAT is split by value across its receipts, each one carrying the difference so they together carry
    exactly the order's tax (the proportion the receipt loads on the supplier balance, #1878). A movement with no cost
    stamp cannot be dated by value and is dropped; an order with no receipt movement at all has no rows, and its
    caller keeps the single figure on the order's own date.

    The ledger's "Goods received" entry and the VAT report both read this one function: a month cannot get one tax
    figure from the books and another from the return (#1967)."""
    pairs = [(m, _movement_value(m)) for m in moves]
    pairs = [(m, v) for m, v in pairs if v != ZERO]
    if not pairs:
        return []
    whole = sum((v for _, v in pairs), ZERO)
    tax_total = _dec(po_tax_share(po))
    out = []
    cum = ZERO
    for m, v in pairs:
        tax = tax_proportion(tax_total, cum + v, whole) - tax_proportion(tax_total, cum, whole)
        cum += v
        out.append((m.created_at.date(), v, tax))
    return out


def purchase_input_vat(db: Session, first: date, last: date, branch_id: Optional[int]) -> tuple:
    """The input VAT of a month, and how many orders had a receipt in it: each receipt carries its own share, on its
    own day (#1967).

    Input VAT belongs to the month the goods arrived in, not the month the order was written or first delivered: an
    order delivered in two months carries part of its tax in each, so a month that was already reported does not move
    when the rest of the order arrives. An order with no receipt movement to read (older rows, seeded demo data)
    keeps the single figure on its own date, exactly as `_purchase_entries` books it."""
    pq = db.query(PurchaseOrder).filter(PurchaseOrder.status.in_(("received", "partial")))
    if branch_id:
        pq = pq.filter(PurchaseOrder.branch_id == branch_id)
    pos = pq.all()
    receipts = _receipt_movements(db, [p.id for p in pos])
    total = ZERO
    orders: set = set()
    for po in pos:
        splits = receipt_tax_splits(po, receipts.get(po.id, []))
        if not splits:
            day = po.received_date or po.order_date
            if day and first <= day <= last:
                orders.add(po.id)
                total += _dec(po_tax_share(po))
            continue
        for day, _value, tax in splits:
            if first <= day <= last:
                orders.add(po.id)
                total += tax
    return total, len(orders)


def input_vat_for_month(db: Session, first: date, last: date, branch_id: Optional[int] = None) -> dict:
    """The month's input VAT, with the two counts that say why it is zero (#2281).

    Goods received carry the supplier's tax on the day each receipt happened (`purchase_input_vat`); goods that went
    back to the supplier take their share of that tax with them, so the supplier's credit notes in the month come off
    it. One function, because the close freezes this figure and the VAT return prints it: two implementations would
    freeze one number and file another (#1889)."""
    gross, orders = purchase_input_vat(db, first, last, branch_id)
    input_vat = gross
    notes_applied = 0
    for n in db.query(SupplierCreditNote).all():
        day = n.created_at.date() if n.created_at else None
        if not (day and first <= day <= last and n.tax_amount):
            continue
        if branch_id:
            # the batch's branch; an older note with no batch falls back to its order's branch (see _note_branch)
            branch_of_note = None
            if n.batch_id:
                b = db.query(MedicineBatch).filter(MedicineBatch.id == n.batch_id).first()
                branch_of_note = b.branch_id if b else None
            if branch_of_note is None and n.purchase_order_id:
                po = db.query(PurchaseOrder).filter(PurchaseOrder.id == n.purchase_order_id).first()
                branch_of_note = po.branch_id if po else None
            if branch_of_note != branch_id:
                continue
        input_vat -= D(n.tax_amount)
        notes_applied += 1
    return {"input_vat": money_round(input_vat), "gross": money_round(gross),
            "orders": orders, "notes": notes_applied}


def vat_figures(db: Session, first: date, last: date, branch_id: Optional[int] = None) -> dict:
    """The three figures a VAT return is filed on: the output tax, the input VAT and the payable.

    Frozen into the month's close, so a month that was already filed can be compared with what it computes to today
    instead of silently changing under a rule fix (#1889). One function for both readers: the return prints these
    numbers and the close stores them."""
    lo = datetime.combine(first, datetime.min.time())
    hi = datetime.combine(last + timedelta(days=1), datetime.min.time())
    output = money_round(D(totals(sale_effects(db, lo, hi, branch_id))["tax"]))
    input_vat = input_vat_for_month(db, first, last, branch_id)["input_vat"]
    return {"output_vat": output, "input_vat": input_vat,
            "net_vat_payable": money_round(output - input_vat)}


def _purchase_entries(db: Session, first: date, last: date, branch_id: Optional[int]) -> list[dict]:
    """Goods received, with the supplier's input VAT when the order carries it.

    One entry per receipt, dated on the day the receipt happened (#2150). The order's own date is not the event's
    date: a second delivery in December used to be booked on the order's first receipt day in November, moving a
    month the owner had already closed and reported. The receipt posts a StockMovement carrying both its day and the
    value it brought, so the entry follows the movement; the order's VAT is split by value across the receipts by
    `receipt_tax_splits`, the same split the VAT report reads (#1967). An order with no receipt movement to read
    (older rows, seeded demo data) keeps the single entry on its own date, exactly as before.
    """
    out: list[dict] = []
    pq = db.query(PurchaseOrder).options(joinedload(PurchaseOrder.items)).filter(
        PurchaseOrder.status.in_(("received", "partial")))
    if branch_id:
        pq = pq.filter(PurchaseOrder.branch_id == branch_id)
    pos = pq.all()
    receipts = _receipt_movements(db, [p.id for p in pos])
    for po in pos:
        splits = receipt_tax_splits(po, receipts.get(po.id, []))
        if not splits:
            day = po.received_date or po.order_date
            if day and first <= day <= last:
                v = _dec(po_received_value(po))
                # Input VAT (issue 242, #1878): unit costs are NET of the supplier invoice's VAT, so the payable is
                # the received value PLUS the tax that belongs to the goods that arrived - the same proportion the
                # receipt loads onto the supplier balance. A half-received order carries half its tax, not the whole
                # invoice's, because VAT on goods that never came is not input VAT. The 2100 debit nets the output VAT.
                tax = _dec(po_tax_share(po))
                out.append(_entry(day, "purchases", f"Goods received {po.po_number}",
                                  [("1200", v, ZERO), ("2100", tax, ZERO), ("2000", ZERO, v + tax)] if tax else
                                  [("1200", v, ZERO), ("2000", ZERO, v)]))
            continue
        for day, v, tax in splits:
            if first <= day <= last:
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
    """Money received from customers against their debt, booked to the branch that owns the invoice it paid (#2006).

    The shop's books stay one entry per payment: cash in, receivable down. A branch's books need two, because the
    drawer that took the money and the invoice that carried the debt can be different branches - cash in the collecting
    branch, the receivable down in the invoice's branch, and 1150 carrying the difference between them so each branch's
    page still balances on its own. A payment from before this revision carries no allocation and books as it did.
    """
    out: list[dict] = []
    window = (CustomerPayment.created_at >= lo, CustomerPayment.created_at < hi)
    if branch_id is None:
        for p in db.query(CustomerPayment).filter(*window).all():
            a = _dec(p.amount)
            out.append(_entry(p.created_at.date(), "customer_payments", f"Customer payment #{p.id}",
                              [(money_account(p.method), a, ZERO), ("1100", ZERO, a)]))
        return out
    for p in db.query(CustomerPayment).filter(*window, CustomerPayment.branch_id == branch_id).all():
        own = foreign = ZERO
        for a in db.query(CustomerPaymentAllocation).filter(CustomerPaymentAllocation.payment_id == p.id).all():
            sale_branch = db.query(Sale.branch_id).filter(Sale.id == a.sale_id).scalar()
            if sale_branch == branch_id:
                own += _dec(a.amount)
            else:
                foreign += _dec(a.amount)
        total = _dec(p.amount)
        unnamed = total - own - foreign  # a payment with no allocation: the rows written before this revision
        lines = [(money_account(p.method), total, ZERO)]
        if own + unnamed:
            lines.append(("1100", ZERO, own + unnamed))
        if foreign:
            lines.append(("1150", ZERO, foreign))
        out.append(_entry(p.created_at.date(), "customer_payments", f"Customer payment #{p.id}", lines))
    rows = (db.query(CustomerPaymentAllocation, CustomerPayment, Sale)
            .join(CustomerPayment, CustomerPayment.id == CustomerPaymentAllocation.payment_id)
            .join(Sale, Sale.id == CustomerPaymentAllocation.sale_id)
            .filter(*window, Sale.branch_id == branch_id, CustomerPayment.branch_id != branch_id).all())
    per_payment: dict = {}
    for a, p, _sale in rows:
        prev = per_payment.get(p.id)
        per_payment[p.id] = (p, (prev[1] if prev else ZERO) + _dec(a.amount))
    for pid, (p, amount) in per_payment.items():
        out.append(_entry(p.created_at.date(), "customer_payments",
                          f"Customer payment #{p.id} collected in branch {p.branch_id}",
                          [("1150", amount, ZERO), ("1100", ZERO, amount)]))
    return out


def _claim_settlement_entries(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> list[dict]:
    """Insurance company settlements: the money in the account it arrived in, the receivable down in the branch whose
    claim it settled (#1724).

    The shop's books stay one entry per settlement: money in, the company's receivable down. A branch's books need two,
    for the same reason a customer payment needs two (#2006): the drawer that took the money and the claim that carried
    the receivable can be different branches. Before this, the whole 1110 credit landed in the collecting branch, so a
    settlement taken at branch 2 for a branch-1 claim left branch 2 with a negative receivable and branch 1 still
    showing the claim as owed - the debt paid and both branches wrong about it."""
    out: list[dict] = []
    window = (ClaimSettlement.created_at >= lo, ClaimSettlement.created_at < hi)
    # a reversal is its own entry, on its own day: the settlement's entry stays in the month the money was banked in,
    # and the mirror goes in the month it was taken back (#1981). Both are read from the row, so the two legs cannot
    # be posted one without the other.
    rwindow = (ClaimSettlement.reversed_at >= lo, ClaimSettlement.reversed_at < hi)

    def mirrored(lines: list) -> list:
        return [(account, credit, debit) for account, debit, credit in lines]

    if branch_id is None:
        for st in db.query(ClaimSettlement).filter(*window).all():
            a = _dec(st.amount)
            out.append(_entry(st.created_at.date(), "claim_settlements", f"Company settlement #{st.id}",
                              [(money_account(st.method), a, ZERO), ("1110", ZERO, a)]))
        for st in db.query(ClaimSettlement).filter(*rwindow).all():
            a = _dec(st.amount)
            out.append(_entry(st.reversed_at.date(), "claim_settlements", f"Company settlement #{st.id} reversed",
                              [("1110", a, ZERO), (money_account(st.method), ZERO, a)]))
        return out

    def branch_lines(st) -> list:
        """One settlement in this branch's books: the money in, the receivable down for this branch's own claims (and
        for the rows written before allocations existed), and the clearing account for another branch's claims."""
        own = foreign = ZERO
        for al in db.query(ClaimSettlementAllocation).filter(ClaimSettlementAllocation.settlement_id == st.id).all():
            claim_branch = (db.query(Sale.branch_id).join(SaleClaim, SaleClaim.sale_id == Sale.id)
                            .filter(SaleClaim.id == al.claim_id).scalar())
            if claim_branch == branch_id:
                own += _dec(al.amount)
            else:
                foreign += _dec(al.amount)
        total = _dec(st.amount)
        unnamed = total - own - foreign  # a settlement with no allocations: the rows written before this revision
        lines = [(money_account(st.method), total, ZERO)]
        if own + unnamed:
            lines.append(("1110", ZERO, own + unnamed))
        if foreign:
            lines.append(("1150", ZERO, foreign))
        return lines

    for st in db.query(ClaimSettlement).filter(*window, ClaimSettlement.branch_id == branch_id).all():
        out.append(_entry(st.created_at.date(), "claim_settlements", f"Company settlement #{st.id}", branch_lines(st)))
    for st in db.query(ClaimSettlement).filter(*rwindow, ClaimSettlement.branch_id == branch_id).all():
        out.append(_entry(st.reversed_at.date(), "claim_settlements", f"Company settlement #{st.id} reversed",
                          mirrored(branch_lines(st))))
    def foreign_side(stamp, label: str) -> None:
        """The other branch's half: the claim is this branch's, the money arrived elsewhere."""
        rows = (db.query(ClaimSettlementAllocation, ClaimSettlement, Sale)
                .join(ClaimSettlement, ClaimSettlement.id == ClaimSettlementAllocation.settlement_id)
                .join(SaleClaim, SaleClaim.id == ClaimSettlementAllocation.claim_id)
                .join(Sale, Sale.id == SaleClaim.sale_id)
                .filter(*stamp, Sale.branch_id == branch_id, ClaimSettlement.branch_id != branch_id).all())
        per_settlement: dict = {}
        for al, st, _sale in rows:
            prev = per_settlement.get(st.id)
            per_settlement[st.id] = (st, (prev[1] if prev else ZERO) + _dec(al.amount))
        for _sid, (st, amount) in per_settlement.items():
            day = st.created_at.date() if stamp is window else st.reversed_at.date()
            lines = [("1150", amount, ZERO), ("1110", ZERO, amount)]
            out.append(_entry(day, "claim_settlements", f"Company settlement #{st.id} {label} {st.branch_id}",
                              lines if stamp is window else mirrored(lines)))

    foreign_side(window, "collected in branch")
    foreign_side(rwindow, "reversed, collected in branch")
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
        category = expense_category(e.category)
        account = EXPENSE_ACCOUNT.get(category, DEFAULT_EXPENSE_ACCOUNT)
        if category == BAD_DEBT_CATEGORY:
            # Checked before the payment method on purpose: a write-off and a stock loss both move no money (both
            # are booked with payment_method "internal"), so only the category says which asset came off the books -
            # the receivable, not the shelf. Money the pharmacy decided not to collect: the loss, and the receivable
            # it was. A money account here would say cash or a bank paid it, which is the opposite of what happened.
            out.append(_entry(e.expense_date, "expenses", f"Expense #{e.id} {e.category} (debt written off)",
                              [(account, a, ZERO), (RECEIVABLE_ACCOUNT, ZERO, a)]))
            continue
        if category == SUPPLIER_PAYMENT_CATEGORY:
            # A supplier payment recorded as an expense row pays a payable down; it is not a cost of the month. An
            # expense account here counted the purchase twice - the bill that created the debt already did - and the
            # P&L and the drawer both leave the row out, so the two reports differed by exactly the payment.
            out.append(_entry(e.expense_date, "expenses", f"Expense #{e.id} {e.category} (supplier payment)",
                              [(account, a, ZERO), (money_account(e.payment_method), ZERO, a)]))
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

# Stock that arrived with no document behind it. A batch typed onto the shelf by hand posts a `purchase` movement
# with no purchase order (medicines_service.add_medicine_batch): the goods are real and the shelf is up, but no
# supplier invoiced them, so the receipt entry below never sees it and 1200 stayed at its old value while the shelf
# grew by 250,000.00 in one measured case (#2299). The `purchase` rows that DO carry a PO are the receipt's own entry
# and are skipped here by the reference filter, so nothing is counted twice.
STOCK_GAIN_MOVEMENTS = ("adjustment_in", "purchase")
STOCK_ADJUSTMENT_REFERENCE = "ADJUSTMENT"
STOCK_PURCHASE_REFERENCE = "PO"

# A lot sent back to a supplier the batch never named: the credit note is written only when the batch carries a
# supplier, so this movement has nobody to credit and no expense row of its own. Measured on 796f8eed: ten boxes at
# 50.00 left the shelf, no credit note, no expense, and 1200 stayed at -10,768.00. The two references below are the
# ones something else already books - the supplier credit note, and a cancelled order leaving the receipt entries.
STOCK_UNCREDITED_MOVEMENTS = ("return_supplier",)
BOOKED_ELSEWHERE_REFERENCES = ("SUPPLIER_RETURN", "PO_CANCEL")

# The first stock movement a medicine ever has is its opening stock: a new medicine's initial quantity, the CSV row
# that creates it, or the catalog import. With an opening figure its value is stated once there, so booking it here as
# well would count the same goods twice (#1516). With no figure nothing else states it, so the movement is booked as
# what it is - opening stock, Dr 1200 / Cr 3000 against the owner's equity and never the P&L - and
# recognised_opening_stock() lists every entry that rule books, so the owner can see the total and challenge it (#1689).
# Every LATER increase on a medicine that already moved is a real change to the shelf and is booked. The test is the
# stored movement, not the path that wrote it, so a new screen that raises stock is read by the ledger the day it ships
# instead of needing its own line here (#2299).
#   movement_type -> what the books do with it, read by tests/test_stock_movement_outcomes.py
MOVEMENT_LEDGER_OUTCOME = {
    "sale": "sale entry (revenue, VAT, cost of goods sold)",
    "refund": "refund entry (the VAT and the cost come back)",
    "purchase": "receipt entry with a PO; stock adjustment when there is no PO",
    "adjustment_in": "stock adjustment, unless it is the medicine's opening stock",
    "adjustment_out": "stock adjustment",
    "stocktake": "stocktake variance, netted per session",
    "disposal": "expense (expired batch)",
    "damage": "expense (damage loss)",
    "return_supplier": "supplier credit note; the cancelled order leaving the receipt entries; a stock loss when the "
                       "batch names no supplier",
    "transfer_in": "nets with transfer_out: an internal move, no value change",
    "transfer_out": "nets with transfer_in: an internal move, no value change",
}

def inventory_opening_warning(db: Session) -> Optional[dict]:
    """The owner's opening stock figure against the stock the records already carried on the day before it.

    The figure is the opening balance of the stock records, so on a shop that starts from nothing there is nothing to
    warn about: the records begin at the figure and every later movement adds to it (#1516). The warning is for the
    real case - stock the records already knew about before the opening date, so the figure and the shelf are two
    different statements of the same goods and only the owner can say which is right.

    `difference` here means the same thing it means on the opening screen: the figure minus what the records say as of
    the opening day, so the two endpoints cannot report two different numbers under one name. The stock the records
    carried before that day is a different fact and has its own field, `records_before_opening`."""
    op = current_opening(db)
    if not op:
        return None
    entered = money_round(D(op["amounts"].get("1200", 0)))
    if entered == ZERO:
        return None
    # what the records carried before the opening day: stock that moved on the opening day itself is part of the
    # figure, stock that moved before it is what the figure has to agree with
    before = stock_value_at(db, op["as_of"] - timedelta(days=1))
    if before == ZERO:
        return None  # a fresh shop: the figure IS the opening balance of the records
    stock_value = stock_value_at(db, op["as_of"])  # the records on the opening day: the figure plus that day's movements
    diff = money_round(entered - stock_value)
    if before < ZERO:
        en_before = (f"{money_float(before):,.2f} EGP, which is less than nothing: more had left the shelf than was "
                     f"ever entered, so the records stood {money_float(abs(before)):,.2f} EGP in the negative when the "
                     "figure was entered.")
        ar_before = (f"{money_ar(before)} ج.م، وده أقل من صفر: اللي خرج من الرف أكتر من اللي اتسجل، فالسجلات كانت "
                     f"{money_ar(abs(before))} ج.م بالسالب وقت ما الرقم اتسجل.")
    else:
        en_before = f"{money_float(before):,.2f} EGP of stock that the figure does not account for."
        ar_before = f"{money_ar(before)} ج.م مخزون الرقم مش حاسبهم."
    return {
        "as_of": op["as_of"].isoformat(),
        "entered": money_float(entered),
        "records_before_opening": money_float(before),
        "stock_value": money_float(stock_value),
        "difference": money_float(diff),
        "message_en": (f"The opening stock figure for {op['as_of'].isoformat()} is {money_float(entered):,.2f} EGP. "
                       f"Before that day the stock records already carried " + en_before +
                       f" As of the opening day the figure and the records differ by {money_float(diff):,.2f} EGP, "
                       f"{'the records being higher' if diff < 0 else 'the figure being higher'}. This difference does "
                       "not settle itself: count the shelf by item and correct the quantities, or correct the figure."),
        "message_ar": (f"رقم المخزون الافتتاحي المسجل في {op['as_of'].isoformat()} هو {money_ar(entered)} ج.م. "
                       f"وقبل التاريخ ده سجلات المخزون كان فيها " + ar_before +
                       f" ويوم الافتتاح الرقم والسجلات بينهم فرق {money_ar(diff)} ج.م. والفرق ده مش هيتصلح لوحده. "
                       "اعمل جرد بالأصناف وصحح الكميات، أو صحح الرقم."),
        "next_step_ar": "اعمل جرد بالأصناف لتوزيع رقم الافتتاح على الرف، وبعدها الفرق بيقفل لوحده.",
        "next_step_en": "Count the shelf by item so the opening figure is spread over the stock; the difference closes "
                        "once the quantities are right.",
    }


def opening_stock_share(db: Session, branch_id: Optional[int]) -> Decimal:
    """The owner's opening stock figure as one branch's records carry it.

    The owner states one figure for the shop, and it is the opening balance of the records, so it has to reach the
    branches: a single-branch shop carries all of it, and a shop with several branches splits it evenly, the remainder
    on the first branch, until the owner counts each branch on its own. Every branch's share adds back up to the
    figure the owner entered (#1516)."""
    op = current_opening(db)
    if not op:
        return ZERO
    entered = money_round(D(op["amounts"].get("1200", 0)))
    if entered == ZERO or branch_id is None:
        return entered
    ids = [r[0] for r in db.query(Branch.id).order_by(Branch.id).all()]
    if branch_id not in ids:
        return ZERO
    return allocate_money(entered, [1] * len(ids))[ids.index(branch_id)]


def shelf_cost_value_at(db: Session, as_of: date) -> dict:
    """What the item records say the shelf was worth at cost on `as_of` (#1720, #2078).

    The records of the items are the batch rows, valued at what they were bought for - the same rows `1200` is
    compared against on the balance sheet (`shelf_cost_value`), so the opening screen and the sheet cannot be reading
    two different things. Only rows that existed on the date are counted; a row whose quantity is there but whose cost
    is not is named instead of being read as worth nothing."""
    hi = datetime.combine(as_of + timedelta(days=1), datetime.min.time())
    rows = (db.query(MedicineBatch).options(joinedload(MedicineBatch.medicine))
            .filter(MedicineBatch.created_at < hi).all())
    from app.shared.services import tablets_per_box
    total, unvalued = ZERO, 0
    for b in rows:
        pack = max(1, tablets_per_box(b.medicine)) if b.medicine is not None else 1
        cost = D(b.purchase_price or 0)
        held = D(b.quantity or 0) + (D(b.loose_units or 0) / D(pack))
        if cost == ZERO and held > ZERO:
            unvalued += 1
        total += D(b.quantity or 0) * cost + (D(b.loose_units or 0) * cost / D(pack))
    return {"as_of": as_of.isoformat(), "value": money_round(total), "batch_rows": len(rows),
            "unvalued_batches": unvalued}


def shelf_cost_value(db: Session) -> Decimal:
    """What the batch rows say the shelf is worth at cost, every status included (#2078).

    This is the other side of the stock line: the goods themselves, counted at what they were bought for. Expired and
    quarantined batches are in it because the books paid for them and still carry them; a valuation screen that leaves
    them out is answering a different question, and comparing the two would report the expired stock as a gap every
    day. A batch row with no movement behind it - a restore that lost the movements, a hand-fix in SQL - shows up here
    and nowhere else, which is the case #2078 is about."""
    from app.shared.services import tablets_per_box
    total = ZERO
    rows = db.query(MedicineBatch).options(joinedload(MedicineBatch.medicine)).all()
    for b in rows:
        pack = max(1, tablets_per_box(b.medicine)) if b.medicine is not None else 1
        cost = D(b.purchase_price or 0)
        total += D(b.quantity or 0) * cost + (D(b.loose_units or 0) * cost / D(pack))
    return money_round(total)


def stock_value_at(db: Session, as_of: date, branch_id: Optional[int] = None) -> Decimal:
    """What the stock records say the shelf was worth at the end of `as_of`.

    The records start from the owner's opening stock figure - a shop that opened with 2,000.00 of stock begins its
    records at 2,000.00 - and every movement from the opening date on adds to it or takes from it. Stock that moved
    before the opening date is already inside the figure and is not added again, which is what keeps a purchase or a
    catalog import after the opening from being counted twice (#1516). This is the number 1200 carries."""
    return stock_value_detail(db, as_of, branch_id)["value"]


def stock_value_detail(db: Session, as_of: date, branch_id: Optional[int] = None) -> dict:
    """`stock_value_at`'s figure, and what that figure could not price (#2542).

    Every movement is valued from the best record that exists - its own cost stamp, then the batch it points at. A row
    with neither cannot be valued at all, and reading it as nothing leaves the total quietly short with no name on it.
    Those rows are counted here with their tablets, so a report can say what it left out instead of printing a figure
    that is missing a term."""
    op = current_opening(db)
    hi = datetime.combine(as_of + timedelta(days=1), datetime.min.time())
    q = db.query(StockMovement).filter(StockMovement.created_at < hi)
    total = ZERO
    if op and op["as_of"] <= as_of:
        total += opening_stock_share(db, branch_id)
        q = q.filter(StockMovement.created_at >= datetime.combine(op["as_of"], datetime.min.time()))
    if branch_id:
        q = q.filter(StockMovement.branch_id == branch_id)
    value, unpriced_rows, unpriced_quantity = _value_movements(q)
    total += value
    return {"as_of": as_of.isoformat(), "value": money_round(total),
            "unpriced_rows": unpriced_rows, "unpriced_quantity": unpriced_quantity}


def _value_movements(q):
    """The money in a set of stock movements, and what could not be priced in it (#2542)."""
    total = ZERO
    unpriced_rows, unpriced_quantity = 0, 0
    for m in q.all():
        per_tablet = movement_unit_cost(m)
        if per_tablet is None:
            unpriced_rows += 1
            unpriced_quantity += abs(int(m.quantity_change or 0))
            continue
        total += money_round(D(m.quantity_change) * per_tablet)
    return total, unpriced_rows, unpriced_quantity


def movement_unit_cost(m) -> Optional[Decimal]:
    """What one tablet of this movement cost, from the best record that exists (#2542).

    The movement's own stamp first - `unit_cost_per_tablet`, or `unit_cost` over the pack the row was posted under -
    because that is the price it was written with and a later pack edit must not reinterpret it. Then the batch it
    points at: `purchase_price` is what the shop actually paid for that unit, divided by the pack. Only when neither
    exists is the row unpriceable, and then the caller says so rather than reading it as nothing.

    `cost_basis` is the mark that says `unit_cost` means something: the column defaults to 0.0000, so a row written
    without a price stores a zero rather than NULL, and a check for NULL alone never fires. A NULL basis with a zero
    cost is the row that has no price at all - the reason a valuation used to come out short with nothing to show
    for it."""
    if m.unit_cost_per_tablet is not None:
        return D(m.unit_cost_per_tablet)
    if m.cost_basis and m.unit_cost is not None and m.units_per_box:
        return D(m.unit_cost) / D(m.units_per_box)
    batch = getattr(m, "batch", None)
    if batch is not None and batch.purchase_price is not None:
        pack = int(m.units_per_box or 0)
        if pack <= 0:
            pack = tablets_per_box(batch.medicine) if batch.medicine is not None else 1
        return D(batch.purchase_price) / D(max(1, pack))
    return None


def _movement_value(m) -> Decimal:
    """What one stock movement was worth: its quantity at `movement_unit_cost`, and zero when the row cannot be
    priced at all. The zero is never the whole story - `stock_value_detail` counts those rows and their tablets - and
    a row whose batch is priced is valued from that batch instead of falling out of the total."""
    per_tablet = movement_unit_cost(m)
    if per_tablet is None:
        return ZERO
    return money_round(D(m.quantity_change) * per_tablet)


def _stock_loss_entries(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> list[dict]:
    """Stock that moved without a sale and without an expense row: a manual adjustment out, a stocktake count, or
    stock found on the shelf through the adjustment screen.

    All of them used to reach the shelf and nothing else, so the figure never appeared in any report (#1485, #1516).
    A stocktake is netted per session: a count that is short in one batch and over in another posts one line for the
    net, not two that cancel, because the session is the event the owner approved. A gain debits 1200 and credits
    6900, the same two accounts the loss moves the other way, so a month that both lost and found stock shows the net.

    The opening date is the boundary, not the medicine's first movement (#1516). The owner's figure is the value of the
    stock on the day it is entered, so a movement dated before that day is already inside it and is not booked again,
    while a movement dated on or after it changed the shelf and has to reach 1200 - a catalog import or a hand-typed
    batch on a medicine that never moved before is still stock the shelf gained. 1200 has to equal the stock actually
    on hand whatever put it there, and the other side of that entry is the gain in 6900.
    """
    out: list[dict] = []
    q = db.query(StockMovement).filter(
        StockMovement.movement_type.in_(STOCK_LOSS_MOVEMENTS + STOCK_GAIN_MOVEMENTS + STOCK_UNCREDITED_MOVEMENTS),
        StockMovement.created_at >= lo, StockMovement.created_at < hi)
    # the snapshot replaces every day before its own, so stock that moved before the opening date is already inside
    # the owner's figure and must not be booked a second time (#1516)
    opened_on = (current_opening(db) or {}).get("as_of")
    if opened_on:
        q = q.filter(StockMovement.created_at >= datetime.combine(opened_on, datetime.min.time()))
    if branch_id:
        q = q.filter(StockMovement.branch_id == branch_id)
    rows = q.order_by(StockMovement.id).all()
    # opening stock is the medicine's FIRST movement, read off the stored rows rather than off the path's name
    first_move = dict(db.query(StockMovement.medicine_id, func.min(StockMovement.id))
                      .group_by(StockMovement.medicine_id).all())
    names = {u.id: (u.full_name_en or u.username or f"user {u.id}") for u in db.query(User).all()}
    med_names = {m.id: (m.name_en or m.name_ar or f"medicine {m.id}") for m in db.query(Medicine).all()}
    per_session: dict = {}
    session_day: dict = {}
    for m in rows:
        if m.movement_type == "purchase" and (m.reference_type or "") == STOCK_PURCHASE_REFERENCE:
            continue  # the receipt's own entry: _purchase_entries books it with the supplier's input VAT
        if m.movement_type in STOCK_UNCREDITED_MOVEMENTS and (m.reference_type or "") in BOOKED_ELSEWHERE_REFERENCES:
            continue  # the supplier credit note books it, or the cancelled order took its receipt entries with it
        if (m.movement_type in STOCK_GAIN_MOVEMENTS and first_move.get(m.medicine_id) == m.id
                and opened_on is None):
            # With no opening figure nothing else states this medicine's starting value, so its first movement IS that
            # value: it is opening stock, not a gain, and its other side is the owner's opening equity (3000), the same
            # account the owner's own figure posts to. Leaving it out of the books entirely left 1200 short of the stock
            # records by the value of every medicine's first movement, and 1200 has to equal the stock on hand whatever
            # put it there (#1689). The memo names the medicine and the movement, and recognised_opening_stock() lists
            # every entry this rule books, so the owner can see the total and challenge any line of it.
            value = _movement_value(m)
            if value != ZERO:
                name = med_names.get(m.medicine_id, f"medicine {m.medicine_id}")
                out.append(_entry(m.created_at.date(), "opening_stock",
                                  f"Opening stock of {name}: recognised from its first stock movement #{m.id}",
                                  [(INVENTORY_ACCOUNT, value, ZERO), ("3000", ZERO, value)] if value > 0 else
                                  [(INVENTORY_ACCOUNT, ZERO, -value), ("3000", -value, ZERO)]))
            continue
        value = _movement_value(m)
        if m.movement_type == "stocktake":
            per_session[m.reference_id] = per_session.get(m.reference_id, ZERO) + value
            session_day.setdefault(m.reference_id, m.created_at.date())
            continue
        if value == ZERO:
            continue
        direction = "in" if m.movement_type in STOCK_GAIN_MOVEMENTS else "out"
        # the person and the day the movement happened: "stock appeared from nowhere" has to be traceable, and a
        # correct total with no explanation behind it is not something the owner can act on
        who = names.get(m.user_id, "unknown user")
        out.append(_entry(m.created_at.date(), "stock_loss",
                          f"Stock adjustment {direction} #{m.id} by {who} ({m.reason or 'no reason'})",
                          [("6900", -value, ZERO), (INVENTORY_ACCOUNT, ZERO, -value)] if value < 0 else
                          [(INVENTORY_ACCOUNT, value, ZERO), ("6900", ZERO, value)]))
    for session_id, value in sorted(per_session.items(), key=lambda kv: (kv[0] is None, kv[0])):
        if value == ZERO:
            continue
        out.append(_entry(session_day.get(session_id) or lo.date(), "stock_loss", f"Stocktake #{session_id} variance",
                          [("6900", -value, ZERO), (INVENTORY_ACCOUNT, ZERO, -value)] if value < 0 else
                          [(INVENTORY_ACCOUNT, value, ZERO), ("6900", ZERO, value)]))
    return out


def recognised_opening_stock(db: Session, as_of: Optional[date] = None) -> list[dict]:
    """Every medicine whose starting value was recognised from its first stock movement, and the amount it booked.

    With no opening figure nothing else states a medicine's starting value, so the first movement a medicine ever had
    is that value and posts Dr 1200 / Cr 3000 instead of to the P&L (#1689). This lists what that rule booked, line by
    line, so the owner can see the total and challenge any entry rather than meeting it for the first time in an audit.
    With an opening figure the date decides and the rule books nothing, so this is empty."""
    if current_opening(db):
        return []
    hi = datetime.combine((as_of or clock.today()) + timedelta(days=1), datetime.min.time())
    first_move = dict(db.query(StockMovement.medicine_id, func.min(StockMovement.id))
                      .group_by(StockMovement.medicine_id).all())
    names = {m.id: (m.name_en or m.name_ar or f"medicine {m.id}") for m in db.query(Medicine).all()}
    out: list[dict] = []
    rows = (db.query(StockMovement)
            .filter(StockMovement.movement_type.in_(STOCK_GAIN_MOVEMENTS), StockMovement.created_at < hi)
            .order_by(StockMovement.id).all())
    for m in rows:
        if first_move.get(m.medicine_id) != m.id:
            continue
        value = _movement_value(m)
        if value == ZERO:
            continue
        out.append({"date": m.created_at.date().isoformat(), "movement_id": m.id, "medicine_id": m.medicine_id,
                    "medicine": names.get(m.medicine_id, f"medicine {m.medicine_id}"), "amount": money_float(value)})
    return out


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


def _shift_float_entries(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> list[dict]:
    """The change float a shift opens with moves from the safe into the drawer, and back when the shift closes.

    It is a transfer between two asset accounts: no income and no expense, because the pharmacy is neither richer nor
    poorer for moving its own cash between its own boxes. Without it the drawer account counted the float as money the
    day earned, and the till never matched the ledger (#1882).
    """
    out: list[dict] = []
    q = db.query(Shift).filter(Shift.opening_cash.isnot(None), Shift.opening_cash != 0)
    if branch_id:
        q = q.filter(Shift.branch_id == branch_id)
    for sh in q.all():
        amount = _dec(sh.opening_cash)
        if amount <= ZERO:
            continue
        if sh.opened_at and lo <= sh.opened_at < hi:
            out.append(_entry(sh.opened_at.date(), "shift_float", f"Change float into drawer, shift #{sh.id}",
                              [("1000", amount, ZERO), ("1005", ZERO, amount)]))
        # only a shift that is closed has given the float back: a reopened one is open again and still holds it
        if sh.closed_at and lo <= sh.closed_at < hi and sh.status == "closed":
            out.append(_entry(sh.closed_at.date(), "shift_float", f"Change float back to the safe, shift #{sh.id}",
                              [("1005", amount, ZERO), ("1000", ZERO, amount)]))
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
    out.extend(_advance_entries(db, first, last, branch_id))
    out.extend(_employer_insurance_entries(db, first, last, branch_id))
    out.extend(_statutory_settlement_entries(db, lo, hi, branch_id))
    out.extend(_shift_float_entries(db, lo, hi, branch_id))
    out.extend(_shift_variance_entries(db, lo, hi, branch_id))
    out.extend(_handover_variance_entries(db, lo, hi, branch_id))
    entries = [e for e in out if e]
    entries.sort(key=lambda e: (e["date"], e["source"], e["memo"]))
    return entries


def _sum_lines(entries: list[dict]) -> dict[str, list[Decimal]]:
    """Debit and credit per account, added up from the entry lines."""
    sums: dict[str, list[Decimal]] = {}
    for e in entries:
        for acct, d, c in e["lines"]:
            s = sums.setdefault(acct, [ZERO, ZERO])
            s[0] += d
            s[1] += c
    return sums


def opening_balances(db: Session, first: date, branch_id: Optional[int] = None) -> dict[str, list[Decimal]]:
    """What every account already carried on the day before `first`, so a period report can start from a balance
    instead of from zero (#2546).

    Read from the same `journal` the report itself uses, over everything up to the day before the window, so the two
    halves of the report cannot disagree about the same book. A window that begins at or before the start of the book
    has nothing behind it and returns `{}`."""
    before = first - timedelta(days=1)
    op = current_opening(db) if not branch_id else None  # the snapshot speaks for the whole shop only
    if op:
        if op["as_of"] > before:
            return {}  # the window starts at or before the opening: there is nothing behind it to carry
        start = op["as_of"]  # the snapshot replaces the days before it, exactly as the balance sheet reads them
    else:
        start = date(2000, 1, 1)  # no snapshot: the book is whatever the records say, from the beginning
    if first <= start:
        return {}
    return _sum_lines(journal(db, start, before, branch_id))


def trial_balance(entries: list[dict], opening: Optional[dict[str, list[Decimal]]] = None) -> dict:
    """Balanced trial balance for `entries`, each account carrying its brought-forward figure when `opening` is given.

    `opening` is code -> [debit, credit] from before the window. With it, `balance` is the account's balance at the
    end of the window and `period_balance` is what moved inside it; without it the two are the same number, which is
    what a whole-book window means. `total_debit`/`total_credit`/`net_income` are always the window's own movement:
    a closed month's figures must not change because of what happened before it."""
    sums = _sum_lines(entries)
    op = opening or {}
    rows = []
    for code in sorted(set(sums) | set(op)):
        name_en, name_ar, kind = ACCOUNTS[code]
        d, c = sums.get(code, [ZERO, ZERO])
        od, oc = op.get(code, [ZERO, ZERO])
        rows.append({"code": code, "name_en": name_en, "name_ar": name_ar, "type": kind,
                     "opening_balance": money_float(od - oc),
                     "debit": money_float(d), "credit": money_float(c),
                     "period_balance": money_float(d - c), "balance": money_float(od - oc + d - c)})
    td = sum((sums[k][0] for k in sums), ZERO)
    tc = sum((sums[k][1] for k in sums), ZERO)
    income = sum((sums[k][1] - sums[k][0] for k in sums if ACCOUNTS[k][2] == "income"), ZERO)
    expense = sum((sums[k][0] - sums[k][1] for k in sums if ACCOUNTS[k][2] == "expense"), ZERO)
    return {"accounts": rows, "total_debit": money_float(td), "total_credit": money_float(tc), "balanced": td == tc,
            "net_income": money_float(income - expense)}


def balance_sheet(db: Session, as_of: date) -> dict:
    """Assets, liabilities and equity on `as_of` (shop wide).

    On or after the opening date: the opening snapshot plus every record from that date up to `as_of`, because the
    snapshot replaces the days before it. Before the opening date: the records booked up to `as_of`, with the snapshot
    left out (it had not been taken yet) and `before_opening` true so the caller can say which sheet it is holding.
    Never an empty sheet because of the opening date: a sheet that answers every account with zero and calls itself
    `balanced` is worse than a wrong one, because nothing on the screen says a figure is missing. Equity is the
    owner's opening equity plus the profit made since (before any payroll estimate). Without opening balances the
    sheet starts from nothing, and `opening_balances_recorded` says whether the snapshot is part of this sheet."""
    op = current_opening(db)
    applies = bool(op and op["as_of"] <= as_of)  # the snapshot only speaks for the days from its own date on
    before_opening = bool(op) and not applies
    start = op["as_of"] if applies else date(2000, 1, 1)
    entries = journal(db, start, as_of)
    tb = trial_balance(entries)
    bal = {r["code"]: D(str(r["balance"])) for r in tb["accounts"]}
    # 1005 is the change float's own account: money that left the safe for a drawer and has not come back yet, so it
    # carries a credit (negative asset) while a shift is open. Leaving it out of this list is what made the sheet
    # stop balancing the moment a shift opened with a float (#1882).
    assets = {k: bal.get(k, ZERO) for k in ("1000", "1005", "1010", "1050", "1100", "1110", "1200", "1300")}
    liabilities = {k: -bal.get(k, ZERO) for k in ("2000", "2100", "2200", "2210", "2220")}
    equity_opening = -bal.get("3000", ZERO)
    profit = D(str(tb["net_income"]))
    total_assets, total_liab = sum(assets.values(), ZERO), sum(liabilities.values(), ZERO)

    def rows(d, sign=1):
        return [{"code": k, "name_en": ACCOUNTS[k][0], "name_ar": ACCOUNTS[k][1], "amount": money_float(v)} for k, v in d.items()]

    return {"as_of": as_of.isoformat(), "opening_balances_recorded": applies, "before_opening": before_opening,
            "opening_as_of": op["as_of"].isoformat() if op else None,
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
            "opening_as_of": bs["opening_as_of"], "before_opening": bs["before_opening"],
            "payables": {"ledger": money_float(ledger_ap), "suppliers": money_float(subsidiary), "difference": money_float(diff),
                         "matches": diff == ZERO, "unapplied_supplier_credit": money_float(unapplied),
                         "difference_without_unapplied_credit": money_float(diff + unapplied)},
            "receivables": {"ledger": money_float(ledger_ar), "customers": money_float(owed), "difference": money_float(ar_diff),
                            "matches": ar_diff == ZERO},
            "insurance": {"ledger": money_float(ledger_ins), "claims": money_float(claims), "difference": money_float(ins_diff),
                          "matches": ins_diff == ZERO},
            "balance_sheet_balanced": bs["balanced"]}

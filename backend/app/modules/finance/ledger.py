"""Double-entry ledger derived from the records the system already keeps (read only, no new tables).

Every sale, refund, goods receipt, supplier payment, supplier credit note and expense is turned into a balanced journal
entry on its own day, so the trial balance always balances and each figure can be traced back to its source document.
Nothing here writes. Opening balances (stock or cash that existed before the first record) are not invented: the
inventory and cash accounts show only what the records moved, and the report says so (`opening_balances_recorded`).
Money is Decimal; floats appear only in the output. Sales and refunds come from accounting.sale_effects so the ledger
agrees with the profit and loss and the VAT report."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session, joinedload

from app.models import Expense, PurchaseOrder, SupplierCreditNote, SupplierPayment
from app.modules.finance.accounting import ZERO, sale_effects
from app.modules.purchasing.purchases_service import po_received_value
from app.shared.services import D, money_float

ACCOUNTS = {
    "1000": ("Cash", "الخزنة", "asset"),
    "1010": ("Bank and cards", "البنك والبطاقات", "asset"),
    "1200": ("Inventory", "المخزون", "asset"),
    "2000": ("Accounts payable (suppliers)", "الموردين (دائنون)", "liability"),
    "2100": ("VAT payable", "ضريبة القيمة المضافة المستحقة", "liability"),
    "4000": ("Sales", "المبيعات", "income"),
    "4900": ("Sales returns", "مرتجعات المبيعات", "income"),
    "5000": ("Cost of goods sold", "تكلفة البضاعة المباعة", "expense"),
    "6100": ("Salaries", "المرتبات", "expense"),
    "6200": ("Rent", "الإيجار", "expense"),
    "6300": ("Utilities", "المرافق", "expense"),
    "6400": ("Marketing", "التسويق", "expense"),
    "6500": ("Maintenance", "الصيانة", "expense"),
    "6900": ("Other expenses", "مصروفات أخرى", "expense"),
}
EXPENSE_ACCOUNT = {"salaries": "6100", "rent": "6200", "utilities": "6300", "marketing": "6400", "maintenance": "6500"}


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


def journal(db: Session, first: date, last: date, branch_id: Optional[int] = None) -> list[dict]:
    """Balanced entries for the days first..last (both included), oldest first."""
    lo = datetime.combine(first, datetime.min.time())
    hi = datetime.combine(last + timedelta(days=1), datetime.min.time())
    out: list[Optional[dict]] = []

    for r in sale_effects(db, lo, hi, branch_id, by_day=True):
        total, tax, cost = _dec(r["total"]), _dec(r["tax"]), _dec(r["cost"])
        net, cash = total - tax, money_account(r["payment_method"])
        if r["sign"] > 0:
            out.append(_entry(r["day"], "sales", f"Sales ({r['payment_method']}) x{r['count']}",
                              [(cash, total, ZERO), ("4000", ZERO, net), ("2100", ZERO, tax), ("5000", cost, ZERO), ("1200", ZERO, cost)]))
        else:
            out.append(_entry(r["day"], "refunds", f"Refunds ({r['payment_method']}) x{r['count']}",
                              [("4900", net, ZERO), ("2100", tax, ZERO), (cash, ZERO, total), ("1200", cost, ZERO), ("5000", ZERO, cost)]))

    pq = db.query(PurchaseOrder).options(joinedload(PurchaseOrder.items)).filter(
        PurchaseOrder.status.in_(("received", "partial")))
    if branch_id:
        pq = pq.filter(PurchaseOrder.branch_id == branch_id)
    for po in pq.all():
        day = po.received_date or po.order_date
        if day and first <= day <= last:
            v = _dec(po_received_value(po))
            out.append(_entry(day, "purchases", f"Goods received {po.po_number}", [("1200", v, ZERO), ("2000", ZERO, v)]))

    payq = db.query(SupplierPayment).filter(SupplierPayment.paid_at >= lo, SupplierPayment.paid_at < hi)
    if branch_id:
        payq = payq.filter(SupplierPayment.branch_id == branch_id)
    for p in payq.all():
        a = _dec(p.amount)
        out.append(_entry(p.paid_at.date(), "supplier_payments", f"Supplier payment #{p.id}",
                          [("2000", a, ZERO), (money_account(p.payment_method), ZERO, a)]))

    if not branch_id:  # credit notes carry no branch
        for n in db.query(SupplierCreditNote).filter(SupplierCreditNote.created_at >= lo, SupplierCreditNote.created_at < hi).all():
            a = _dec(n.amount)
            out.append(_entry(n.created_at.date(), "supplier_credit", f"Credit note {n.credit_number}",
                              [("2000", a, ZERO), ("1200", ZERO, a)]))

    eq = db.query(Expense).filter(Expense.expense_date >= first, Expense.expense_date <= last)
    if branch_id:
        eq = eq.filter(Expense.branch_id == branch_id)
    for e in eq.all():
        a = _dec(e.amount)
        out.append(_entry(e.expense_date, "expenses", f"Expense #{e.id} {e.category}",
                          [(EXPENSE_ACCOUNT.get(e.category, "6900"), a, ZERO), (money_account(e.payment_method), ZERO, a)]))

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

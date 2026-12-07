"""What a closed month's figures looked like at the moment it was closed.

A closed month used to keep six numbers while every report read live data, so one movement dated inside the month
(it is allowed, because stock really does move) left the month with two different answers: the stored summary and
the reports. This module freezes the whole answer instead: every account balance, the stock valuation per branch,
and the full payload of each report a closed month is read through.

Two separate paths by design: `live_*` computes from the books, `frozen_*` returns what was stored. A caller picks
one at the top; nothing here decides "closed or not" inside a calculation.
"""
import json
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import ApiError
from app.models import AccountingPeriodClose, Branch, User
from app.modules.finance import ledger
from app.modules.finance.accounting import sale_effects, totals
from app.modules.inventory.stock_service import valuation_summary
from app.shared.services import money_float

SCHEMA_VERSION = 1
# A month's blob is a handful of tables; past this it is storing more than a month needs, and the owner hears about it.
SIZE_WARN_BYTES = 1_000_000


def build_snapshot(db: Session, month: str, first: date, next_first: date, user: User) -> dict:
    """The full frozen picture of `month`, built once, at the moment of closing."""
    # imported here, not at module level: report_extras_service imports this module to serve a closed month
    from app.modules.analytics import report_extras_service as reports

    last = next_first - timedelta(days=1)
    tb = ledger.trial_balance(ledger.journal(db, first, last))
    t = totals(sale_effects(db, datetime.combine(first, datetime.min.time()), datetime.combine(next_first, datetime.min.time())))
    stock = []
    for branch in db.query(Branch).order_by(Branch.id).all():
        stock.append({
            "branch_id": branch.id,
            "branch_name": getattr(branch, "name_ar", None) or getattr(branch, "name_en", "") or getattr(branch, "name", ""),
            "valuation": valuation_summary(db, branch.id, last, user),
        })
    from app.modules.finance.ledger_service import trial_balance_view

    payloads = {
        "profit_loss": reports.profit_loss(db, month, None, user),
        "trial_balance": trial_balance_view(first, last, None, db, user),
        "vat": reports.vat_report(db, month, None, user),
    }
    by_branch = {}
    for branch in db.query(Branch).order_by(Branch.id).all():
        by_branch[str(branch.id)] = {
            "profit_loss": reports.profit_loss(db, month, branch.id, user),
            "trial_balance": trial_balance_view(first, last, branch.id, db, user),
            "vat": reports.vat_report(db, month, branch.id, user),
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "frozen_at": clock.now().isoformat(timespec="seconds"),
        "closed_by": getattr(user, "id", None),
        # the six numbers the close screen has always shown, kept so nothing that reads them has to change
        "revenue": money_float(t["revenue"]), "tax_net": money_float(t["tax"]), "cogs": money_float(t["cogs"]),
        "net_income": tb["net_income"], "total_debit": tb["total_debit"], "total_credit": tb["total_credit"],
        "accounts": tb["accounts"],
        "stock": stock,
        # named on purpose: a report added after this month was closed has no payload here, and the reader must
        # refuse to fall back to live numbers for a closed month (see frozen_or_none).
        "reports_frozen": sorted(payloads.keys()),
        "reports": payloads,
        "reports_by_branch": by_branch,
    }


def dumps(snapshot: dict) -> str:
    return json.dumps(snapshot, ensure_ascii=False)


def size_warning(blob: str) -> Optional[str]:
    """None when the blob is a normal size; a sentence for the owner when it is not."""
    if len(blob.encode("utf-8")) <= SIZE_WARN_BYTES:
        return None
    return (f"ملخص الشهر المحفوظ حجمه {len(blob.encode('utf-8')) // 1024} كيلوبايت، أكبر من المتوقع لشهر واحد."
            " التجميد شغال، بس الشكل ده بيخزّن أكتر من اللازم — قول للمطوّر.")


def load(summary_json: str) -> dict:
    """The stored snapshot, with the shape it was written in. Old rows (six numbers, no schema_version) come back as
    version 0 so a reader can tell them apart instead of assuming fields that are not there."""
    try:
        data = json.loads(summary_json) if summary_json else {}
    except ValueError:
        return {"schema_version": 0}
    if not isinstance(data, dict):
        return {"schema_version": 0}
    data.setdefault("schema_version", 0)
    return data


def frozen_report(snapshot: dict, name: str, branch_id: Optional[int] = None):
    """The payload this report returned at close time, or None when the month was closed before the freeze existed."""
    if snapshot.get("schema_version", 0) < 1:
        return None
    if branch_id is None:
        return (snapshot.get("reports") or {}).get(name)
    return ((snapshot.get("reports_by_branch") or {}).get(str(branch_id)) or {}).get(name)


def frozen_or_none(db: Session, month: Optional[str], name: str, branch_id: Optional[int] = None):
    """The stored payload for a closed month, or None when the month is open (or was closed before the freeze).

    Callers ask this at the top and return early: a closed month never walks the live path, and an open month never
    touches the blob. That is the whole point of the split - no calculation decides for itself whether it is frozen.
    """
    if not month:
        return None
    row = db.query(AccountingPeriodClose).filter(AccountingPeriodClose.month == month).first()
    if not row:
        return None
    snapshot = load(row.summary or "")
    payload = frozen_report(snapshot, name, branch_id)
    if payload is not None:
        return payload
    if snapshot.get("schema_version", 0) < 1:
        # closed before the freeze existed: the caller computes live, and `legacy_notice` puts a visible marker on
        # the number. A closed month never answers with live figures that look like a frozen answer.
        return None
    # A closed month must never answer with live numbers: that is exactly the two-answers defect this module
    # exists to kill. Either the report was added after the month was closed, or the month was closed before the
    # freeze existed. Say so, and say what the owner can do about it.
    frozen_names = snapshot.get("reports_frozen") or []
    raise ApiError(
        409,
        "report_not_frozen",
        f"الشهر {month} مقفول، والتقرير «{name}» مش متجمّد فيه"
        + (f" (المتجمّد: {', '.join(frozen_names)})" if frozen_names else " (الشهر ده اتقفل قبل ما التجميد الكامل يتعمل)")
        + ". الأرقام اللايف مش هتتعرض لشهر مقفول — افتح الشهر واقفله تاني عشان يتجمّد بالشكل الجديد."
        f" (Month {month} is closed and report '{name}' was not frozen in it; reopen and close it again.)",
    )


def month_for_exact_range(date_from: date, date_to: date) -> Optional[str]:
    """The month whose first and last day this range is, or None for any other range.

    A month's trial balance is a filing: it has to stay what it was. A range the owner picked himself is a question,
    not a filing, so it stays live.
    """
    if date_from.day != 1:
        return None
    next_first = date(date_from.year + (date_from.month == 12), date_from.month % 12 + 1, 1)
    return date_from.strftime("%Y-%m") if date_to == next_first - timedelta(days=1) else None


def legacy_notice(db: Session, month: Optional[str]) -> dict:
    """A visible marker for a month that is closed but was closed before the freeze existed.

    Empty for an open month and for a month with a real snapshot. Used where the numbers are computed live because
    there is nothing stored to answer with: the figure is shown, and the payload says it is not the frozen one.
    """
    if not month:
        return {}
    row = db.query(AccountingPeriodClose).filter(AccountingPeriodClose.month == month).first()
    if not row:
        return {}
    if load(row.summary or "").get("schema_version", 0) >= 1:
        return {}
    return {"frozen": False,
            "frozen_notice": f"الشهر {month} مقفول بس من غير صورة متجمّدة (اتقفل قبل ما التجميد يتعمل)، فالأرقام دي "
                             "محسوبة لايف. افتح الشهر واقفله تاني عشان تتجمّد. (Closed before the freeze existed: these "
                             "figures are live. Reopen and close the month again to freeze them.)"}

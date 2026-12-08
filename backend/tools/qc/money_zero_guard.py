"""A money figure the server never sent must not print as 0.00.

`money(x ?? 0)` and `formatEGP(Number(x || 0))` turn an absent field into a zero and print it as a figure. The screen
then states, with the same confidence as a real number, that the pharmacy earned 0.00 - and nobody can tell it apart
from a true zero.

The rule: a money formatter may coerce to zero only when the same line carries the marker `counted-absent`, saying the
zero is deliberate because the field really is zero by default. Everything else is debt, listed below with its count,
so the repository is green today and a NEW line fails.

A debt entry that no longer matches is a warning, never a failure: a guard that goes red when someone pays the debt
gets deleted.

Run it directly for a readable report:
    python3 -m tools.qc.money_zero_guard --frontend ../frontend/src      (from backend/)
Exit code 1 when a new coercion appears, 0 otherwise.
"""
import argparse
import os
import re
import sys
from collections import Counter

MONEY_CALL = re.compile(r"\b(money|formatEGP|egp|fmtMoney|formatMoney)\s*\(")
ZERO_COERCE = re.compile(r"(\|\||\?\?)\s*0\b")
MARKER = "counted-absent"

# (file, call, argument) -> how many lines carry it today. The count matters: a second copy of the same coercion in
# the same file is a new line and must fail, so a bare set would let it through.
DEBT = {
    ("modules/delivery/pages/DeliveryPage.tsx", "money", "o.delivery_unremitted ?? 0"): 1,
    ("modules/purchasing/pages/SuppliersPage.tsx", "money", "e.buckets[k] || 0"): 1,
    ("modules/purchasing/pages/SuppliersPage.tsx", "money", "Number(statement.credits_applied || 0)"): 2,
    ("modules/pos/components/ReturnVoucherModal.tsx", "money", "ret.company_part || 0"): 1,
    ("modules/pos/components/ReturnVoucherModal.tsx", "money", "ret.debt_part || 0"): 1,
    ("modules/pos/components/ReturnVoucherModal.tsx", "money",
     "ret.refund_amount - (ret.company_part || 0) - (ret.debt_part || 0)"): 1,
    ("modules/pos/components/POSReceiptModal.tsx", "money",
     "Number(sale.total_amount) - (Number(sale.amount_paid) - Number(sale.change_amoun"): 1,
    ("modules/pos/components/POSReceiptModal.tsx", "money",
     "Number(sale.total_amount) - Number(sale.amount_paid) - Number(sale.delivery_coll"): 1,
    ("modules/pos/pages/POSPage.tsx", "formatEGP", "n.customer_share ?? 0, 'ar'"): 2,
    ("modules/pos/pages/POSPage.tsx", "formatEGP", "n.customer_share ?? 0, 'en'"): 2,
    ("modules/pos/pages/POSPage.tsx", "formatEGP", "n.old_customer_share ?? 0, 'ar'"): 1,
    ("modules/pos/pages/POSPage.tsx", "formatEGP", "n.old_customer_share ?? 0, 'en'"): 1,
    ("modules/shifts/pages/ShiftsPage.tsx", "money", "slip.returns?.cash ?? slip.cash_refunds ?? 0"): 1,
    ("modules/finance/pages/LedgerPage.tsx", "money", "p.summary.revenue ?? 0"): 1,
}


def iter_sources(root, exts=(".ts", ".tsx")):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in {"node_modules", "dist", "build", ".git"}]
        for name in filenames:
            if name.endswith(exts):
                yield os.path.join(dirpath, name)


def is_test_file(path):
    return ".test." in os.path.basename(path) or ".spec." in os.path.basename(path)


def call_arg(text, open_idx):
    """The argument text of a call whose '(' is at open_idx (balanced)."""
    depth = 0
    for i in range(open_idx, len(text)):
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[open_idx + 1:i]
    return ""


def scan(root):
    """Every money call whose argument coerces a missing value to zero, as (file, call, arg, line)."""
    found = []
    for path in iter_sources(root):
        if is_test_file(path):
            continue
        with open(path, encoding="utf-8", errors="replace") as fh:
            for lineno, line in enumerate(fh, 1):
                if MARKER in line or line.lstrip().startswith("//"):
                    continue
                for m in MONEY_CALL.finditer(line):
                    arg = call_arg(line, m.end() - 1)
                    if ZERO_COERCE.search(arg):
                        found.append((os.path.relpath(path, root), m.group(1), arg.strip()[:80], lineno))
                        break
    return found


def report(root, debt=None):
    """New coercions (failures) and debt entries that no longer exist (warnings)."""
    debt = DEBT if debt is None else debt
    found = Counter((f, c, a) for f, c, a, _ in scan(root))
    lines = {(f, c, a): ln for f, c, a, ln in scan(root)}
    new = []
    for key, count in found.items():
        allowed = debt.get(key, 0)
        if count > allowed:
            new.append({"file": key[0], "call": key[1], "arg": key[2], "line": lines.get(key),
                        "count": count, "allowed": allowed})
    stale = [key for key, allowed in debt.items() if found.get(key, 0) < allowed]
    return {"new": new, "stale": stale, "checked": sum(found.values())}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--frontend", default=os.path.join(os.path.dirname(__file__), "../../../frontend/src"),
                        help="frontend source directory to scan (default: the repository's frontend/src)")
    args = parser.parse_args(argv)
    result = report(os.path.abspath(args.frontend))
    for item in result["new"]:
        print(f'NEW {item["file"]}:{item["line"]} {item["call"]}({item["arg"]}) '
              f'- {item["count"]} line(s), {item["allowed"]} allowed: add the counted-absent marker or fix the figure')
    for key in result["stale"]:
        print(f'warning: debt entry is gone, remove it from DEBT: {key[0]} {key[1]}({key[2]})')
    print(f'{result["checked"]} coerced money call(s) checked, {len(result["new"])} new, {len(result["stale"])} stale')
    return 1 if result["new"] else 0


if __name__ == "__main__":
    sys.exit(main())

"""One table for every payment method, in both languages, for anything printed.

A payment method reached paper through a map local to each place that printed it, and each map was missing
different methods: the shift slip printed `bank_transfer` raw, the customer statement had no credit and spelled
InstaPay its own way, and an English export printed the stored key (`instapay`) because it had no English labels
at all. This module is the server side of the one table; the app's screens read the same set from
`frontend/src/shared/lib/paymentMethodLabels.ts`.

The two copies are held together by `tests/test_payment_method_labels.py`, which reads the TypeScript table and
fails when the keys or either label differ, so a method added on one side cannot ship unlabelled on the other.
"""
from typing import Dict, Tuple

# en, ar - in the wording the printed sheets and the daily-closing sheet already use.
PAYMENT_METHOD_LABELS: Dict[str, Tuple[str, str]] = {
    "cash": ("Cash", "نقدي"),
    "bank": ("Bank", "بنك"),
    "bank_transfer": ("Bank transfer", "تحويل بنكي"),
    "card": ("Card", "بطاقة"),
    "instapay": ("InstaPay", "إنستاباي"),
    "wallet": ("Wallet", "محفظة"),
    "credit": ("Credit", "آجل"),
    "insurance": ("Insurance", "تأمين"),
}

# The methods a stored payment can carry: the union of the sale, expense and customer-account domains, plus the
# insurance leg of a split claim (pos/sales_service.split_legs writes it as a leg of its own).
PAYMENT_METHODS: Tuple[str, ...] = (
    "cash", "bank", "bank_transfer", "card", "instapay", "wallet", "credit", "insurance",
)


def payment_method_label(method: str, ar: bool = False) -> str:
    """The method as a reader of the sheet expects it. A value the table does not know is printed as stored,
    which is what a method added to a database by hand or by a migration before this table knew it deserves:
    visible, not blank."""
    labels = PAYMENT_METHOD_LABELS.get(method or "")
    if not labels:
        return method
    return labels[1] if ar else labels[0]

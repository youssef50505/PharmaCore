"""The money rules the counter refuses, in one place, so a parked cart and a sale answer to the same ones.

Two of them: the discount a person is allowed to give (a cashier 10%, a pharmacist 20%, measured on the invoice
before tax and across item-level and invoice-level discounts together, above which the owner has to ring it); and a
credit sale that would take the customer's debt past their limit.

Both are promises about money, so they hold wherever a document is committed - on the sale, and on a held invoice,
because the slip parked at the counter is the price the customer was given. A cart the person parking it could
never ring must not become a slip in a customer's hand. Stock is deliberately not here: a pharmacy parks a cart for
something arriving on the next delivery, so a short cart is a real order and the sale is where it is refused."""
from decimal import Decimal

from app.core.errors import ApiError
from app.core.permissions import effective_roles, has_role
from app.shared.services import D, money_float

# One loyalty point is worth half a pound on the bill - the rate the sale applies. Named here, next to the rules that
# use it, because a hold and a sale both price a redemption and the two must never drift apart.
LOYALTY_POINT_VALUE = Decimal("0.5")


def _pct_text(value: Decimal) -> str:
    """A percentage the way the counter says it: 15, 12.5 - never 15.0 and never a rounded 20.4 as 20."""
    text = f"{Decimal(value):.1f}"
    return text[:-2] if text.endswith(".0") else text


def enforce_discount_caps(user, gross_subtotal, manual_discount, loyalty_discount=Decimal("0")) -> None:
    """Raise the same refusals the sale raises. manual_discount is item-level plus invoice-level, already summed."""
    gross = Decimal(gross_subtotal or 0)
    manual = Decimal(manual_discount or 0)

    # Cashier 10% cap across BOTH item-level AND invoice-level discounts combined.
    if "cashier" in effective_roles(user) and gross > Decimal("0"):
        if (manual / gross) > Decimal("0.10"):
            raise ApiError(
                403,
                "discount_cap_cashier",
                f"الخصم على الفاتورة دي {_pct_text(manual / gross * 100)}%، والكاشير يقدر لحد 10% بس "
                f"(خصومات الأصناف والفاتورة مع بعض). خلّي الخصم 10% أو أقل، أو نادي صيدلي أو صاحب الصيدلية يعمل "
                f"الفاتورة. (Cashiers cannot apply combined discounts above 10%: a pharmacist or the owner has to "
                f"ring this sale.)",
            )

    # Pharmacists are capped at 20%; only admins may go higher. Nobody can discount more than the invoice is worth.
    # Every name the pharmacist role answers to, including the retired ones the startup merge may have left.
    if has_role(user, "pharmacist", "shift_manager", "inventory_manager") and gross > Decimal("0"):
        if (manual / gross) > Decimal("0.20"):
            raise ApiError(
                403,
                "discount_needs_admin",
                f"الخصم على الفاتورة دي {_pct_text(manual / gross * 100)}%، والحد للصيدلي 20%. خلّي الخصم 20% أو "
                f"أقل، أو نادي المالك (الأدمن) يعمل الفاتورة. (Discounts above 20% need an admin: an admin has to "
                f"ring this sale.)",
            )
    if manual + Decimal(loyalty_discount or 0) > gross:
        raise ApiError(
            400,
            "discount_exceeds_total",
            f"الخصم الكلي {money_float(manual + Decimal(loyalty_discount or 0)):.2f} جنيه أكتر من قيمة الفاتورة قبل "
            f"الضريبة ({money_float(gross):.2f} جنيه). خلّي الخصم {money_float(gross):.2f} جنيه أو أقل. "
            f"(Total discount cannot exceed the invoice value.)",
        )


def refuse_over_credit_limit(customer, unpaid) -> None:
    """A credit bill whose unpaid part would take the customer's debt past their limit (NULL limit = unlimited)."""
    if customer is None or customer.credit_limit is None:
        return
    unpaid = max(Decimal("0"), Decimal(unpaid or 0))
    if D(customer.debt_balance) + unpaid > D(customer.credit_limit):
        raise ApiError(
            400,
            "credit_limit_exceeded",
            f"البيع الآجل ده هيعدّي حد الائتمان بتاع العميل (الحد {money_float(D(customer.credit_limit)):.2f} جنيه؛ الدين الحالي {money_float(D(customer.debt_balance)):.2f} جنيه). "
            f"(This credit sale exceeds the customer's credit limit ({money_float(D(customer.credit_limit)):.2f} EGP; current debt {money_float(D(customer.debt_balance)):.2f} EGP).)",
        )

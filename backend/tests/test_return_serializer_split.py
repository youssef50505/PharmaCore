"""The return voucher shows the customer what THEY receive, so the API must expose the split."""
from types import SimpleNamespace as NS

from app.modules.pos.returns_service import _serialize_return


def _ret(**over):
    r = NS(
        id=7, sale_id=3, sale=NS(invoice_number="INV-2026-0003"), branch_id=1,
        user_id=5, user=NS(full_name_en="Omar", full_name_ar="عمر"),
        refund_method="cash", refund_amount=100.0, debt_part=None, company_part=None,
        reason="", created_at=NS(isoformat=lambda: "2026-12-02T10:00:00"),
        items=[NS(sale_item_id=1, medicine_id=9, medicine=NS(name_en="Panadol", name_ar="بانادول"),
                  unit="box", unit_price=50.0, quantity=2, amount=100.0, condition="sellable")],
    )
    for k, v in over.items():
        setattr(r, k, v)
    return r


def test_serializer_exposes_the_insurer_share():
    out = _serialize_return(_ret(company_part=30.0, debt_part=10.0))
    assert out["company_part"] == 30.0
    assert out["debt_part"] == 10.0
    assert out["refund_amount"] == 100.0  # the gross refund; the customer's cash is gross - company - debt


def test_no_insurance_serializes_zero():
    assert _serialize_return(_ret())["company_part"] == 0


def test_a_line_written_before_the_condition_column_reads_as_sellable():
    """Rows written before #2014 have no condition, and every one of them was restocked."""
    r = _ret()
    r.items[0].condition = None
    assert _serialize_return(r)["items"][0]["condition"] == "sellable"

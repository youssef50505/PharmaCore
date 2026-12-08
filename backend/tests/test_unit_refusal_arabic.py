"""The sentence a cashier reads when a medicine is not sold in the unit asked for (#2368).

`_UNIT_AR` already carries the definite article ("العلبة", "القرص", "الشريط"), so a "بال" prefix doubles it and
the POS screen reads "بالالقرص" - the product surface here is the sentence, so this test reads the sentence,
not the code that builds it.
"""
from types import SimpleNamespace

import pytest

from app.core.errors import ApiError
from app.modules.pos.returns_service import require_unit_size


def _sold_by_the_box_only():
    return SimpleNamespace(name_en="R2", name_ar="آر ٢", strips_per_box=1, tablets_per_strip=1,
                           tablets_per_box=1, pack_size=1)


def _refusal(med, unit):
    with pytest.raises(ApiError) as caught:
        require_unit_size(med, unit)
    return caught.value


def test_the_refusal_does_not_double_the_arabic_article():
    med = _sold_by_the_box_only()
    detail = _refusal(med, "strip").detail
    assert "بالال" not in detail, detail
    assert detail.startswith(med.name_en), detail
    assert detail.endswith("."), detail


def test_the_refusal_names_the_units_it_is_sold_in():
    med = _sold_by_the_box_only()
    detail = _refusal(med, "strip").detail
    assert "العلبة" in detail, detail

"""A dose typed into the active-ingredient field must not turn a medicine into a different generic.

The clinical engine keys every rule on normalized active-ingredient names: duplicate ingredient, drug-drug
interactions, allergy classes, chronic conditions and look-alike pairs. A catalogue row whose ingredient reads
"Paracetamol 500 mg" (what a CSV import copies verbatim, and what a person types) used to normalize to
"paracetamol 500 mg", so none of those rules ever matched it, silently.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.models import Customer, Medicine  # noqa: E402
from app.modules.catalog.clinical import check_cart_safety, normalize_ingredient, split_ingredients  # noqa: E402


def _med(mid: int, name: str, ingredient: str, rx: bool = False) -> Medicine:
    m = Medicine()
    m.id = mid
    m.name_en = name
    m.name_ar = name
    m.brand_name = ""
    m.active_ingredient = ingredient
    m.requires_prescription = rx
    return m


class DoseInIngredientTests(unittest.TestCase):
    def test_a_dose_written_after_the_name_is_not_part_of_the_ingredient(self):
        self.assertEqual(["paracetamol"], split_ingredients("Paracetamol 500 mg"))
        self.assertEqual(["paracetamol"], split_ingredients("Paracetamol 500mg"))
        self.assertEqual(["paracetamol", "caffeine"], split_ingredients("Paracetamol 500 mg + Caffeine 65 mg"))
        self.assertEqual(["amlodipine", "valsartan"], split_ingredients("Amlodipine 5 mg / Valsartan 160 mg"))
        self.assertEqual(["warfarin"], split_ingredients("Warfarin 5mg"))
        self.assertEqual(["insulin"], split_ingredients("Insulin 100 IU/mL"))
        self.assertEqual("paracetamol", normalize_ingredient("Paracetamol 500 mg"))

    def test_a_letter_bearing_name_keeps_its_number(self):
        # vitamin b12 and omega 3 are names, not doses
        self.assertEqual(["vitamin b12"], split_ingredients("Vitamin B12"))
        self.assertEqual(["omega 3"], split_ingredients("Omega 3"))

    def test_two_products_of_the_same_drug_alert_even_when_one_names_its_dose(self):
        plain = _med(1, "Panadol", "Paracetamol")
        dosed = _med(2, "Panadol Extra 500 mg", "Paracetamol 500 mg")
        alerts = check_cart_safety([plain, dosed])
        self.assertIn("duplicate_ingredient", [a["code"] for a in alerts])

    def test_a_drug_interaction_alerts_when_the_dose_is_in_the_ingredient(self):
        warfarin = _med(3, "Coumadin 5 mg", "Warfarin 5 mg")
        ibuprofen = _med(4, "Brufen 400 mg", "Ibuprofen 400mg")
        alerts = check_cart_safety([warfarin, ibuprofen])
        self.assertIn("drug_interaction", [a["code"] for a in alerts])

    def test_an_allergy_class_alert_fires_when_the_ingredient_names_its_dose(self):
        amox = _med(5, "Amoxil 500 mg", "Amoxicillin 500 mg", rx=True)
        customer = Customer()
        customer.allergies = "penicillin"
        customer.chronic_conditions = ""
        alerts = check_cart_safety([amox], customer)
        codes = [a["code"] for a in alerts]
        self.assertIn("allergy_conflict", codes)


if __name__ == "__main__":
    unittest.main()

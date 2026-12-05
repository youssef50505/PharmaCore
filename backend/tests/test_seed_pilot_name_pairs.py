"""The pilot seed's two drug lists are paired by index, so the pair has to be one medicine.

#1184 gave scripts/seed_pilot.py an English drug list so a demo row reads like a medicine in both languages. The
lists are read at the same index (`DRUGS[j]` / `DRUGS_EN[j]`), so a list that is edited on one side only pairs an
Arabic name with a different drug's English name, and a demo row shows two medicines at once. This pins every pair
to a real medicine and keeps the two lists the same length.
"""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = ROOT / "scripts" / "seed_pilot.py"

# the medicine each Arabic name and English name must both mean; a pair outside this map is two drugs on one row
PAIRS = {
    ("بنادول", "Panadol"), ("أوجمنتين", "Augmentin"), ("كونكور", "Concor"), ("لوسك", "Losec"),
    ("فولتارين", "Voltaren"), ("أموكسيل", "Amoxil"), ("زنتاك", "Zantac"), ("كلاريتين", "Claritine"),
    ("فنتولين", "Ventolin"), ("أسبوسيد", "Aspocid"), ("كتافلام", "Cataflam"), ("موتيليوم", "Motilium"),
    ("زاناكس", "Xanax"), ("سيريتايد", "Seretide"), ("لانتوس", "Lantus"), ("نوفاسك", "Novasc"),
    ("كابرتون", "Capoten"), ("ألبيزين", "Albizin"),
}


def _seed_module():
    spec = importlib.util.spec_from_file_location("seed_pilot", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class SeedPilotNamePairTests(unittest.TestCase):
    def test_every_arabic_drug_is_paired_with_the_same_drug_in_english(self):
        mod = _seed_module()
        pairs = list(zip(mod.DRUGS, mod.DRUGS_EN))
        self.assertEqual(len(mod.DRUGS), len(mod.DRUGS_EN),
                         "the two drug lists must stay the same length: they are read by index")
        wrong = [p for p in pairs if p not in PAIRS]
        self.assertEqual(wrong, [], f"these pairs are two different drugs on one row: {wrong}")

    def test_the_lists_carry_each_medicine_once(self):
        mod = _seed_module()
        self.assertEqual(len(set(mod.DRUGS)), len(mod.DRUGS), f"duplicate Arabic drug: {mod.DRUGS}")
        self.assertEqual(len(set(mod.DRUGS_EN)), len(mod.DRUGS_EN), f"duplicate English drug: {mod.DRUGS_EN}")
        self.assertEqual(len(mod.STRENGTHS), len(mod.STRENGTHS_EN),
                         "the strength lists are read by index too")
        self.assertEqual(len(mod.FORMS), len(mod.FORMS_EN), "the form lists are read by index too")


if __name__ == "__main__":
    unittest.main()

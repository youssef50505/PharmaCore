"""Demo data has to read like a pharmacy, not like a placeholder.

The pilot seed named every medicine "Medicine 1", "Medicine 2" with an empty Arabic name, and every sale line
carried the literal string "Medicine". A screenshot from that data is nine rows of the same word, which is what a
person forwards to their team. This runs the script the way a person would and checks the names it writes.
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import sqlalchemy as sa

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = ROOT / "scripts" / "seed_pilot.py"


class SeedPilotMedicineNameTests(unittest.TestCase):
    def test_every_seeded_medicine_has_a_real_distinct_name_in_both_languages(self):
        with tempfile.TemporaryDirectory(prefix="pilot_names_") as tmp:
            url = f"sqlite:///{Path(tmp, 'pilot.db').as_posix()}"
            r = subprocess.run(
                [sys.executable, str(SCRIPT), "--database", url, "--customers", "6", "--medicines", "24",
                 "--sales", "40", "--suppliers", "3", "--purchase-orders", "4", "--months", "2"],
                cwd=str(ROOT), capture_output=True, text=True, timeout=300)
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])

            engine = sa.create_engine(url)
            try:
                with engine.connect() as c:
                    rows = c.execute(sa.text("SELECT name_en, name_ar FROM medicines")).fetchall()
                    self.assertGreaterEqual(len(rows), 24)
                    en = [r[0] for r in rows]
                    ar = [r[1] for r in rows]
                    for name_en, name_ar in rows:
                        self.assertTrue((name_en or "").strip(), f"a medicine has no English name: {rows}")
                        self.assertTrue((name_ar or "").strip(), f"{name_en} has no Arabic name")
                        self.assertNotEqual((name_en or "").strip(), "Medicine")
                    # distinct names: a table of 24 rows of the same word is the defect this pins
                    self.assertEqual(len(set(en)), len(en), f"duplicate English names: {sorted(en)}")
                    self.assertEqual(len(set(ar)), len(ar), f"duplicate Arabic names: {sorted(ar)}")

                    # a sale line names the medicine it sold, it does not store a placeholder
                    items = c.execute(sa.text(
                        "SELECT medicine_name_en, medicine_name_ar, medicine_id FROM sale_items LIMIT 40")).fetchall()
                    self.assertGreater(len(items), 0, "the seed wrote no sale items: the check would be empty")
                    by_id = {r[0]: r[1] for r in c.execute(sa.text("SELECT id, name_en FROM medicines")).fetchall()}
                    for item_en, item_ar, mid in items:
                        self.assertEqual(item_en, by_id.get(mid), f"sale item names {item_en!r}, medicine is {by_id.get(mid)!r}")
                        self.assertTrue((item_ar or "").strip(), "sale item has no Arabic medicine name")
            finally:
                engine.dispose()


if __name__ == "__main__":
    unittest.main()

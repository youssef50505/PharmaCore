"""The discount caps are enforced by the server, not only by the till screen.

A cashier is capped at 10% and a pharmacist at 20%, measured on the invoice before tax and across item-level and
invoice-level discounts together; anything higher needs an admin. The cap is a money control, so it has to hold
for a request that never went through the screen: this walks the caps through the API for each role, including the
split across several lines that would slip past a per-line check. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_discountcap_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'discountcap.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class DiscountCapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            med.strips_per_box, med.tablets_per_strip = 2, 5
            db.commit()
            self.med_id = med.id
        finally:
            db.close()
        self.h = login_headers(self.c, {
            "admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"),
            "cashier": ("cashier", "cash123"),
        })
        opened = self.c.post("/api/shifts/open", headers=self.h["admin"], json={"branch_id": 1, "opening_cash": 0})
        self.assertEqual(200, opened.status_code, opened.text)

    def _sale(self, role: str, invoice_discount: float, line_discounts: tuple = (0.0,)):
        items = [{"medicine_id": self.med_id, "quantity": 2, "unit": "tablet", "discount_amount": d}
                 for d in line_discounts]
        gross = 13.60 * len(items)  # two tablets at 6.80 a line
        return self.c.post("/api/sales", headers=self.h[role], json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": gross,
            "discount_amount": invoice_discount, "items": items,
        })

    def test_a_discount_above_the_invoice_value_is_refused_even_for_the_owner(self):
        """Nobody gives back more than the bill is worth: 20.40 off a 13.60 bill is not a bigger discount, it is change.

        The cap is on the invoice before tax, so a discount equal to the bill (a giveaway) is still a sale at zero and
        anything past it is refused - the till would otherwise hand out cash as a "discount"."""
        refused = self._sale("admin", 20.40)
        self.assertEqual(400, refused.status_code, refused.text)
        self.assertEqual("discount_exceeds_total", refused.json().get("code"))

        giveaway = self._sale("admin", 13.60)
        self.assertEqual(200, giveaway.status_code, giveaway.text)
        self.assertAlmostEqual(giveaway.json()["total_amount"], 0.0, places=2)

    def test_a_cashier_cannot_take_more_than_ten_per_cent_through_the_api(self):
        refused = self._sale("cashier", 1.37)  # 10.07% of 13.60
        self.assertEqual(403, refused.status_code, refused.text)
        self.assertEqual("discount_cap_cashier", refused.json().get("code"))

        allowed = self._sale("cashier", 1.36)  # exactly 10%
        self.assertEqual(200, allowed.status_code, allowed.text)
        self.assertAlmostEqual(allowed.json()["total_amount"], 12.24, places=2)

    def test_a_cashier_cannot_add_a_line_discount_to_an_invoice_discount_past_the_cap(self):
        # 9% on the line and 9% on the invoice is 18% off the same 13.60, and the cap is on the two together
        refused = self._sale("cashier", 1.22, line_discounts=(1.22,))
        self.assertEqual(403, refused.status_code, refused.text)
        self.assertEqual("discount_cap_cashier", refused.json().get("code"))

        allowed = self._sale("cashier", 0.68, line_discounts=(0.68,))  # 5% + 5% = exactly 10%
        self.assertEqual(200, allowed.status_code, allowed.text)
        self.assertAlmostEqual(allowed.json()["total_amount"], 12.24, places=2)

    def test_a_pharmacist_is_capped_at_twenty_and_the_owner_is_not(self):
        refused = self._sale("pharmacist", 2.73)  # 20.07% of 13.60
        self.assertEqual(403, refused.status_code, refused.text)
        self.assertEqual("discount_needs_admin", refused.json().get("code"))

        allowed = self._sale("pharmacist", 2.72)  # exactly 20%
        self.assertEqual(200, allowed.status_code, allowed.text)

        owner = self._sale("admin", 6.80)  # half the invoice
        self.assertEqual(200, owner.status_code, owner.text)
        self.assertAlmostEqual(owner.json()["total_amount"], 6.80, places=2)


if __name__ == "__main__":
    unittest.main()

"""A sale records whether its paper was printed (#2193).

Nothing wrote down that a sale left the till on paper: the dialog closed and the row stayed `completed`, so a
«فواتير من غير ورق» list had no column to read. Each attempt now marks the sale - a count, the outcome, and the
time the printer confirmed - and a failed attempt is recorded exactly like a successful one.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_print_record_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'print.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SalePrintRecord(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            med = Medicine(name_en="Panadol", name_ar="بنادول", barcode="PRINT-1",
                           purchase_price=25, selling_price=36.50)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="PR-1", quantity=50, loose_units=0,
                                 purchase_price=25, selling_price=36.50,
                                 expiry_date=clock.today() + timedelta(days=365)))
            db.commit()
            cls.med_id = med.id
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 200}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sell(self):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100,
            "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "box"}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def attempt(self, sale_id, outcome):
        return self.c.post(f"/api/sales/{sale_id}/print-attempt", headers=self.h, json={"outcome": outcome})

    def row(self, sale_id):
        with SessionLocal() as db:
            sale = db.query(Sale).filter(Sale.id == sale_id).one()
            return sale.print_attempts, sale.printed_at, sale.print_outcome

    def test_a_new_sale_starts_at_zero_attempts_and_no_paper(self):
        sale_id = self.sell()
        self.assertEqual(self.row(sale_id), (0, None, ""))

    def test_a_confirmed_silent_print_marks_the_paper(self):
        sale_id = self.sell()
        r = self.attempt(sale_id, "silent_ok")
        self.assertEqual(r.status_code, 200, r.text)
        attempts, printed_at, outcome = self.row(sale_id)
        self.assertEqual(attempts, 1)
        self.assertIsNotNone(printed_at)
        self.assertEqual(outcome, "silent_ok")
        self.assertEqual(r.json()["printed_at"], printed_at.isoformat())

    def test_a_failed_attempt_is_recorded_like_a_successful_one(self):
        sale_id = self.sell()
        self.assertEqual(self.attempt(sale_id, "failed").status_code, 200)
        attempts, printed_at, outcome = self.row(sale_id)
        self.assertEqual((attempts, printed_at, outcome), (1, None, "failed"))
        # and a retry that worked leaves both facts behind: two attempts, paper confirmed on the second
        self.assertEqual(self.attempt(sale_id, "silent_ok").status_code, 200)
        attempts, printed_at, outcome = self.row(sale_id)
        self.assertEqual(attempts, 2)
        self.assertIsNotNone(printed_at)
        self.assertEqual(outcome, "silent_ok")

    def test_the_fallback_dialog_counts_but_never_claims_paper(self):
        sale_id = self.sell()
        self.assertEqual(self.attempt(sale_id, "dialog").status_code, 200)
        attempts, printed_at, outcome = self.row(sale_id)
        self.assertEqual((attempts, printed_at, outcome), (1, None, "dialog"))

    def test_a_sale_issued_before_the_record_is_unknown_until_the_first_attempt(self):
        sale_id = self.sell()
        with SessionLocal() as db:  # a pre-migration row: nobody was recording
            db.query(Sale).filter(Sale.id == sale_id).update({Sale.print_attempts: None})
            db.commit()
        self.assertEqual(self.row(sale_id), (None, None, ""))
        self.assertEqual(self.attempt(sale_id, "failed").status_code, 200)
        self.assertEqual(self.row(sale_id)[0], 1)

    def test_an_unknown_outcome_is_refused_by_name(self):
        sale_id = self.sell()
        r = self.attempt(sale_id, "printed-maybe")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("print_outcome_invalid", r.text)
        self.assertEqual(self.row(sale_id), (0, None, ""))

    def test_an_undeclared_field_in_the_body_is_refused(self):
        sale_id = self.sell()
        r = self.c.post(f"/api/sales/{sale_id}/print-attempt", headers=self.h,
                        json={"outcome": "failed", "printer": "XP-80C"})
        self.assertEqual(r.status_code, 422, r.text)

    def test_a_sale_that_does_not_exist_is_a_404(self):
        self.assertEqual(self.attempt(999999, "failed").status_code, 404)


if __name__ == "__main__":
    unittest.main()

"""POS API contract: error envelope, status codes and idempotency of the sale, refund, receipt and return endpoints.

TC-POS-API-01..12. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_pos_contract_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'contract.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class PosApiContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
            cls.med_id = db.query(Medicine).filter(Medicine.selling_price > 0, Medicine.controlled_class == "").order_by(Medicine.id).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})
        opened = cls.c.post("/api/shifts/open", headers=cls.h["admin"], json={"branch_id": 1, "opening_cash": 500})
        assert opened.status_code == 200, opened.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def body(self, **over):
        b = {"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
             "items": [{"medicine_id": self.med_id, "quantity": 1}]}
        b.update(over)
        return b

    def post(self, body, **headers):
        return self.c.post("/api/sales", headers={**self.h["admin"], **headers}, json=body)

    def assertEnvelope(self, r, status, code):
        self.assertEqual(status, r.status_code, r.text)
        j = r.json()
        self.assertEqual(code, j.get("code"), r.text)
        self.assertIn("detail", j)
        self.assertIn("request_id", j)

    def test_01_unauthenticated_sale_is_401_with_envelope(self):
        r = self.c.post("/api/sales", json=self.body())
        self.assertEqual(401, r.status_code, r.text)
        self.assertIn("code", r.json())

    def test_02_empty_cart_is_400_sale_cart_empty(self):
        self.assertEnvelope(self.post(self.body(items=[])), 400, "sale_cart_empty")

    def test_03_bad_payment_method_is_400(self):
        self.assertEnvelope(self.post(self.body(payment_method="bitcoin")), 400, "payment_method_invalid")

    def test_04_validation_failure_is_422_with_field_errors(self):
        r = self.post(self.body(items=[{"medicine_id": self.med_id, "quantity": 0}]))
        self.assertEqual(422, r.status_code, r.text)
        self.assertTrue(r.json().get("errors"))

    def test_05_unknown_medicine_is_404(self):
        self.assertEnvelope(self.post(self.body(items=[{"medicine_id": 99999999, "quantity": 1}])), 404, "medicine_not_found")

    def test_06_underpayment_is_400_and_creates_no_sale(self):
        before = self.sale_count()
        self.assertEnvelope(self.post(self.body(amount_paid=0)), 400, "payment_insufficient")
        self.assertEqual(before, self.sale_count())

    def sale_count(self):
        db = SessionLocal()
        try:
            return db.query(Sale).count()
        finally:
            db.close()

    def test_07_retry_with_same_key_replays_one_sale(self):
        h = {"Idempotency-Key": "pos-contract-07"}
        a = self.post(self.body(), **h)
        b = self.post(self.body(), **h)
        self.assertEqual(200, a.status_code, a.text)
        self.assertEqual(a.json()["id"], b.json()["id"])

    def test_08_key_reused_for_other_cart_is_422(self):
        h = {"Idempotency-Key": "pos-contract-08"}
        self.assertEqual(200, self.post(self.body(), **h).status_code)
        r = self.post(self.body(items=[{"medicine_id": self.med_id, "quantity": 2}]), **h)
        self.assertEnvelope(r, 422, "idempotency_key_reused")

    def test_09_oversized_key_is_422_not_a_database_error(self):
        too_long = "k" * 121
        before = self.sale_count()
        self.assertEnvelope(self.post(self.body(), **{"Idempotency-Key": too_long}), 422, "idempotency_key_invalid")
        self.assertEnvelope(self.post(self.body(idempotency_key=too_long)), 422, "idempotency_key_invalid")
        self.assertEqual(before, self.sale_count())
        ok = self.post(self.body(), **{"Idempotency-Key": "k" * 120})
        self.assertEqual(200, ok.status_code, ok.text)

    def test_10_oversized_key_on_returns_is_422(self):
        sale = self.post(self.body(items=[{"medicine_id": self.med_id, "quantity": 2}])).json()
        item = sale["items"][0]["id"]
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers={**self.h["admin"], "Idempotency-Key": "r" * 121},
                        json={"items": [{"sale_item_id": item, "quantity": 1}]})
        self.assertEnvelope(r, 422, "idempotency_key_invalid")
        r = self.c.post("/api/returns", headers={**self.h["admin"], "Idempotency-Key": "r" * 121},
                        json={"items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEnvelope(r, 422, "idempotency_key_invalid")

    def test_11_refund_contract(self):
        sale = self.post(self.body()).json()
        ok = self.c.post(f"/api/sales/{sale['id']}/refund", headers=self.h["admin"])
        self.assertEqual(200, ok.status_code, ok.text)
        self.assertEqual("refunded", ok.json()["status"])
        again = self.c.post(f"/api/sales/{sale['id']}/refund", headers=self.h["admin"])
        self.assertEnvelope(again, 400, "sale_not_completed")
        missing = self.c.post("/api/sales/99999999/refund", headers=self.h["admin"])
        self.assertEnvelope(missing, 404, "sale_not_found")

    def test_12_receipt_pdf_and_list_contract(self):
        sale = self.post(self.body()).json()
        pdf = self.c.get(f"/api/sales/{sale['id']}/receipt/pdf", headers=self.h["admin"])
        self.assertEqual(200, pdf.status_code)
        self.assertEqual("application/pdf", pdf.headers["content-type"])
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        self.assertEnvelope(self.c.get("/api/sales/99999999/receipt/pdf", headers=self.h["admin"]), 404, "sale_not_found")
        lst = self.c.get("/api/sales?limit=2&offset=0", headers=self.h["admin"])
        self.assertEqual(200, lst.status_code)
        self.assertLessEqual(len(lst.json()), 2)
        self.assertGreaterEqual(int(lst.headers["X-Total-Count"]), 1)
        self.assertEqual(422, self.c.get("/api/sales?limit=201", headers=self.h["admin"]).status_code)


if __name__ == "__main__":
    unittest.main()

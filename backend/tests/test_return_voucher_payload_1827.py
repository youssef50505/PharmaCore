"""The return voucher's e-receipt block comes from the server (#1827).

The printed voucher carried no seller identity, no UUID, no QR and no notice, while the A4 PDF of the same return
carried all four: the fix for the return's own UUID landed on the document nobody prints. The payload below is the
voucher's half of one model - the same UUID, the same QR and the same caption the PDF is built from.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_return_payload_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'voucher.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.pdf import RECEIPT_QR_CAPTION  # noqa: E402
import support  # noqa: E402


class ReturnVoucherPayloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
            cls.med_id = (db.query(Medicine).filter(Medicine.selling_price > 0, Medicine.controlled_class == "")
                          .order_by(Medicine.id).first().id)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = support.login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500}).status_code == 200
        sale = cls.c.post("/api/sales", headers=cls.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": cls.med_id, "quantity": 2}]})
        assert sale.status_code == 200, sale.text
        cls.sale = sale.json()
        item = cls.sale["items"][0]
        ret = cls.c.post(f"/api/sales/{cls.sale['id']}/returns", headers=cls.h,
                         json={"items": [{"sale_item_id": item["id"], "quantity": 1}]})
        assert ret.status_code == 200, ret.text
        cls.ret = ret.json()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def payload(self, return_id=None):
        return self.c.get(f"/api/einvoice/returns/{return_id or self.ret['id']}/payload", headers=self.h)

    def test_the_voucher_gets_its_own_uuid_qr_identity_and_caption(self):
        r = self.payload()
        self.assertEqual(200, r.status_code, r.text)
        body = r.json()
        for key in ("return_id", "return_number", "state", "eta_uuid", "qr_tlv", "identity", "caption_ar", "caption_en"):
            self.assertIn(key, body, r.text)
        self.assertEqual(self.ret["id"], body["return_id"])
        # the caption is the one the PDF prints under the same code: one source, two papers
        self.assertEqual(RECEIPT_QR_CAPTION["ar"], body["caption_ar"])
        self.assertEqual(RECEIPT_QR_CAPTION["en"], body["caption_en"])
        # a voucher that has a QR always has the UUID that QR was built from
        if body["qr_tlv"]:
            self.assertTrue(body["eta_uuid"], "a QR with no UUID cannot be looked up")

    def test_a_return_that_does_not_exist_is_404(self):
        r = self.payload(99999999)
        self.assertEqual(404, r.status_code, r.text)
        self.assertEqual("return_not_found", r.json().get("code"), r.text)

    def test_the_cashier_who_hands_over_the_voucher_can_ask_for_its_block(self):
        # the till's own roles print the voucher, so they may read the block the voucher prints
        roles = __import__("app.modules.finance.api.einvoice_api", fromlist=["SLIP_ROLES"]).SLIP_ROLES
        self.assertIn("cashier", roles)
        self.assertIn("assistant", roles)   # what the seed stores for the till user
        self.assertNotIn("delivery", roles)  # the courier never reads a buyer's paper
        self.assertNotIn("viewer", roles)    # and neither does any read-only role the app may grow


if __name__ == "__main__":
    unittest.main()

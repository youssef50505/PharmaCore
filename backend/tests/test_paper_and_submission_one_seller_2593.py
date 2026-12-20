"""A sale rung before the shop had any identity: the paper and the submission must name one seller (#2593).

Measured on 7bdf531d before this change: the sale freezes a row of empty fields, because nothing was configured when
it was rung. The submission reads a row it cannot build and falls back to today's settings, saying so; the paper
honoured that empty row, so the customer's slip carried no seller while ETA received a full one. One sale, two
sellers - the defect the frozen row exists to remove, on the one path where the row holds nothing.

These walk both readers on the same sale: `paper_identity` (what the receipt printer is handed) and `issued_identity`
(what the ETA submission is built from), plus the block the history screen reprints from. Isolated temporary SQLite
database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_oneseller_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'oneseller.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, SystemSetting  # noqa: E402
from app.modules.finance.einvoice_config import load_config  # noqa: E402
from app.modules.finance.einvoice_queue import issued_identity  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.document_identity import (  # noqa: E402
    IDENTITY_NOT_FROZEN_NOTE, SALE_RECEIPT, paper_identity,
)
from app.shared.services import get_settings_dict  # noqa: E402
from support import login_headers  # noqa: E402

SELLER_KEYS = (
    "tax_number", "pharmacy_name_ar", "pharmacy_name_en", "phone", "eta_rin", "eta_activity_code",
    "eta_pos_serial", "eta_branch_code", "eta_branch_governorate", "eta_branch_region_city",
    "eta_branch_street", "eta_branch_building", "eta_branch_postal_code",
)


class PaperAndSubmissionNameOneSeller(unittest.TestCase):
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
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            self.med_id = med.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123")})
        opened = self.c.post("/api/shifts/open", headers=self.h["admin"], json={"branch_id": 1, "opening_cash": 1000})
        self.assertEqual(200, opened.status_code, opened.text)

    # --- the shop's state ---------------------------------------------------
    def _blank_seller(self):
        """The shop as it was before anyone configured it: no name, no number, no address."""
        db = SessionLocal()
        try:
            for key in SELLER_KEYS:
                row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
                if row is not None:
                    row.value = ""
            db.commit()
        finally:
            db.close()

    def _configure(self, tax, pos):
        current = dict(self._settings())
        current.update({
            "tax_number": tax, "eta_pos_serial": pos, "eta_branch_code": "0",
            "eta_branch_governorate": "Ismailia", "eta_branch_region_city": "Ismailia",
            "eta_branch_street": "Main street", "eta_branch_building": "12",
            "pharmacy_name_en": "PharmaCore Care Pharmacy", "pharmacy_name_ar": "صيدلية الاختبار",
            "phone": "01000000000",
        })
        r = self.c.put("/api/settings", headers=self.h["admin"], json={"settings": current})
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual(tax, self._settings().get("tax_number"))

    def _settings(self):
        r = self.c.get("/api/settings", headers=self.h["admin"])
        self.assertEqual(200, r.status_code, r.text)
        body = r.json()
        return body.get("settings", body)

    def _sell(self):
        r = self.c.post("/api/sales", headers=self.h["admin"], json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "tablet"}]})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    # --- the two readers, on the same sale ----------------------------------
    def _readers(self, sale_id):
        db = SessionLocal()
        try:
            settings = get_settings_dict(db)
            sale = db.get(Sale, sale_id)
            paper_settings, note = paper_identity(db, SALE_RECEIPT, sale_id, settings, sale.branch)
            issued, frozen = issued_identity(db, kind="sale", sale_id=sale_id, return_id=None,
                                             settings=settings, branch=sale.branch)
            return paper_settings, note, issued, frozen
        finally:
            db.close()

    def _reprint_block(self, sale_id):
        r = self.c.get("/api/sales", headers=self.h["admin"], params={"branch_id": 1, "limit": 200})
        self.assertEqual(200, r.status_code, r.text)
        body = r.json()
        rows = body.get("sales", body) if isinstance(body, dict) else body
        for row in rows:
            if row.get("id") == sale_id:
                self.assertIn("shop", row, "the reprint has nothing to print the seller from")
                return row["shop"]
        self.fail(f"sale {sale_id} is not in the history page the reprint reads")

    # --- the tests ----------------------------------------------------------
    def test_a_sale_rung_before_the_shop_had_an_identity_prints_and_submits_one_seller(self):
        self._blank_seller()
        sale = self._sell()
        self._configure("EG-111-222-333", "POS-9")

        paper, note, issued, frozen = self._readers(sale["id"])
        self.assertEqual(IDENTITY_NOT_FROZEN_NOTE, note,
                         "a slip printing today's identity has to say it is not the identity of issue")
        self.assertIs(False, frozen, "nothing was recorded, so the submission cannot claim a frozen identity")

        paper_cfg, issued_cfg = load_config(paper, None), load_config(issued, None)
        for field in ("rin", "pos_serial", "branch_code", "governorate", "region_city", "street", "building_number"):
            self.assertEqual(getattr(issued_cfg, field), getattr(paper_cfg, field),
                             f"the paper and the submission disagree on {field}")
        self.assertEqual("111222333", issued_cfg.rin, "the submission names the seller configured now")
        self.assertEqual("EG-111-222-333", paper["tax_number"])
        self.assertEqual("PharmaCore Care Pharmacy", paper["pharmacy_name_en"],
                         "the paper prints a seller, not the empty row")

        block = self._reprint_block(sale["id"])
        self.assertEqual("EG-111-222-333", block["tax_number"])
        self.assertIs(False, block["frozen"])

    def test_a_complete_frozen_row_still_wins_on_both_sides(self):
        self._configure("EG-111-222-333", "POS-1")
        sale = self._sell()
        self._configure("EG-999-888-777", "POS-2")

        paper, note, issued, frozen = self._readers(sale["id"])
        self.assertEqual("", note, "a complete identity was frozen at issue, so there is nothing to disclaim")
        self.assertIs(True, frozen)
        paper_cfg, issued_cfg = load_config(paper, None), load_config(issued, None)
        self.assertEqual("111222333", paper_cfg.rin)
        self.assertEqual("111222333", issued_cfg.rin,
                         "the sale was issued under the March number and must be sent under it")
        self.assertEqual("POS-1", issued_cfg.pos_serial)


if __name__ == "__main__":
    unittest.main()

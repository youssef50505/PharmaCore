"""The demo shop's own sales carry the identity they were rung under (#2630).

The seeder writes its 60 historical sales straight onto the table. Without an identity row each of those receipts
prints today's settings and the sentence that says so, so a fresh install never shows the one thing the frozen row
exists for (#2245, #2429, #2593): a document that keeps the seller it was issued under.

The counts here are the seeder's own plan (60 sales). A change to that number is a change to the demo, and the
assertion is written to fail loudly if it moves, so this file is updated on purpose rather than by accident.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_seed2630_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'seed2630.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import DocumentIdentity, Sale  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.document_identity import SALE_RECEIPT, shop_blocks  # noqa: E402
from app.shared.services import get_settings_dict  # noqa: E402

SEEDED_SALES = 60


class SeededSaleIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        cls.db = SessionLocal()
        seed_database(cls.db)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def test_every_seeded_sale_has_the_identity_row_it_was_written_with(self):
        sales = self.db.query(Sale).count()
        rows = (self.db.query(DocumentIdentity)
                .filter(DocumentIdentity.document_type == SALE_RECEIPT).count())
        self.assertEqual(sales, SEEDED_SALES)
        self.assertEqual(rows, sales, "a seeded sale with no identity row prints today's settings as its own")

    def test_a_seeded_receipt_reads_back_as_frozen(self):
        sale = self.db.query(Sale).order_by(Sale.id).first()
        block = shop_blocks(self.db, SALE_RECEIPT, [sale], get_settings_dict(self.db))[sale.id]
        self.assertTrue(block["frozen"])
        self.assertEqual(block["pharmacy_name_en"], "PharmaCore Care Pharmacy")
        self.assertEqual(block["tax_number"], "EG-774-552-901")
        self.assertEqual(block["phone"], "19011")

    def test_the_frozen_row_names_the_seller_the_seed_configured(self):
        row = (self.db.query(DocumentIdentity)
               .filter(DocumentIdentity.document_type == SALE_RECEIPT)
               .order_by(DocumentIdentity.document_id).first())
        self.assertIsNotNone(row)
        self.assertEqual(row.shop_name_en, "PharmaCore Care Pharmacy")
        self.assertEqual(row.shop_name_ar, "صيدلية فارما كور للعناية الدوائية")
        self.assertEqual(row.tax_number, "EG-774-552-901")
        self.assertEqual(row.phone, "19011")
        # the RIN the e-invoice submission uses, read the same way `branch_identity` reads it
        self.assertEqual(row.eta_rin, "774552901")

    def test_every_seeded_sale_reads_back_frozen_not_just_the_first(self):
        sales = self.db.query(Sale).order_by(Sale.id).all()
        blocks = shop_blocks(self.db, SALE_RECEIPT, sales, get_settings_dict(self.db))
        cold = [s.invoice_number for s in sales if not blocks[s.id]["frozen"]]
        self.assertEqual(cold, [], "these seeded receipts would print today's settings")


if __name__ == "__main__":
    unittest.main()

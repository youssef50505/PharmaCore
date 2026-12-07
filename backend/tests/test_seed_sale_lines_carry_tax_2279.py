"""The demo's sale lines carry their VAT class, and its VAT return can state its own exemption (#2279).

The seed built every sale line with no `tax_treatment` and every invoice at 0.00, so the demo's own VAT return read
"15,756.70 taxable, 0.00 exempt, 0.00 collected, rate_not_stored" - a month that says it was all taxed and shows no
tax. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_tax2279_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 't.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, SaleItem, SystemSetting, User  # noqa: E402
from app.modules.analytics.report_extras_service import vat_report  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SeedSaleTax2279(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h,
                          json={"branch_id": 1, "opening_cash": 2000}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_a_every_seeded_sale_line_is_classified_and_the_return_states_the_exemption(self):
        """Not one line left NULL, the invoices agree with their own lines, and the month says what it is: no taxable
        turnover, the whole net exempt, nothing collected (#2279)."""
        db = SessionLocal()
        try:
            unclassified = db.query(SaleItem).filter(SaleItem.tax_treatment.is_(None)).count()
            lines = db.query(SaleItem).count()
            exempt = db.query(SaleItem).filter(SaleItem.tax_treatment == "exempt").all()
            self.assertGreater(lines, 100, "the demo stopped producing its sales")
            self.assertEqual(0, unclassified, f"{unclassified} of {lines} seeded sale lines carry no VAT class")
            self.assertEqual(lines, len(exempt), "a seeded line is classified as something other than exempt")
            self.assertTrue(all(float(i.tax_amount or 0) == 0.0 for i in exempt), "an exempt line was charged VAT")
            self.assertTrue(all(float(i.tax_rate_pct or 0) == 0.0 for i in exempt), "an exempt line carries a rate")
            for sale in db.query(Sale).all():
                self.assertAlmostEqual(float(sale.tax_amount or 0),
                                       float(sum((Decimal(str(i.tax_amount or 0)) for i in sale.items), Decimal("0"))),
                                       places=2, msg=f"{sale.invoice_number}: the invoice tax is not its lines' tax")
            user = db.query(User).filter(User.username == "admin").first()
            report = vat_report(db, None, None, user)
        finally:
            db.close()
        self.assertEqual(0.0, report["taxable_sales"], report)
        self.assertEqual(0.0, report["tax_collected"], report)
        self.assertGreater(report["exempt_sales"], 0.0, report)
        self.assertEqual("no_taxable_lines", report["tax_rate_reason"], report)

    def test_b_a_shop_item_sold_at_the_till_is_taxable_at_its_rate(self):
        """The one catalogue item the demo seeds as `shop` still comes out taxable when it is sold, so the fix did not
        turn the whole demo exempt by accident (#2279)."""
        db = SessionLocal()
        try:
            db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first().value = "14"
            med = db.query(Medicine).filter(Medicine.tax_treatment == "shop").first()
            self.assertIsNotNone(med, "the demo seeds no shop-rate medicine")
            med_id = med.id
            db.commit()
        finally:
            db.close()
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}],
            "payment_method": "cash", "amount_paid": 5000})
        self.assertEqual(200, r.status_code, r.text[:300])
        sale_id = r.json()["id"]
        db = SessionLocal()
        try:
            line = db.query(SaleItem).filter(SaleItem.sale_id == sale_id).first()
            self.assertEqual("shop", line.tax_treatment)
            self.assertEqual(14, float(line.tax_rate_pct))
            self.assertGreater(float(line.tax_amount or 0), 0.0, "a shop line was sold with no VAT on it")
            sale = db.query(Sale).filter(Sale.id == sale_id).first()
            self.assertGreater(float(sale.tax_amount or 0), 0.0)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()

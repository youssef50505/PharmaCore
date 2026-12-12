"""Review: tax collected is a liability, not profit (docs/accounting-rules.md rule 1). The analytics
profit (summary, daily series, previous period) must exclude it."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_antax_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'antax.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Sale  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class AnalyticsTaxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.client = TestClient(app)
        r = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def analytics(self):
        today = clock.today()
        return self.client.get(f"/api/reports/analytics?date_from={today - timedelta(days=60)}&date_to={today}", headers=self.h).json()

    def test_profit_excludes_tax(self):
        before = self.analytics()
        with SessionLocal() as db:
            s = db.query(Sale).filter(Sale.status == "completed").order_by(Sale.created_at.desc()).first()
            s.tax_amount = 10.0
            s.total_amount = float(s.total_amount) + 10.0
            db.commit()
        after = self.analytics()
        self.assertAlmostEqual(after["summary"]["total_sales"] - before["summary"]["total_sales"], 10.0, places=2)
        self.assertAlmostEqual(after["summary"]["total_profit"], before["summary"]["total_profit"], places=2)
        self.assertAlmostEqual(sum(x["profit"] for x in after["daily"]), after["summary"]["total_profit"], places=2)


    def test_the_two_sales_totals_are_labelled_and_tie_to_the_piaster(self):
        """The summary is gross of tax and the medicine table is net of it, so the page shows both figures: the
        difference between them has to be exactly the tax collected, and the net figure the page prints has to be the
        one the medicine report totals to (issue #1445). Deltas, so the other test's edit to the newest sale cannot
        move this one."""
        today = clock.today()
        window = f"date_from={today - timedelta(days=60)}&date_to={today}"
        before = self.analytics()["summary"]
        with SessionLocal() as db:
            s = (db.query(Sale).filter(Sale.status == "completed", Sale.created_at >= clock.now() - timedelta(days=60))
                 .order_by(Sale.created_at.asc()).first())
            s.tax_amount = float(s.tax_amount or 0) + 10.0
            s.total_amount = float(s.total_amount) + 10.0
            db.commit()
        after = self.analytics()["summary"]
        # ten pounds of VAT on an invoice: the gross total moves, the tax moves, the net figure does not
        self.assertAlmostEqual(after["tax_collected"] - before["tax_collected"], 10.0, places=2)
        self.assertAlmostEqual(after["sales_excluding_tax"], before["sales_excluding_tax"], places=2)
        self.assertAlmostEqual(after["total_sales"] - after["tax_collected"], after["sales_excluding_tax"], places=2)
        med = self.client.get(f"/api/reports/sales-by-medicine?{window}", headers=self.h).json()
        self.assertAlmostEqual(med["totals"]["revenue"], after["sales_excluding_tax"], places=2)

if __name__ == "__main__":
    unittest.main()

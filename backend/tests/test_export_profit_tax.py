"""Review: the sales export TOTAL row and the daily profit export subtract tax from profit,
like the per-invoice rows and docs/accounting-rules.md rule 1."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_exptax_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'et.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Sale  # noqa: E402
from app.modules.analytics.report_export import ExportRequest, build_sheet  # noqa: E402
from app.models import User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ExportProfitTaxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _sheet(self, kind):
        today = clock.today()
        with SessionLocal() as db:
            admin = db.query(User).filter(User.username == "admin").first()
            req = ExportRequest(db=db, user=admin, ar=False, branch_id=None, month=None,
                                date_from=today - timedelta(days=60), date_to=today)
            return build_sheet(kind, req)

    def test_totals_exclude_tax(self):
        before = {k: self._sheet(k).rows[-1][5 if k == "sales" else 3] for k in ("sales", "daily_profit")}
        with SessionLocal() as db:
            s = db.query(Sale).filter(Sale.status == "completed").order_by(Sale.created_at.desc()).first()
            s.tax_amount = 10.0
            s.total_amount = float(s.total_amount) + 10.0
            db.commit()
        after = {k: self._sheet(k).rows[-1][5 if k == "sales" else 3] for k in ("sales", "daily_profit")}
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()

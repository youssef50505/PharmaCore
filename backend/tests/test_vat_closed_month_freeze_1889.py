"""A closed month keeps the three figures its VAT return was filed on (#1889).

The close stored the output tax (as `tax_net`) and nothing else the return is built from, so a rule fix that moved
the month's input VAT left the filed return saying one thing and today's calculation another, with nothing to
compare them against. The measured case was #1878: a half-received order's input VAT moved from 96.00 to 42.67 on a
month that had already been filed.

The close now freezes the output tax, the input VAT and the payable, and the report's `closed` block compares all
three. A month closed before that keeps saying `not_frozen_at_close` about the two it never stored.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_vatfreeze_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'vf.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, PurchaseOrder  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers, move_calendar  # noqa: E402

ORDER_TAX = 42.0  # 14% of the 300.00 the three units are worth


class VatClosedMonthFreezeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            cls.branch_id = db.query(Branch.id).order_by(Branch.id).first()[0]
            cls.med_id = db.query(Medicine.id).order_by(Medicine.id).first()[0]
            db.commit()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]
        # the frozen business clock is one lever for the whole process: put it back where the suite left it
        cls.anchor = clock.today()

    @classmethod
    def tearDownClass(cls):
        move_calendar(cls.anchor)
        engine.dispose()

    def call(self, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h)

    n = 0

    def _received_order(self, day, tax=ORDER_TAX):
        """Three units at 100.00 with `tax` of VAT on the invoice, all received on `day`."""
        type(self).n += 1
        move_calendar(day)
        sid = self.call("POST", "/api/suppliers", {"name_en": f"Freeze Co {self.n}", "name_ar": f"مورد التجميد {self.n}"})
        self.assertEqual(sid.status_code, 200, sid.text)
        po = self.call("POST", "/api/purchases", {
            "supplier_id": sid.json()["id"], "branch_id": self.branch_id, "tax_amount": tax,
            "items": [{"medicine_id": self.med_id, "quantity_ordered": 3, "unit_cost": 100.0}]})
        self.assertEqual(po.status_code, 200, po.text)
        po = po.json()
        rows = self.call("GET", "/api/purchases?limit=1000").json()
        item = next(p for p in rows if p["id"] == po["id"])["items"][0]
        rec = self.call("POST", f"/api/purchases/{po['id']}/receive", {"items": [{
            "item_id": item["id"], "quantity_received": 3, "batch_number": f"FZ-{po['id']}",
            "expiry_date": (clock.today() + timedelta(days=400)).isoformat()}]})
        self.assertEqual(rec.status_code, 200, rec.text)
        move_calendar(self.anchor)  # the month has to be over before it can be closed
        return po["id"]

    def _close(self, month):
        return self.call("POST", f"/api/ledger/periods/{month}/close", {"note": "filed"})

    def _vat(self, month):
        r = self.call("GET", f"/api/reports/vat?month={month}")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _figures(self, report):
        self.assertIsNotNone(report["closed"], "the month is closed, so the block is there")
        return {f["key"]: f for f in report["closed"]["figures"]}

    def test_a_closed_month_keeps_the_three_figures_it_was_filed_on(self):
        month, day = "2019-11", date(2019, 11, 20)
        self._received_order(day)
        self.assertIsNone(self._vat(month)["closed"], "an open month has nothing to compare against")

        closed = self._close(month)
        self.assertEqual(closed.status_code, 200, closed.text)
        figures = self._figures(self._vat(month))
        for key in ("output_vat", "input_vat", "net_vat_payable"):
            self.assertTrue(figures[key]["comparable"], f"{key} is frozen with the month: {figures[key]}")
            self.assertEqual(figures[key]["difference"], 0.0, f"nothing moved yet: {figures[key]}")
        self.assertEqual(figures["input_vat"]["frozen"], ORDER_TAX)
        self.assertEqual(figures["net_vat_payable"]["frozen"], -ORDER_TAX)

    def test_a_later_change_moves_the_live_figure_and_not_the_frozen_one(self):
        month, day = "2019-09", date(2019, 9, 10)
        po_id = self._received_order(day)
        self.assertEqual(self._close(month).status_code, 200)

        # a stand-in for the #1878 shape: the month's input VAT is computed differently after the close
        with SessionLocal() as db:
            po = db.get(PurchaseOrder, po_id)
            po.tax_amount = 56.0
            db.commit()

        figures = self._figures(self._vat(month))
        self.assertEqual(figures["input_vat"]["frozen"], ORDER_TAX, "the filed figure does not move")
        self.assertEqual(figures["input_vat"]["today"], 56.0, "today's calculation does")
        self.assertEqual(figures["input_vat"]["difference"], 14.0, "and the sheet prints the gap")
        self.assertEqual(figures["net_vat_payable"]["frozen"], -ORDER_TAX)
        self.assertEqual(figures["net_vat_payable"]["today"], -56.0)
        self.assertEqual(figures["net_vat_payable"]["difference"], -14.0)

    def test_the_close_stores_the_three_figures(self):
        month, day = "2019-07", date(2019, 7, 10)
        self._received_order(day)
        closed = self._close(month)
        self.assertEqual(closed.status_code, 200, closed.text)
        summary = closed.json()["summary"]
        self.assertEqual(summary["input_vat"], ORDER_TAX)
        self.assertEqual(summary["output_vat"], 0.0)
        self.assertEqual(summary["net_vat_payable"], -ORDER_TAX)


if __name__ == "__main__":
    unittest.main()

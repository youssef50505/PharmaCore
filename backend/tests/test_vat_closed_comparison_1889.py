"""A closed month's VAT return says what the close froze beside what the month computes to today (#1889).

A close stores six figures on `AccountingPeriodClose.summary`. The VAT report recomputes the month from its rows every
time, so a fix to an accounting rule changes the return of a month that was already closed and filed, and nothing on
the page says the number moved. The report now prints the one figure both sides hold - the month's net output tax,
frozen as `tax_net` - against today's calculation with the close date, and for every figure the close did not store
(input VAT first) it says it cannot compare instead of printing a difference of zero, which would reassure without
checking anything.

The rule change is stood in for by shifting the tax `totals` returns: the rows are the same and the calculation is
different, which is exactly the shape of the defect (#1878 moved input VAT of a closed month the same way). Isolated
temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_vat_closed_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'vc.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.analytics import report_extras_service as res  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class VatClosedComparison(unittest.TestCase):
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
        today = clock.today()
        prev = today.replace(day=1) - timedelta(days=1)
        cls.month = f"{prev.year:04d}-{prev.month:02d}"
        cls.worked = datetime(prev.year, prev.month, 20, 12, 0)
        cls.expiry = (today + timedelta(days=400)).isoformat()
        db = SessionLocal()
        try:
            m = Medicine(name_en="Closed VAT", name_ar="ضريبة", barcode="CLV1", purchase_price=10, selling_price=30,
                         min_stock=0, strips_per_box=1, tablets_per_strip=1)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number="CV-1", quantity=100, purchase_price=10,
                                 expiry_date=today + timedelta(days=400)))
            db.commit()
            cls.med = m.id
        finally:
            db.close()
        sup = cls.ok(cls.c.post("/api/suppliers", headers=cls.h, json={"name_en": "CV Supplier", "name_ar": "مورد"}))["id"]
        cls.sup = sup
        with mock.patch("app.core.clock.now", return_value=cls.worked):
            sid = cls.ok(cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100}))["id"]
            cls.ok(cls.c.post("/api/sales", headers=cls.h, json={
                "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                "items": [{"medicine_id": cls.med, "quantity": 3}]}))
            pid = cls.ok(cls.c.post("/api/purchases", headers=cls.h, json={
                "supplier_id": sup, "branch_id": 1, "tax_amount": 96,
                "items": [{"medicine_id": cls.med, "quantity_ordered": 10, "unit_cost": 10}]}))["id"]
            item = next(p for p in cls.c.get("/api/purchases", headers=cls.h).json() if p["id"] == pid)["items"][0]["id"]
            cls.ok(cls.c.post(f"/api/purchases/{pid}/receive", headers=cls.h, json={"items": [{
                "item_id": item, "quantity_received": 10, "batch_number": "CV-A", "expiry_date": cls.expiry}]}))
            cls.ok(cls.c.post(f"/api/shifts/{sid}/close", headers=cls.h, json={"counted_cash": 190.0, "difference_reason": "", "notes": ""}))
        cls.ok(cls.c.post(f"/api/ledger/periods/{cls.month}/close", headers=cls.h, json={"note": "month end"}))
        cls.closed_report = cls.ok(cls.c.get(f"/api/reports/vat?month={cls.month}", headers=cls.h))

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @classmethod
    def ok(cls, r):
        assert r.status_code == 200, (r.status_code, r.text[:300])
        return r.json()

    def figure(self, key, report=None):
        block = (report or self.closed_report)["closed"]
        self.assertIsNotNone(block, "a closed month must carry the closed block")
        return next(f for f in block["figures"] if f["key"] == key)

    def test_the_output_vat_is_shown_against_what_the_close_stored(self):
        """The figure the close froze and the figure the month computes to, with the close date: on a month nothing has
        moved they are the same, and the difference is zero rather than absent."""
        out = self.figure("output_vat")
        self.assertTrue(out["comparable"])
        self.assertEqual(out["frozen"], self.closed_report["net_tax_due"])
        self.assertEqual(out["today"], out["frozen"])
        self.assertEqual(out["difference"], 0)
        self.assertTrue(self.closed_report["closed"]["closed_on"])
        self.assertEqual(self.closed_report["closed"]["month"], self.month)

    def test_a_rule_change_after_the_close_shows_as_a_difference_and_moves_no_stored_figure(self):
        """The #1878 shape: the rows stay, the calculation changes. The frozen figure stays the one that was filed, the
        live one moves, and the difference is printed. Nothing rewrites the close."""
        stored_before = next(p for p in self.ok(self.c.get("/api/ledger/periods", headers=self.h))
                             if p["month"] == self.month)["summary"]["tax_net"]
        real = res.totals

        def shifted(rows, *a, **k):
            out = dict(real(rows, *a, **k))
            out["tax"] = out["tax"] + Decimal("5")
            return out

        with mock.patch.object(res, "totals", shifted):
            moved = self.ok(self.c.get(f"/api/reports/vat?month={self.month}", headers=self.h))
        out = self.figure("output_vat", moved)
        self.assertEqual(out["frozen"], stored_before)
        self.assertEqual(out["today"], float(Decimal(str(stored_before)) + Decimal("5")))
        self.assertEqual(out["difference"], 5.0)
        stored_after = next(p for p in self.ok(self.c.get("/api/ledger/periods", headers=self.h))
                            if p["month"] == self.month)["summary"]["tax_net"]
        self.assertEqual(stored_after, stored_before, "the close was rewritten")

    def test_input_vat_is_compared_when_the_close_stored_it_and_named_when_it_did_not(self):
        """The close stores the input VAT and the payable with the output tax since #1889, so all three are compared.

        A month closed before that has nothing to compare them to: `frozen` is null - not 0 - and the reason names it,
        or the sheet would print a reassuring 0.00 for a figure nobody checked."""
        inp = self.figure("input_vat")
        self.assertTrue(inp["comparable"], inp)
        self.assertEqual(inp["frozen"], 96.0)
        self.assertEqual(inp["difference"], 0.0, "nothing has moved since the close")
        self.assertEqual(inp["today"], self.closed_report["input_vat"])
        payable = self.figure("net_vat_payable")
        self.assertTrue(payable["comparable"], payable)
        self.assertEqual(payable["difference"], 0.0)

        # a month closed before the freeze: the same report, without the two keys the old close never wrote
        import json as _json
        from app.models import AccountingPeriodClose
        with SessionLocal() as db:
            row = db.query(AccountingPeriodClose).filter(AccountingPeriodClose.month == self.month).first()
            summary = _json.loads(row.summary)
            summary.pop("input_vat", None)
            summary.pop("net_vat_payable", None)
            row.summary = _json.dumps(summary)
            db.commit()
        old = self.ok(self.c.get(f"/api/reports/vat?month={self.month}", headers=self.h))
        before = self.figure("input_vat", old)
        self.assertFalse(before["comparable"], before)
        self.assertIsNone(before["frozen"])
        self.assertIsNone(before["difference"])
        self.assertEqual(before["reason"], "not_frozen_at_close")
        self.assertEqual(before["today"], 96.0)
        self.assertFalse(self.figure("net_vat_payable", old)["comparable"])

    def test_a_branch_view_is_not_compared_to_a_shop_wide_close(self):
        """The close froze the shop's month. A branch slice subtracted from it would print a difference that belongs to
        the other branch, so the block says which comparison it cannot make."""
        branch = self.ok(self.c.get(f"/api/reports/vat?month={self.month}&branch_id=1", headers=self.h))
        out = self.figure("output_vat", branch)
        self.assertFalse(out["comparable"])
        self.assertEqual(out["reason"], "branch_view")
        self.assertIsNone(out["difference"])
        self.assertEqual(out["frozen"], self.closed_report["net_tax_due"])

    def test_an_open_month_carries_no_closed_block(self):
        current = f"{clock.today().year:04d}-{clock.today().month:02d}"
        open_report = self.ok(self.c.get(f"/api/reports/vat?month={current}", headers=self.h))
        self.assertIsNone(open_report["closed"])


if __name__ == "__main__":
    unittest.main()

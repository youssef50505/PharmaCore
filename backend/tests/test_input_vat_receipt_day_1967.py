"""A purchase order's input VAT belongs to the month of each receipt, not to the month of the order (#1967).

The VAT report summed the order's whole tax onto the order's first receipt day, and read that tax off what has
arrived so far. The ledger already books one entry per receipt, on the receipt's own day, with that receipt's
share of the tax (#2150). So the third of an order that arrives in December moved November's input VAT after
November had been filed, and the return and the ledger printed two numbers for the same month.

The case, hand-computed: an order of 3 x 100.00 with 42.00 of tax on the invoice. Two units arrive on 20
November, so 28.00 of the tax is November's (42.00 x 200.00 / 300.00). The third arrives on 5 December and
carries the other 14.00. November stays 28.00 however many times the report is read, and the ledger's November
"Goods received" entry carries the same 28.00.

Each test keeps its own pair of months: the class seeds once and every test adds an order to the same database,
so two tests in one month would read each other's tax.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ivday_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ivday.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine  # noqa: E402
from app.modules.finance.ledger import journal  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers, move_calendar  # noqa: E402

ORDER_TAX = 42.0  # 14% of the 300.00 the three units are worth


class InputVatFollowsTheReceiptDayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch_id = db.query(Branch.id).order_by(Branch.id).first()[0]
            cls.med_id = db.query(Medicine.id).order_by(Medicine.id).first()[0]
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]
        # the frozen business clock is one lever for the whole process: put it back where the suite left it, or the
        # next module in the same run ages a payable from 2019 (the shared-state leak in #2144)
        cls.anchor = clock.today()

    @classmethod
    def tearDownClass(cls):
        move_calendar(cls.anchor)
        engine.dispose()

    def call(self, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h)

    n = 0

    def _order(self):
        """Three units at 100.00 each, with 42.00 of tax on the invoice: 14% of 300.00."""
        type(self).n += 1
        sid = self.call("POST", "/api/suppliers", {"name_en": f"Receipt Day Co {self.n}",
                                                  "name_ar": f"مورد يوم الاستلام {self.n}"})
        self.assertEqual(sid.status_code, 200, sid.text)
        sid = sid.json()["id"]
        po = self.call("POST", "/api/purchases", {
            "supplier_id": sid, "branch_id": self.branch_id, "tax_amount": ORDER_TAX,
            "items": [{"medicine_id": self.med_id, "quantity_ordered": 3, "unit_cost": 100.0}]})
        self.assertEqual(po.status_code, 200, po.text)
        po = po.json()
        rows = self.call("GET", "/api/purchases?limit=1000").json()
        item = next(p for p in rows if p["id"] == po["id"])["items"][0]
        return po, item

    def _receive(self, po, item, units, day):
        move_calendar(day)
        rec = self.call("POST", f"/api/purchases/{po['id']}/receive", {"items": [{
            "item_id": item["id"], "quantity_received": units,
            "batch_number": f"RD-{po['id']}-{item['id']}-{day.isoformat()}",
            "expiry_date": (clock.today() + timedelta(days=400)).isoformat()}]})
        self.assertEqual(rec.status_code, 200, rec.text)
        return rec

    def _input_vat(self, month):
        r = self.call("GET", f"/api/reports/vat?month={month}")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _ledger_input_vat(self, month):
        """The 2100 debit the ledger books for goods received in the month."""
        year, mon = (int(p) for p in month.split("-"))
        first = date(year, mon, 1)
        last = (date(year + (mon == 12), mon % 12 + 1, 1)) - timedelta(days=1)
        db = SessionLocal()
        try:
            total = 0.0
            for entry in journal(db, first, last):
                if entry["source"] != "purchases":
                    continue
                total += sum(float(d) for a, d, _c in entry["lines"] if a == "2100")
        finally:
            db.close()
        return round(total, 2)

    def test_november_keeps_the_tax_of_what_arrived_in_november(self):
        """Two of three units in November carry 28.00 of the 42.00, and December's third does not move it."""
        po, item = self._order()
        self._receive(po, item, 2, date(2019, 11, 20))

        november = self._input_vat("2019-11")
        self.assertEqual(november["input_vat"], 28.0,
                         f"2 of 3 units at 100.00 carry 28.00 of a 42.00 tax: {november['input_vat']}")

        self._receive(po, item, 1, date(2019, 12, 5))

        november = self._input_vat("2019-11")
        self.assertEqual(november["input_vat"], 28.0,
                         "the third unit arrived in December: November's filed figure must not move "
                         f"(read {november['input_vat']})")
        december = self._input_vat("2019-12")
        self.assertEqual(december["input_vat"], 14.0,
                         f"the unit that arrived on 5 December carries the other 14.00: {december['input_vat']}")

    def test_the_return_and_the_ledger_read_the_same_number(self):
        """September's input VAT is the 2100 debit the ledger books for the goods that arrived in September."""
        po, item = self._order()
        self._receive(po, item, 2, date(2019, 9, 20))
        self._receive(po, item, 1, date(2019, 10, 5))

        for month, expected in (("2019-09", 28.0), ("2019-10", 14.0)):
            report = self._input_vat(month)["input_vat"]
            ledger = self._ledger_input_vat(month)
            self.assertEqual(report, expected, f"{month} in the VAT report: {report}")
            self.assertEqual(ledger, expected, f"{month} in the ledger: {ledger}")
            self.assertEqual(report, ledger, f"{month}: the return and the ledger disagree ({report} vs {ledger})")

    def test_a_month_that_received_the_whole_order_does_not_move(self):
        """All three units in one month: that month carries the whole 42.00 and the next carries nothing."""
        po, item = self._order()
        self._receive(po, item, 3, date(2019, 7, 20))

        self.assertEqual(self._input_vat("2019-07")["input_vat"], 42.0, "the whole order arrived in July")
        self.assertEqual(self._ledger_input_vat("2019-07"), 42.0, "the ledger books the whole tax with the goods")
        august = self._input_vat("2019-08")
        self.assertIn(august["input_vat"], (None, 0.0),
                      f"nothing was received in August, so it carries no input VAT: {august['input_vat']}")

    def test_three_receipts_split_the_tax_by_value(self):
        """One unit in May, two in June: 14.00 and 28.00, and the two months add back to 42.00."""
        po, item = self._order()
        self._receive(po, item, 1, date(2019, 5, 20))
        self._receive(po, item, 1, date(2019, 6, 5))
        self._receive(po, item, 1, date(2019, 6, 18))

        may = self._input_vat("2019-05")["input_vat"]
        june = self._input_vat("2019-06")["input_vat"]
        self.assertEqual(may, 14.0, f"one unit of three carries a third of 42.00: {may}")
        self.assertEqual(june, 28.0, f"the two June units carry 28.00: {june}")
        self.assertEqual(round(may + june, 2), 42.0, "the receipts together carry the order's whole tax")
        self.assertEqual(self._ledger_input_vat("2019-05"), 14.0, "the ledger splits the same way")
        self.assertEqual(self._ledger_input_vat("2019-06"), 28.0, "the ledger splits the same way")


if __name__ == "__main__":
    unittest.main()

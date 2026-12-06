"""Reports: the per-medicine sales report and its export tie to the ledger for the same period.

The analytics report only shows the top few medicines. This report is the whole table for a period, net of the
refunds made in that period (accounting.sale_effects rules), and its totals must equal what the ledger says:
revenue net of tax, profit, and units sold. The export the owner sends must carry the same total as the API, and a
pharmacist without see_profit must never see a profit figure. Isolated temporary SQLite database.
"""
import io
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_medsales_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'medsales.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, Sale, SaleItem, SaleReturn, SaleReturnItem, StockMovement, User  # noqa: E402
from app.modules.analytics.reports_service import reports_analytics, sales_by_medicine_report  # noqa: E402
from app.modules.finance.accounting import sale_effects, totals as acct_totals  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402



def units_by_unit(totals):
    """The per-unit totals as {unit: qty}, the way the report carries them."""
    return {u["unit"]: u["units_sold"] for u in totals["units_by_unit"]}


def _at(day, hour=10):
    return datetime.combine(day, datetime.min.time()) + timedelta(hours=hour)


class SalesByMedicineReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            # a quiet window long before the seed data, so only these invoices fall inside it
            cls.end = clock.today() - timedelta(days=400)
            cls.d1, cls.d2, cls.d3 = cls.end - timedelta(days=6), cls.end - timedelta(days=4), cls.end - timedelta(days=1)
            b = db.query(Branch).first()
            u = db.query(User).filter(User.username == "admin").first()
            cls.branch_id = b.id

            def medicine(en, ar, spb=1, tps=1):
                m = Medicine(name_en=en, name_ar=ar, barcode=en[:4], purchase_price=60.0, selling_price=100.0,
                             strips_per_box=spb, tablets_per_strip=tps, min_stock=0, is_active=True)
                db.add(m)
                db.flush()
                return m

            cls.a = medicine("Amoxil 500", "أموكسيل ٥٠٠")
            cls.b = medicine("Panadol", "بنادول", spb=2, tps=10)  # 20 tablets in a box

            def sale(inv, day, items, status="completed"):
                total = sum(line for _, _, _, line, _ in items)
                cost = sum(c * q for _, q, _, _, c in items)
                s = Sale(invoice_number=inv, branch_id=b.id, cashier_id=u.id, subtotal=total, total_amount=total,
                         tax_amount=0.0, total_cost=cost, status=status, payment_method="cash", created_at=_at(day))
                db.add(s)
                db.flush()
                for med, qty, unit, line, unit_cost in items:
                    db.add(SaleItem(sale_id=s.id, medicine_id=med.id, medicine_name_en=med.name_en,
                                    medicine_name_ar=med.name_ar, quantity=qty, unit=unit,
                                    unit_price=line / qty, unit_cost=unit_cost, line_total=line))
                db.flush()
                return s

            # A: 2 boxes day 1, 1 box day 2; B: 1 box day 1, 5 tablets day 2, 2 boxes day 1
            s1 = sale("MS-1", cls.d1, [(cls.a, 2, "box", 200.0, 60.0), (cls.b, 1, "box", 200.0, 100.0)])
            sale("MS-2", cls.d2, [(cls.a, 1, "box", 100.0, 60.0)])
            sale("MS-3", cls.d2, [(cls.b, 5, "tablet", 50.0, 2.0)])
            s5 = sale("MS-5", cls.d1, [(cls.b, 2, "box", 400.0, 100.0)])
            # an invoice refunded in full: the sale keeps its day, the refund lands on the refund day (day 3)
            refunded = sale("MS-4", cls.d2, [(cls.a, 1, "box", 100.0, 60.0)], status="refunded")
            db.add(StockMovement(medicine_id=cls.a.id, branch_id=b.id, movement_type="REFUND", quantity_change=1,
                                 reference_type="REFUND", reference_id=refunded.id, created_at=_at(cls.d3, 11)))
            # a partial return on a completed invoice: 1 of the 2 boxes of B comes back on day 3
            ret = SaleReturn(sale_id=s5.id, branch_id=b.id, user_id=u.id, refund_method="cash",
                             refund_amount=200.0, reason="returned", created_at=_at(cls.d3, 12))
            db.add(ret)
            db.flush()
            item = db.query(SaleItem).filter(SaleItem.sale_id == s5.id).first()
            db.add(SaleReturnItem(return_id=ret.id, sale_item_id=item.id, medicine_id=cls.b.id, unit="box",
                                  unit_price=200.0, quantity=1, amount=200.0))
            db.commit()
        cls.client = TestClient(app)
        cls.tok = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")}.items():
            r = cls.client.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, r.text
            cls.tok[role] = r.json()["access_token"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def report(self, date_from=None, date_to=None, role="admin", branch_id=None):
        q = f"/api/reports/sales-by-medicine?date_from={date_from or self.d1}&date_to={date_to or self.end}"
        if branch_id:
            q += f"&branch_id={branch_id}"
        r = self.client.get(q, headers={"Authorization": f"Bearer {self.tok[role]}"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def ledger(self, date_from, date_to):
        with SessionLocal() as db:
            lo = datetime.combine(date_from, datetime.min.time())
            hi = datetime.combine(date_to + timedelta(days=1), datetime.min.time())
            return acct_totals(sale_effects(db, lo, hi))

    def export(self, role="admin", lang="en", extra=""):
        return self.export_window(self.d1, self.end, role=role, lang=lang, extra=extra)

    def export_window(self, date_from, date_to, role="admin", lang="en", extra=""):
        r = self.client.get(f"/api/reports/export?report_type=sales_by_medicine&fmt=xlsx&lang={lang}"
                            f"&date_from={date_from}&date_to={date_to}{extra}",
                            headers={"Authorization": f"Bearer {self.tok[role]}"})
        self.assertEqual(r.status_code, 200, r.text)
        ws = load_workbook(io.BytesIO(r.content)).active
        return [[c.value for c in row] for row in ws.iter_rows()]

    # --- the numbers themselves -------------------------------------------------------------

    def test_net_revenue_and_units_per_medicine(self):
        d = {r["name_en"]: r for r in self.report()["rows"]}
        self.assertEqual(d["Amoxil 500"]["units_sold"], 3)  # 2 + 1 sold, the refunded box taken back
        self.assertEqual(d["Amoxil 500"]["unit"], "box")
        self.assertEqual(Decimal(str(d["Amoxil 500"]["revenue"])), Decimal("300.00"))
        self.assertEqual(d["Panadol"]["units_sold"], 45)  # 1 + 2 boxes - 1 returned = 2 boxes of 20, plus 5 tablets
        self.assertEqual(d["Panadol"]["unit"], "tablet")
        self.assertEqual(Decimal(str(d["Panadol"]["revenue"])), Decimal("450.00"))

    def test_totals_equal_the_ledger_for_the_same_period(self):
        d = self.report()
        led = self.ledger(self.d1, self.end)
        self.assertEqual(Decimal(str(d["totals"]["revenue"])), led["revenue"])
        self.assertEqual(Decimal(str(d["totals"]["profit"])), led["revenue"] - led["cogs"])
        self.assertEqual(Decimal(str(d["totals"]["revenue"])), Decimal("750.00"))
        self.assertEqual(Decimal(str(d["totals"]["profit"])), Decimal("360.00"))
        # 3 boxes of Amoxil and 45 tablets of Panadol are not 48 of anything: the total is per unit, and the
        # single figure is withheld while the units are mixed
        self.assertIsNone(d["totals"]["units_sold"], d["totals"])
        self.assertEqual(d["totals"]["units_by_unit"],
                         [{"unit": "box", "units_sold": 3}, {"unit": "tablet", "units_sold": 45}])
        self.assertEqual(d["totals"]["medicines"], 2)
        self.assertEqual(d["totals"]["revenue"], round(sum(r["revenue"] for r in d["rows"]), 2))

    def test_totals_equal_the_analytics_profit_for_the_same_period(self):
        with SessionLocal() as db:
            admin = db.query(User).filter(User.username == "admin").first()
            an = reports_analytics(None, self.d1, self.end, False, db, admin)
        self.assertEqual(Decimal(str(self.report()["totals"]["profit"])), Decimal(str(an["summary"]["total_profit"])))

    def test_the_same_numbers_whichever_way_the_period_is_sliced(self):
        whole = self.report()["totals"]
        days = [self.report(self.d1 + timedelta(days=i), self.d1 + timedelta(days=i))["totals"]
                for i in range((self.end - self.d1).days + 1)]
        weeks = [self.report(self.d1, self.d1 + timedelta(days=3))["totals"],
                 self.report(self.d1 + timedelta(days=4), self.end)["totals"]]
        for label, parts in (("days", days), ("weeks", weeks)):
            self.assertEqual(round(sum(p["revenue"] for p in parts), 2), whole["revenue"], label)
            self.assertEqual(round(sum(p["profit"] for p in parts), 2), whole["profit"], label)
            summed: dict = {}
            for p in parts:
                for unit, qty in units_by_unit(p).items():
                    summed[unit] = summed.get(unit, 0) + qty
            self.assertEqual(summed, units_by_unit(whole), label)
        self.assertEqual(round(sum(d["revenue"] for d in days), 2), 750.00)

    def test_per_medicine_totals_are_slice_invariant_too(self):
        whole = {r["name_en"]: Decimal(str(r["revenue"])) for r in self.report()["rows"]}
        parts = {}
        for i in range((self.end - self.d1).days + 1):
            day = self.d1 + timedelta(days=i)
            for r in self.report(day, day)["rows"]:
                parts[r["name_en"]] = parts.get(r["name_en"], Decimal("0")) + Decimal(str(r["revenue"]))
        self.assertEqual(parts, whole)

    def test_a_branch_filter_keeps_the_same_totals_for_that_branch(self):
        d = self.report(branch_id=self.branch_id)
        self.assertEqual(Decimal(str(d["totals"]["revenue"])), Decimal("750.00"))
        # an unknown branch is refused, never silently empty
        r = self.client.get(f"/api/reports/sales-by-medicine?date_from={self.d1}&date_to={self.end}&branch_id=999999",
                            headers={"Authorization": f"Bearer {self.tok['admin']}"})
        self.assertGreaterEqual(r.status_code, 400, r.text)

    # --- an invoice discounted as a whole ----------------------------------------------------

    def discounted_sale(self, day, invoice, lines, discount, tax=0.0, status="completed"):
        """A sale discounted on the invoice, the way the till writes one: Sale.discount_amount carries the whole
        discount, and every line keeps discount_amount 0 and its line_total before that discount."""
        with SessionLocal() as db:
            u = db.query(User).filter(User.username == "admin").first()
            meds = {m.name_en: m for m in db.query(Medicine).all()}
            subtotal = round(sum(line for _, _, line, _ in lines), 2)
            s = Sale(invoice_number=invoice, branch_id=self.branch_id, cashier_id=u.id, subtotal=subtotal,
                     discount_amount=discount, tax_amount=tax, total_amount=round(subtotal - discount + tax, 2),
                     total_cost=round(sum(qty * cost for _, qty, _, cost in lines), 2), status=status,
                     payment_method="cash", created_at=_at(day))
            db.add(s)
            db.flush()
            for name, qty, line, cost in lines:
                med = meds[name]
                db.add(SaleItem(sale_id=s.id, medicine_id=med.id, medicine_name_en=med.name_en,
                                medicine_name_ar=med.name_ar, quantity=qty, unit="box", unit_price=line / qty,
                                unit_cost=cost, discount_amount=0.0, line_total=line))
            db.commit()
            return s.id

    def test_an_invoice_discount_comes_off_the_medicines_it_was_given_on(self):
        """The till writes an invoice-wide discount on the sale, not on its lines. Counting the bare line totals
        shows money the shop never charged, and leaves the medicine rows disagreeing with the summary above them."""
        day = self.end - timedelta(days=60)
        self.discounted_sale(day, "MS-DISC-1", [("Amoxil 500", 2, 200.0, 60.0), ("Panadol", 1, 100.0, 100.0)],
                             discount=10.0)
        d = self.report(day, day)
        rows = {r["name_en"]: r for r in d["rows"]}
        # 10.00 over lines of 200 and 100 is 6.67 and 3.33: the last line takes the rounding rest, so the shares
        # add up to the discount exactly, the way the ETA receipt and a refund already split it
        self.assertEqual(Decimal(str(rows["Amoxil 500"]["revenue"])), Decimal("193.33"))
        self.assertEqual(Decimal(str(rows["Panadol"]["revenue"])), Decimal("96.67"))
        self.assertEqual(Decimal(str(rows["Amoxil 500"]["profit"])), Decimal("73.33"))  # 193.33 - 120 cost
        self.assertEqual(Decimal(str(rows["Panadol"]["profit"])), Decimal("-3.33"))  # 96.67 - 100 cost
        self.assertEqual(Decimal(str(d["totals"]["revenue"])), Decimal("290.00"))
        self.assertEqual(Decimal(str(d["totals"]["profit"])), Decimal("70.00"))
        led = self.ledger(day, day)
        self.assertEqual(Decimal(str(d["totals"]["revenue"])), led["revenue"])
        self.assertEqual(Decimal(str(d["totals"]["profit"])), led["revenue"] - led["cogs"])
        with SessionLocal() as db:
            admin = db.query(User).filter(User.username == "admin").first()
            an = reports_analytics(None, day, day, False, db, admin)
        self.assertEqual(Decimal(str(d["totals"]["revenue"])), Decimal(str(an["summary"]["total_sales"])))
        self.assertEqual(Decimal(str(d["totals"]["profit"])), Decimal(str(an["summary"]["total_profit"])))
        # the category chart and the profit leader are built from the same per-medicine totals, so they tie too
        self.assertEqual(round(sum(c["revenue"] for c in an["category_breakdown"]), 2), 290.00)
        self.assertEqual(round(sum(r["revenue"] for r in an["highest_profit"]), 2), 290.00)
        self.assertEqual(round(sum(c["profit"] for c in an["category_breakdown"]), 2), 70.00)
        # the sheet the accountant files is built from the same rows, so it has to carry the same total
        grid = self.export_window(day, day)
        total = next(row for row in grid if row and str(row[0]).startswith(("TOTAL", "Total")))
        self.assertEqual(Decimal(str(total[3])), Decimal("290.00"))
        self.assertEqual(Decimal(str(total[4])), Decimal("70.00"))

    def test_a_discounted_invoice_refunded_in_full_nets_to_nothing(self):
        """A full refund gives back what was paid, discount included. The sale comes off at the discounted value
        and the refund takes back the same value, so the pair leaves no residue on the medicine page."""
        day = self.end - timedelta(days=50)
        sale_id = self.discounted_sale(day, "MS-DISC-2",
                                       [("Amoxil 500", 1, 200.0, 60.0), ("Panadol", 1, 100.0, 100.0)],
                                       discount=30.0)
        with SessionLocal() as db:
            db.query(Sale).filter(Sale.id == sale_id).update({"status": "refunded"})
            med = db.query(Medicine).filter(Medicine.name_en == "Amoxil 500").one()
            db.add(StockMovement(medicine_id=med.id, branch_id=self.branch_id, movement_type="REFUND",
                                 quantity_change=1, reference_type="REFUND", reference_id=sale_id,
                                 created_at=_at(day + timedelta(days=3), 11)))
            db.commit()
        d = self.report(day, day + timedelta(days=5))
        self.assertEqual(Decimal(str(d["totals"]["revenue"])), Decimal("0.00"))
        self.assertEqual(Decimal(str(d["totals"]["profit"])), Decimal("0.00"))
        led = self.ledger(day, day + timedelta(days=5))
        self.assertEqual(led["revenue"], Decimal("0.00"))
        with SessionLocal() as db:
            admin = db.query(User).filter(User.username == "admin").first()
            an = reports_analytics(None, day, day + timedelta(days=5), False, db, admin)
        self.assertEqual(Decimal(str(d["totals"]["revenue"])), Decimal(str(an["summary"]["total_sales"])))

    # --- who sees profit -------------------------------------------------------------------

    def test_a_pharmacist_gets_no_profit_figure_at_all(self):
        d = self.report(role="pharmacist")
        self.assertNotIn("profit", d["totals"])
        for r in d["rows"]:
            self.assertNotIn("profit", r)
        self.assertEqual(Decimal(str(d["totals"]["revenue"])), Decimal("750.00"))

    # --- the export the owner sends --------------------------------------------------------

    def test_export_total_row_equals_the_api_total(self):
        grid = self.export()
        index = next(i for i, r in enumerate(grid) if r and str(r[0]).startswith(("TOTAL", "Total")))
        total = grid[index]
        self.assertEqual(Decimal(str(total[3])), Decimal(str(self.report()["totals"]["revenue"])))
        # mixed units: the total says nothing in that column and the breakdown follows underneath, one row per unit
        self.assertEqual(total[2], "-", total)
        breakdown = {str(r[1]).lower(): int(r[2]) for r in grid[index + 1:index + 3] if r and r[2] not in (None, "")}
        self.assertEqual(breakdown, {"box": 3, "tablet": 45}, grid[index:index + 3])

    def test_a_single_unit_period_keeps_a_plain_total(self):
        """One medicine in the period, counted in boxes: the total is a number and the export has no breakdown."""
        day = self.end - timedelta(days=30)
        with SessionLocal() as db:
            u = db.query(User).filter(User.username == "admin").first()
            med = db.query(Medicine).filter(Medicine.barcode == "Amox").one()  # the box-only medicine
            s = Sale(invoice_number="MS-ONE-UNIT", branch_id=self.branch_id, cashier_id=u.id, subtotal=200.0,
                     total_amount=200.0, tax_amount=0.0, total_cost=120.0, status="completed", payment_method="cash",
                     created_at=_at(day))
            db.add(s)
            db.flush()
            db.add(SaleItem(sale_id=s.id, medicine_id=med.id, medicine_name_en=med.name_en,
                            medicine_name_ar=med.name_ar, quantity=2, unit="box", unit_price=100.0,
                            unit_cost=60.0, line_total=200.0))
            db.commit()
        totals = self.report(day, day)["totals"]
        self.assertEqual(totals["units_sold"], 2, totals)
        self.assertEqual(totals["units_by_unit"], [{"unit": "box", "units_sold": 2}])
        r = self.client.get(f"/api/reports/export?report_type=sales_by_medicine&fmt=xlsx&lang=en"
                            f"&date_from={day}&date_to={day}", headers={"Authorization": f"Bearer {self.tok['admin']}"})
        self.assertEqual(r.status_code, 200, r.text)
        grid = [[c.value for c in row] for row in load_workbook(io.BytesIO(r.content)).active.iter_rows()]
        index = next(i for i, row in enumerate(grid) if row and str(row[0]).startswith(("TOTAL", "Total")))
        self.assertEqual(int(grid[index][2]), 2)
        self.assertEqual(len(grid), index + 1, "a single-unit period needs no breakdown row after the total")

    def test_export_has_arabic_headers_and_no_emoji(self):
        grid = self.export(lang="ar")
        header = next([str(c) for c in row] for row in grid
                      if row and all(c not in (None, "") for c in row) and len(row) > 1)
        for h in header:
            self.assertTrue(any("\u0600" <= ch <= "\u06ff" for ch in h), h)
        flat = " ".join(str(c) for row in grid for c in row if c)
        self.assertFalse(any(ord(ch) > 0x2100 and not ("\u0600" <= ch <= "\u06ff") for ch in flat), flat[:200])

    def test_export_restricted_role_has_no_profit_column(self):
        grid = self.export(role="pharmacist")
        header = next([str(c) for c in row] for row in grid
                      if row and all(c not in (None, "") for c in row) and len(row) > 1)
        self.assertFalse(any("profit" in h.lower() or "ربح" in h for h in header), header)
        self.assertEqual(len(header), 4)


if __name__ == "__main__":
    unittest.main()


class TaxedReturnReportTests(unittest.TestCase):
    """A partial return on a taxed invoice (#1456): the refund hands back what the customer paid, tax included, so
    the report must take only the net of it off revenue - the same net the P&L and the ledger book - or it comes out
    short by the VAT on every returned line."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            cls.end = clock.today() - timedelta(days=400)
            cls.d1 = cls.end - timedelta(days=6)
            b = db.query(Branch).first()
            u = db.query(User).filter(User.username == "admin").first()
            m = Medicine(name_en="Taxed 68", name_ar="خاضع ٦٨", barcode="TAX1", purchase_price=52.0, selling_price=68.0,
                         strips_per_box=1, tablets_per_strip=1, min_stock=0, is_active=True)
            db.add(m)
            db.flush()
            # 2 boxes at 68.00, 14% VAT: subtotal 136.00, tax 19.04, total 155.04, cost 104.00
            s = Sale(invoice_number="TX-1", branch_id=b.id, cashier_id=u.id, subtotal=136.0, total_amount=155.04,
                     tax_amount=19.04, total_cost=104.0, status="completed", payment_method="cash", created_at=_at(cls.d1))
            db.add(s)
            db.flush()
            item = SaleItem(sale_id=s.id, medicine_id=m.id, medicine_name_en=m.name_en, medicine_name_ar=m.name_ar,
                            quantity=2, unit="box", unit_price=68.0, unit_cost=52.0, line_total=136.0)
            db.add(item)
            db.flush()
            # 1 of the 2 boxes comes back: 68.00 net + 9.52 tax = 77.52 handed back
            ret = SaleReturn(sale_id=s.id, branch_id=b.id, user_id=u.id, refund_method="cash",
                             refund_amount=77.52, reason="qc", created_at=_at(cls.d1, 12))
            db.add(ret)
            db.flush()
            db.add(SaleReturnItem(return_id=ret.id, sale_item_id=item.id, medicine_id=m.id, unit="box",
                                  unit_price=77.52, quantity=1, amount=77.52))
            db.commit()
        cls.client = TestClient(app)
        r = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.tok = r.json()["access_token"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def report(self):
        r = self.client.get(f"/api/reports/sales-by-medicine?date_from={self.d1}&date_to={self.end}",
                            headers={"Authorization": f"Bearer {self.tok}"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def ledger(self):
        with SessionLocal() as db:
            lo = datetime.combine(self.d1, datetime.min.time())
            hi = datetime.combine(self.end + timedelta(days=1), datetime.min.time())
            return acct_totals(sale_effects(db, lo, hi))

    def test_the_tax_inside_a_return_comes_off_once(self):
        d = self.report()
        led = self.ledger()
        # 155.04 sold - 77.52 handed back = 77.52, of which 9.52 is tax: 68.00 revenue, 52.00 cost, 16.00 profit
        self.assertEqual(Decimal(str(d["totals"]["revenue"])), Decimal("68.00"))
        self.assertEqual(Decimal(str(d["totals"]["revenue"])), led["revenue"])
        self.assertEqual(Decimal(str(d["totals"]["profit"])), led["revenue"] - led["cogs"])
        self.assertEqual(Decimal(str(d["totals"]["profit"])), Decimal("16.00"))

    def test_the_medicine_row_carries_the_same_net(self):
        row = next(r for r in self.report()["rows"] if r["name_en"] == "Taxed 68")
        self.assertEqual(Decimal(str(row["revenue"])), Decimal("68.00"))
        self.assertEqual(Decimal(str(row["profit"])), Decimal("16.00"))
        self.assertEqual(row["units_sold"], 1)



class MultiLineReturnRoundingTests(unittest.TestCase):
    """A return spread over several lines (#1456 review): the net is computed once for the return and allocated
    over its lines, so the report ties to the ledger exactly. Scaling each line on its own rounds three times and
    lands a piaster over: 33.33 / 33.33 / 33.34 of a 100.00 refund on a 155.04 invoice with 19.04 tax is 87.72,
    not 87.73."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            cls.end = clock.today() - timedelta(days=400)
            cls.d1 = cls.end - timedelta(days=6)
            b = db.query(Branch).first()
            u = db.query(User).filter(User.username == "admin").first()
            meds = []
            for n, line in enumerate((45.33, 45.33, 45.34), start=1):
                m = Medicine(name_en=f"Line {n}", name_ar=f"line {n}", barcode=f"ML{n}", purchase_price=line / 2,
                             selling_price=line, strips_per_box=1, tablets_per_strip=1, min_stock=0, is_active=True)
                db.add(m)
                db.flush()
                meds.append((m, line))
            # 136.00 subtotal, 14% VAT: 19.04 tax, 155.04 total
            s = Sale(invoice_number="ML-1", branch_id=b.id, cashier_id=u.id, subtotal=136.0, total_amount=155.04,
                     tax_amount=19.04, total_cost=68.0, status="completed", payment_method="cash", created_at=_at(cls.d1))
            db.add(s)
            db.flush()
            items = []
            for m, line in meds:
                it = SaleItem(sale_id=s.id, medicine_id=m.id, medicine_name_en=m.name_en, medicine_name_ar=m.name_ar,
                              quantity=1, unit="box", unit_price=line, unit_cost=line / 2, line_total=line)
                db.add(it)
                db.flush()
                items.append((it, m))
            # 100.00 handed back across the three lines: 87.72 net + 12.28 tax
            ret = SaleReturn(sale_id=s.id, branch_id=b.id, user_id=u.id, refund_method="cash",
                             refund_amount=100.0, reason="qc", created_at=_at(cls.d1, 12))
            db.add(ret)
            db.flush()
            for (it, m), amount in zip(items, (33.33, 33.33, 33.34)):
                db.add(SaleReturnItem(return_id=ret.id, sale_item_id=it.id, medicine_id=m.id, unit="box",
                                      unit_price=amount, quantity=1, amount=amount))
            db.commit()
        cls.client = TestClient(app)
        r = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.tok = r.json()["access_token"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def report(self):
        r = self.client.get(f"/api/reports/sales-by-medicine?date_from={self.d1}&date_to={self.end}",
                            headers={"Authorization": f"Bearer {self.tok}"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_three_line_return_nets_to_the_ledger_exactly(self):
        d = self.report()
        with SessionLocal() as db:
            lo = datetime.combine(self.d1, datetime.min.time())
            hi = datetime.combine(self.end + timedelta(days=1), datetime.min.time())
            led = acct_totals(sale_effects(db, lo, hi))
        # 136.00 sold net of tax, 87.72 of it handed back: 48.28. The ledger carries the tax share unrounded
        # (12.2807...), so the tie is to the piaster: the report rounds, and must round to the ledger's own figure.
        penny = Decimal("0.01")
        self.assertEqual(Decimal(str(d["totals"]["revenue"])), Decimal("48.28"))
        self.assertEqual(Decimal(str(d["totals"]["revenue"])), led["revenue"].quantize(penny, rounding=ROUND_HALF_UP))
        self.assertEqual(Decimal(str(d["totals"]["profit"])),
                         (led["revenue"] - led["cogs"]).quantize(penny, rounding=ROUND_HALF_UP))

    def test_the_returned_part_is_split_over_the_lines_without_a_lost_piaster(self):
        rows = {r["name_en"]: Decimal(str(r["revenue"])) for r in self.report()["rows"]}
        # each line keeps its own sold value minus its share of the 87.72 net; the shares are 29.24 three times
        self.assertEqual(rows["Line 1"], Decimal("16.09"))
        self.assertEqual(rows["Line 2"], Decimal("16.09"))
        self.assertEqual(rows["Line 3"], Decimal("16.10"))
        self.assertEqual(sum(rows.values()), Decimal("48.28"))

"""The invoice history is searchable on the server: by number, by customer, and by date (#1949).

A pharmacy at 200 invoices a day fills the till's 40-row window in two or three hours. After that a walk-in customer
comes back with yesterday's paper and there is no screen that will find that invoice: the customer page needs a
registered customer, the reports are aggregates, and the receipt PDF needs the sale id that the person is looking for.
`GET /api/sales` now filters on the server, so the window is a page of the matches instead of the only invoices that
can be reached.

Isolated temporary SQLite database, one per module.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_history_1949_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'history.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.clock import now as clock_now, today as clock_today  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, SaleItem, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

SALES = 45  # more than the 40-row window the till used to ask for


class InvoiceHistorySearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            # The demo catalogue is this file's raw material, so the file asks for it itself instead of depending on
            # how the runner was started: without the flag the seed writes a minimal database with no medicines. The
            # flag is put back afterwards so it cannot leak into another module in a one-process run.
            was = os.environ.get("PHARMACORE_DEMO_DATA")
            os.environ["PHARMACORE_DEMO_DATA"] = "1"
            try:
                seed_database(db)
            finally:
                if was is None:
                    os.environ.pop("PHARMACORE_DEMO_DATA", None)
                else:
                    os.environ["PHARMACORE_DEMO_DATA"] = was
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            # The seed's own invoices are dated across the month, some of them later today than "now", so they would
            # outrank and out-count anything this file makes. The fixture starts from an empty history and rings its
            # own 45 invoices, which is the only history any assertion below is allowed to see.
            db.query(SaleItem).delete()
            db.query(Sale).delete()
            # The fixture brings its own stock instead of leaning on how deep the seed's batches are (#1644): the test
            # sells one unit of the same medicine 45 times, so it opens a batch deep enough and unexpired below, once
            # it knows which branch the till sells from.
            med = db.query(Medicine).order_by(Medicine.id).first()
            assert med is not None, "the seed has no medicines"
            cls.med_id = med.id
            cls.med_price = getattr(med, "selling_price", None)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.branch = r.json()["user"]["branch_id"]
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": cls.branch,
                                                                   "opening_cash": 500}).status_code == 200
        db = SessionLocal()
        try:
            db.add(MedicineBatch(medicine_id=cls.med_id, branch_id=cls.branch, batch_number="TEST-1949",
                                 expiry_date=clock_today() + timedelta(days=365),
                                 quantity=SALES + 20, initial_quantity=SALES + 20,
                                 purchase_price=1.0, selling_price=cls.med_price, status="active"))
            db.commit()
        finally:
            db.close()
        cls.invoices = []
        for _ in range(SALES):
            made = cls.c.post("/api/sales", headers=cls.h, json={
                "branch_id": cls.branch, "payment_method": "cash", "amount_paid": 100000,
                "items": [{"medicine_id": cls.med_id, "quantity": 1}]})
            assert made.status_code == 200, made.text
            cls.invoices.append(made.json()["invoice_number"])

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def history(self, **params):
        query = "&".join(f"{k}={v}" for k, v in params.items())
        return self.c.get(f"/api/sales?branch_id={self.branch}&{query}", headers=self.h)

    def numbers(self, **params):
        r = self.history(**params)
        self.assertEqual(200, r.status_code, r.text)
        return [row["invoice_number"] for row in r.json()]

    # --- the invoice number is what the customer is holding ------------------------------

    def test_a_search_finds_an_invoice_older_than_the_first_window(self):
        oldest = self.invoices[0]
        window = self.numbers(limit=40)
        self.assertEqual(40, len(window))
        self.assertNotIn(oldest, window, "the oldest invoice has to be outside the 40-row window for this to mean anything")
        self.assertEqual([oldest], self.numbers(limit=40, q=oldest))

    def test_a_partial_invoice_number_finds_it_too(self):
        # the cashier types the tail of the number off the paper, not the whole of it
        target = self.invoices[3]
        self.assertIn(target, self.numbers(limit=40, q=target[-5:]))

    def test_the_counter_says_how_many_matched(self):
        everything = self.history(limit=200)
        total = everything.headers.get("X-Total-Count")
        self.assertGreaterEqual(int(total), SALES)
        self.assertEqual(str(len(everything.json())), total, "the counter and the full page have to agree")
        found = self.history(limit=40, q=self.invoices[0])
        self.assertEqual("1", found.headers.get("X-Total-Count"),
                         "the counter counts the matches, not the whole history")
        self.assertEqual(40, len(self.numbers(limit=40)), "a filtered count must not shrink the page size")

    # --- the customer is the other thing the person at the counter knows ----------------

    def test_a_registered_customer_is_found_by_name_and_by_phone(self):
        customer = self.c.get("/api/customers?limit=5", headers=self.h).json()
        if not customer:
            self.skipTest("the demo seed has no customers")
        person = customer[0]
        made = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": self.branch, "payment_method": "cash", "amount_paid": 100000,
            "customer_id": person["id"], "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(200, made.status_code, made.text)
        invoice = made.json()["invoice_number"]
        name = (person.get("name_ar") or person.get("name_en") or "").strip()
        if name:
            self.assertIn(invoice, self.numbers(limit=40, q=name.split()[0]))
        phone = (person.get("phone") or "").strip()
        if phone:
            self.assertIn(invoice, self.numbers(limit=40, q=phone))

    # --- the date is what "yesterday's invoice" means ------------------------------------

    def test_a_late_night_invoice_stays_in_the_day_it_was_rung_up(self):
        """23:30 local is yesterday, not today: the stored time is the pharmacy's wall clock, and the filter has to
        agree with it. A UTC comparison would move this invoice two hours into the next day."""
        yesterday = clock_today() - timedelta(days=1)
        late = datetime.combine(yesterday, time(23, 30))
        db = SessionLocal()
        try:
            sale = Sale(branch_id=self.branch, invoice_number="INV-LATE-2330", cashier_id=1, subtotal=10,
                        discount_amount=0, tax_amount=0, total_amount=10, total_cost=5,
                        amount_paid=10, change_amount=0, payment_method="cash", status="completed",
                        created_at=late)
            db.add(sale)
            db.commit()
        finally:
            db.close()
        self.assertIn("INV-LATE-2330", self.numbers(limit=200, date_from=yesterday, date_to=yesterday))
        self.assertNotIn("INV-LATE-2330", self.numbers(limit=200, date_from=clock_today(), date_to=clock_today()),
                         "an invoice rung up at 23:30 belongs to yesterday")

    def test_the_date_filter_keeps_todays_invoices_and_drops_the_rest(self):
        today = clock_today()
        todays = self.numbers(limit=200, date_from=today, date_to=today)
        self.assertIn(self.invoices[-1], todays)
        long_ago = today - timedelta(days=30)
        self.assertNotIn(self.invoices[-1], self.numbers(limit=200, date_from=long_ago, date_to=long_ago))

    def test_a_backwards_date_range_is_refused_in_arabic(self):
        today = clock_today()
        r = self.history(date_from=today, date_to=today - timedelta(days=2))
        self.assertEqual(400, r.status_code, r.text)
        self.assertEqual("date_range_invalid", r.json().get("code"), r.json())

    # --- the box has to survive a cashier typing fast -----------------------------------

    def test_an_empty_search_is_no_filter_and_an_odd_one_is_not_a_500(self):
        plain = self.numbers(limit=40)
        for blank in ("", "%20%20"):
            self.assertEqual(plain, self.numbers(limit=40, q=blank), f"q={blank!r} is an empty box, not a filter")
        # `%` and `_` are characters the cashier typed, not wildcards: escaped, they match no invoice number here, and
        # the point is that the list does not collapse into "everything" or into a 500
        for odd in ("%25", "%5F", "%27%20OR%201%3D1", "%F0%9F%98%80"):
            r = self.history(limit=40, q=odd)
            self.assertEqual(200, r.status_code, f"q={odd} answered {r.status_code}: {r.text}")
            self.assertNotEqual(plain, [row["invoice_number"] for row in r.json()],
                                f"q={odd} was treated as a wildcard instead of as typed text")

    def test_the_newest_invoice_is_first(self):
        r = self.history(limit=200)
        rows = r.json()
        stamps = [row["created_at"] for row in rows]
        self.assertEqual(stamps, sorted(stamps, reverse=True), "the window is the top of the list, newest first")
        self.assertIn(self.invoices[-1], [row["invoice_number"] for row in rows[:5]])

    def test_paging_with_a_filter_walks_only_the_matches(self):
        target = self.invoices[0]
        self.assertEqual([], self.numbers(limit=40, q=target, offset=1),
                         "one match, one page: the second page is empty, not the rest of the history")


    # --- the barcode is the box in the pharmacist's hand --------------------------------

    def _two_medicines_no_invoice_has_yet(self):
        """Two medicines the invoices in this test have not sold yet, each with a batch this test opens itself, so a
        barcode search can only find the invoice this test makes."""
        from app.models import Medicine, MedicineBatch, SaleItem
        db = SessionLocal()
        try:
            sold = {row[0] for row in db.query(SaleItem.medicine_id).distinct()}
            picks = [m.id for m in db.query(Medicine).order_by(Medicine.id).all() if m.id not in sold][:2]
            self.assertEqual(2, len(picks), "the seed has fewer than two medicines no invoice has sold")
            for n, med_id in enumerate(picks):
                db.add(MedicineBatch(medicine_id=med_id, branch_id=self.branch, batch_number=f"TEST-1949-B{n}",
                                     expiry_date=clock_today() + timedelta(days=365),
                                     quantity=10, initial_quantity=10, purchase_price=1.0,
                                     selling_price=None, status="active"))
            db.commit()
            return picks
        finally:
            db.close()

    def _barcode_the_two(self, first, second, base):
        """Give the pair barcodes that share `base`, so a search on the base reaches both lines and a search on one of
        them reaches one. Each test uses its own base: barcodes are unique across medicines."""
        from app.models import Medicine
        db = SessionLocal()
        try:
            db.get(Medicine, first).barcode = f"{base}1"
            db.get(Medicine, second).barcode = f"{base}2"
            db.commit()
        finally:
            db.close()

    def _sale_of_both(self, first, second):
        made = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": self.branch, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": first, "quantity": 1}, {"medicine_id": second, "quantity": 1}]})
        self.assertEqual(200, made.status_code, made.text)
        return made.json()["invoice_number"]

    def test_a_barcode_finds_the_invoice_that_holds_it(self):
        first, second = self._two_medicines_no_invoice_has_yet()
        self._barcode_the_two(first, second, "900000000000")
        invoice = self._sale_of_both(first, second)
        # the scanner types the barcode of one box on the invoice, not the invoice number
        found = self.history(limit=40, q="9000000000001")
        self.assertEqual(200, found.status_code, found.text)
        self.assertEqual([invoice], [row["invoice_number"] for row in found.json()])
        self.assertEqual("1", found.headers.get("X-Total-Count"),
                         "one matching invoice must count once, not once per matching line")

    def test_a_sale_with_two_matching_lines_is_one_row_and_counts_once(self):
        """A barcode search reaches through the sale's lines. A sale holding two medicines whose barcodes match the
        same term would come back twice without the distinct: the pharmacist would read one invoice as two."""
        first, second = self._two_medicines_no_invoice_has_yet()
        self._barcode_the_two(first, second, "900000000001")
        invoice = self._sale_of_both(first, second)
        # "900000000001" is a prefix of both of this pair's barcodes, so both lines of this one invoice match
        shared = self.history(limit=40, q="900000000001")
        self.assertEqual(200, shared.status_code, shared.text)
        rows = [row["invoice_number"] for row in shared.json()]
        self.assertEqual(1, rows.count(invoice), f"the invoice appears {rows.count(invoice)} times in {rows}")
        self.assertEqual(str(len(set(rows))), shared.headers.get("X-Total-Count"),
                         "the counter must count the same distinct rows the page lists")


if __name__ == "__main__":
    unittest.main()

"""The insurance company statement as paper: the pharmacy's identity, the period the user chose, the claims and the
settlements of that period, and a balance that adds up on its own.

QC's baseline (on 1c625ae5): an 80% invoice of 34.77 puts 27.82 on the company, and a 20.00 cash settlement leaves
7.82 owed. The screen answers two different questions on a dated statement - `claimed - reversed - settled` is what
moved inside the window, `outstanding` is what the claims raised inside it still owe - so the paper rebuilds the
balance as of the period's end from the rows that moved it and prints opening + claims - returns - settlements =
closing. Every figure here is hand-computed from the shelf price, not read back from the answer.
"""
import os
import re
from types import SimpleNamespace
import sys
import tempfile
import unittest
from datetime import datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ins_doc_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'doc.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.guards import export_guard  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, ClaimSettlement, Medicine, SaleClaim, SaleReturn, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos import insurance_document  # noqa: E402
from app.shared.pdf import pharmacy_identity, shape_ar  # noqa: E402
from app.shared.services import get_settings_dict  # noqa: E402
from support import login_headers  # noqa: E402

TWOPLACES = Decimal("0.01")


def money(value) -> Decimal:
    return Decimal(str(value)).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def pct_share(price: Decimal, pct: int) -> Decimal:
    """The company's part of an invoice, worked out here the way the sale works it out: half up to the piaster."""
    return (price * Decimal(pct) / Decimal(100)).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


class InsuranceStatementDocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            cls.med_id, cls.med_price = med.id, money(med.selling_price)
            db.add(User(username="docassist", full_name_en="A", full_name_ar="أ", password_hash=hash_password("pw12345678"),
                        role="assistant", branch_id=1, is_active=True))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "assist": ("docassist", "pw12345678")})
        assert cls.c.post("/api/shifts/open", headers=cls.h["admin"], json={"branch_id": 1, "opening_cash": 100}).status_code == 200
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # --- builders -------------------------------------------------------------------------------------------
    def mk(self, pct=80):
        type(self).n += 1
        co = self.c.post("/api/insurance/companies", headers=self.h["admin"],
                         json={"name_en": f"DocCo{self.n}", "name_ar": f"شركة {self.n}", "default_coverage_pct": 0})
        self.assertEqual(co.status_code, 200, co.text)
        cu = self.c.post("/api/customers", headers=self.h["admin"],
                         json={"name_en": f"DocCust{self.n}", "name_ar": f"عميل {self.n}", "phone": f"0120002{self.n:04d}",
                               "address": "12 Nile Street"})
        self.assertEqual(cu.status_code, 200, cu.text)
        pol = self.c.post(f"/api/customers/{cu.json()['id']}/policies", headers=self.h["admin"],
                          json={"company_id": co.json()["id"], "member_no": f"M{self.n}", "coverage_pct": pct})
        self.assertEqual(pol.status_code, 200, pol.text)
        return co.json()["id"], cu.json()["id"], pol.json()["id"]

    def sell(self, cust, pol):
        r = self.c.post("/api/sales", headers=self.h["admin"], json={
            "branch_id": 1, "customer_id": cust, "payment_method": "cash", "amount_paid": 100000, "insurance_policy_id": pol,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def settle(self, co, amount):
        r = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.h["admin"], json={"amount": amount})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def sale_row(self, sale_id):
        data = self.c.get("/api/sales", headers=self.h["admin"]).json()
        return next(x for x in (data if isinstance(data, list) else data["items"]) if x["id"] == sale_id)

    def paper(self, co, date_from=None, date_to=None):
        db = SessionLocal()
        try:
            admin = db.query(User).filter(User.username == "admin").first()
            return insurance_document.statement_paper(db, co, date_from, date_to, admin)
        finally:
            db.close()

    def backdate(self, model, row_id, days):
        """Move a row's date: a settlement or a return made in an older period."""
        db = SessionLocal()
        try:
            row = db.get(model, row_id)
            row.created_at = datetime.combine(clock.today() - timedelta(days=days), time.min)
            db.commit()
        finally:
            db.close()

    def backdate_claim(self, sale_id, days):
        db = SessionLocal()
        try:
            claim = db.query(SaleClaim).filter(SaleClaim.sale_id == sale_id).first()
            claim.created_at = datetime.combine(clock.today() - timedelta(days=days), time.min)
            db.commit()
        finally:
            db.close()

    # --- the download itself --------------------------------------------------------------------------------
    def test_the_statement_downloads_as_a_pdf(self):
        co, _cu, _pol = self.mk()
        r = self.c.get(f"/api/insurance/companies/{co}/statement.pdf", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text[:300])
        self.assertEqual(r.headers["content-type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"), r.content[:8])
        self.assertIn("attachment", r.headers["content-disposition"])
        self.assertIn(f"insurance-{co}-statement.pdf", r.headers["content-disposition"])

    def test_a_cashier_cannot_download_the_company_statement(self):
        co, _cu, _pol = self.mk()
        r = self.c.get(f"/api/insurance/companies/{co}/statement.pdf", headers=self.h["assist"])
        self.assertEqual(403, r.status_code, r.text[:200])

    def test_an_unknown_company_is_not_found(self):
        r = self.c.get("/api/insurance/companies/999999/statement.pdf", headers=self.h["admin"])
        self.assertEqual(404, r.status_code, r.text[:200])

    def test_the_pdf_takes_the_shared_export_guard(self):
        co, _cu, _pol = self.mk()
        export_guard.reset()
        for i in range(export_guard.burst):
            r = self.c.get(f"/api/insurance/companies/{co}/statement.pdf", headers=self.h["admin"])
            self.assertEqual(200, r.status_code, f"export #{i + 1} within the burst must pass: {r.text[:120]}")
        over = self.c.get(f"/api/insurance/companies/{co}/statement.pdf", headers=self.h["admin"])
        self.assertEqual(429, over.status_code, "the company statement PDF is not rate limited like the other exports")
        export_guard.reset()

    # --- the period -----------------------------------------------------------------------------------------
    def test_the_period_the_user_chose_is_the_period_printed(self):
        co, _cu, _pol = self.mk()
        today = clock.today()
        start = today - timedelta(days=30)
        data = self.paper(co, start.isoformat(), today.isoformat())
        self.assertEqual(start.isoformat(), data["from"])
        self.assertEqual(today.isoformat(), data["to"])
        self.assertFalse(data["defaulted_period"])
        label = insurance_document.period_label(data, "ar")
        for expected in (insurance_document.document_date(start, "ar"), insurance_document.document_date(today, "ar")):
            self.assertIn(expected, label)
        self.assertNotIn("الشهر الحالي", label, "a period the user chose is not labelled as the current month")

    def test_without_a_period_the_document_covers_the_current_month_and_says_so(self):
        """QC reads the paper, not the screen: an unbounded statement prints no dates at all, and "null" is worse."""
        co, _cu, _pol = self.mk()
        today = clock.today()
        data = self.paper(co)
        self.assertTrue(data["defaulted_period"])
        self.assertEqual(today.replace(day=1).isoformat(), data["from"])
        self.assertEqual(today.replace(day=1).isoformat()[:7], data["to"][:7])
        self.assertIn("الشهر الحالي", insurance_document.period_label(data, "ar"))
        self.assertIn("current month", insurance_document.period_label(data, "en"))
        for lang in ("ar", "en"):
            label = insurance_document.period_label(data, lang)
            self.assertNotIn("null", label.lower())
            self.assertNotIn("none", label.lower())
            self.assertNotIn("  -  ", label)

    def test_a_reversed_period_is_refused_like_the_screen_refuses_it(self):
        co, _cu, _pol = self.mk()
        today = clock.today()
        r = self.c.get(f"/api/insurance/companies/{co}/statement.pdf", headers=self.h["admin"],
                       params={"from": today.isoformat(), "to": (today - timedelta(days=5)).isoformat()})
        self.assertEqual(400, r.status_code, r.text[:200])

    # --- the money ------------------------------------------------------------------------------------------
    def test_the_balance_ties_to_the_piaster(self):
        """QC's baseline: 34.77 at 80% is 27.82 on the company, and a 20.00 settlement leaves 7.82 owed."""
        co, cu, pol = self.mk(pct=80)
        sale = self.sell(cu, pol)
        share = pct_share(self.med_price, 80)
        self.assertEqual(self.med_price, money(sale["total_amount"]), "the invoice carries the shelf price")
        self.assertEqual(share, money(sale["insurance"]["company_share"]))
        self.settle(co, 20.00)

        today = clock.today()
        data = self.paper(co, today.replace(day=1).isoformat(), today.isoformat())
        t = data["totals"]
        self.assertEqual(Decimal("0.00"), t["opening"])
        self.assertEqual(share, t["claimed"])
        self.assertEqual(Decimal("0.00"), t["reversed"])
        self.assertEqual(Decimal("20.00"), t["settled"])
        self.assertEqual(share - Decimal("20.00"), t["closing"])
        self.assertEqual(t["closing"], t["opening"] + t["claimed"] - t["reversed"] - t["settled"])

        rows = insurance_document.balance_rows(data, "ar")
        self.assertEqual(t["closing"], rows[-1][1])
        self.assertEqual(insurance_document.document_money(share - Decimal("20.00"), "ar"),
                         insurance_document.document_money(t["closing"], "ar"))

    def test_a_settlement_before_the_period_is_in_the_opening_not_in_the_period(self):
        """Money the company paid last month is not this month's money, and the balance still has to come out right."""
        co, cu, pol = self.mk(pct=80)
        sale = self.sell(cu, pol)
        share = pct_share(self.med_price, 80)
        st = self.settle(co, 10.00)
        self.backdate_claim(sale["id"], 60)
        self.backdate(ClaimSettlement, st["id"], 40)

        today = clock.today()
        data = self.paper(co, (today - timedelta(days=30)).isoformat(), today.isoformat())
        t = data["totals"]
        self.assertEqual(Decimal("0.00"), t["claimed"], "the claim was raised before the period")
        self.assertEqual(Decimal("0.00"), t["settled"], "the settlement was received before the period")
        self.assertEqual(share - Decimal("10.00"), t["opening"])
        self.assertEqual(share - Decimal("10.00"), t["closing"])
        self.assertEqual(t["closing"], t["opening"] + t["claimed"] - t["reversed"] - t["settled"])

    def test_a_return_lands_in_the_period_it_was_made_in(self):
        """A claim reversed by a return is dated by the return, not by the invoice it came from."""
        co, cu, pol = self.mk(pct=100)
        sale = self.sell(cu, pol)
        share = pct_share(self.med_price, 100)
        self.backdate_claim(sale["id"], 60)
        item = self.sale_row(sale["id"])["items"][0]
        ret = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h["admin"],
                          json={"items": [{"sale_item_id": item["id"], "quantity": 1}], "reason": "returned"})
        self.assertEqual(200, ret.status_code, ret.text)
        self.backdate(SaleReturn, ret.json()["id"], 40)

        today = clock.today()
        data = self.paper(co, (today - timedelta(days=45)).isoformat(), (today - timedelta(days=35)).isoformat())
        t = data["totals"]
        self.assertEqual(share, t["opening"], "before the return the company owed the whole claim")
        self.assertEqual(share, t["reversed"], "the reversal happened inside this period")
        self.assertEqual(Decimal("0.00"), t["closing"])
        self.assertEqual(t["closing"], t["opening"] + t["claimed"] - t["reversed"] - t["settled"])

    def test_the_claims_table_carries_the_invoice_and_what_is_left_of_it(self):
        co, cu, pol = self.mk(pct=80)
        sale = self.sell(cu, pol)
        share = pct_share(self.med_price, 80)
        self.settle(co, 5.00)
        today = clock.today()
        data = self.paper(co, today.replace(day=1).isoformat(), today.isoformat())
        rows = insurance_document.claims_rows(data, "ar")
        line = next(r for r in rows if r[0] == sale["invoice_number"])
        self.assertEqual(insurance_document.document_money(self.med_price, "ar"), line[4])
        self.assertEqual(insurance_document.document_money(share, "ar"), line[6])
        self.assertEqual(insurance_document.document_money(Decimal("5.00"), "ar"), line[8])
        self.assertEqual(insurance_document.document_money(share - Decimal("5.00"), "ar"), line[9])
        source = next(ln for ln in data["lines"] if ln["invoice_number"] == sale["invoice_number"])
        self.assertTrue(source["customer_ar"], "the Arabic paper has the customer's Arabic name")
        self.assertEqual(source["customer_ar"], line[2], "the Arabic paper names the customer in Arabic")

    def test_the_settlements_table_shows_which_invoice_was_paid(self):
        co, cu, pol = self.mk(pct=80)
        sale = self.sell(cu, pol)
        share = pct_share(self.med_price, 80)
        self.settle(co, float(share))
        today = clock.today()
        data = self.paper(co, today.replace(day=1).isoformat(), today.isoformat())
        rows = insurance_document.settlements_rows(data, "ar")
        self.assertEqual(1, len(rows))
        self.assertIn(sale["invoice_number"], rows[0][4])
        self.assertEqual(insurance_document.document_money(share, "ar"), rows[0][3])

    # --- the identity and the signature ---------------------------------------------------------------------
    def test_the_paper_states_who_issued_it(self):
        """A company cannot file a statement that does not say which pharmacy issued it."""
        db = SessionLocal()
        try:
            settings = get_settings_dict(db)
        finally:
            db.close()
        rows = pharmacy_identity(settings, None, "ar")
        self.assertTrue(rows, "the identity block is empty")
        self.assertEqual("البائع", rows[0][0])
        self.assertEqual(settings.get("pharmacy_name_ar") or settings.get("pharmacy_name_en"), rows[0][1])

    def test_every_number_in_the_identity_block_says_what_it_is(self):
        """Two phone numbers with one label read as a phone and a stray figure: every value the block prints arrives
        with the label that says what it is, and the phone is one labelled line."""
        db = SessionLocal()
        try:
            settings = get_settings_dict(db)
            branch = db.query(Branch).filter(Branch.is_main == True).first()  # noqa: E712
        finally:
            db.close()
        rows = pharmacy_identity(settings, branch, "ar")
        for label, value in rows:
            self.assertTrue(str(label).strip(), f"a value with no label says nothing: {value!r}")
            self.assertTrue(str(value).strip(), f"a label with no value prints an empty field: {label!r}")
        phones = [value for label, value in rows if "تليفون" in label]
        self.assertTrue(phones, f"the phone is not labelled: {rows}")
        self.assertTrue([1 for label, _ in rows if "الضريبي" in label], f"the tax number is not labelled: {rows}")

    def test_the_branch_phone_keeps_its_plus_on_the_drawn_line(self):
        """The identity line the document draws, through the one shaper every Arabic line passes.

        A leading + is a neutral: an RTL paragraph moves it to the far end of the run, so the branch phone printed
        "20 2 2274 8810+" - a number that reads as a plus suffix. The order is fixed in `shape_ar`, so this pins the
        document's own line against it and not against a second local workaround."""
        db = SessionLocal()
        try:
            settings = dict(get_settings_dict(db))
        finally:
            db.close()
        settings["phone"] = ""  # the branch's own line is the one under test, not the pharmacy's fallback
        branch = SimpleNamespace(id=7, phone="+20 2 2274 8810", eta_branch_code="")
        rows = pharmacy_identity(settings, branch, "ar")
        lines = [f"{label}: {value}" for label, value in rows if "تليفون" in label]
        self.assertTrue(lines, "the branch phone is not on the paper")
        self.assertIn("+20 2 2274 8810", lines[0])
        shaped = shape_ar(lines[0])
        self.assertIn("+20", shaped, f"the phone's plus moved off the number: {shaped}")


if __name__ == "__main__":
    unittest.main()

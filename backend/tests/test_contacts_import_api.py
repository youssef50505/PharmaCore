"""Customers / suppliers migration import through the API: preview writes nothing, apply creates only, dup-skip."""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ctimp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ctimp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import CatalogImportRun, Customer, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402

CUSTOMERS_CSV = "name_en,name_ar,phone,email,address\n"
SUPPLIERS_CSV = "name_en,name_ar,contact_person,phone,tax_id,payment_terms\n"


class ContactsImportApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)
        for k in ("admin", "cashier", "pharmacist"):
            sec.clear_failed_logins(f"login:{k}")
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"),
                                      "pharmacist": ("pharmacist", "pharma123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        from app.core.guards import export_guard
        export_guard.reset()

    def post(self, step, data, kind="customers", who="admin", filename="contacts.csv", **form):
        return self.c.post(f"/api/contacts/import/{kind}/{step}", files={"file": (filename, data, "text/csv")},
                           data=form, headers=self.h[who])

    def preview(self, data, **kw):
        r = self.post("preview", data, **kw)
        assert r.status_code == 200, r.text
        return r.json()

    def apply(self, data, sha=None, **kw):
        if sha is None:
            sha = self.preview(data, **kw)["file_sha256"]
        return self.post("apply", data, expected_sha256=sha, **kw)

    def customers(self):
        with SessionLocal() as db:
            return db.query(Customer).all()

    def suppliers(self):
        with SessionLocal() as db:
            return db.query(Supplier).all()

    def test_template_downloads_utf8_bom_csv(self):
        r = self.c.get("/api/contacts/import/template/customers", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"\xef\xbb\xbf"))
        self.assertIn("phone", r.text)
        r2 = self.c.get("/api/contacts/import/template/suppliers", headers=self.h["admin"])
        self.assertIn("tax_id", r2.text)

    def test_preview_writes_nothing(self):
        before = len(self.customers())
        rep = self.preview(CUSTOMERS_CSV + "Mona Ali,منى علي,01055500011,mona@x.com,Cairo\n")
        self.assertEqual(rep["counts"]["create"], 1)
        self.assertEqual(len(self.customers()), before)

    def test_apply_creates_customer_and_records_run(self):
        runs_before = SessionLocal().query(CatalogImportRun).filter(CatalogImportRun.kind == "customers").count()
        r = self.apply(CUSTOMERS_CSV + "Sara Adel,سارة عادل,01055500022,sara@x.com,Ismailia\n", source_label="old system")
        self.assertEqual(r.status_code, 200, r.text)
        rep = r.json()
        self.assertEqual(rep["counts"]["create"], 1)
        self.assertIsNotNone(rep["run_id"])
        c = [c for c in self.customers() if c.phone == "01055500022"]
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0].name_en, "Sara Adel")
        self.assertEqual(c[0].name_ar, "سارة عادل")
        with SessionLocal() as db:
            run = db.query(CatalogImportRun).filter(CatalogImportRun.kind == "customers").order_by(CatalogImportRun.id.desc()).first()
            self.assertEqual(run.created_count, 1)
            self.assertIn("created_ids", run.summary)

    def test_row_without_phone_is_a_bilingual_error(self):
        rep = self.preview(CUSTOMERS_CSV + "No Phone,بدون تليفون,,x@x.com,Cairo\n")
        self.assertEqual(rep["counts"]["error"], 1)
        item = [i for i in rep["items"] if i["action"] == "error"][0]
        self.assertIn("phone", item["message_en"])
        self.assertTrue(item["message_ar"])

    def test_duplicate_phone_is_skipped_not_merged(self):
        self.apply(CUSTOMERS_CSV + "First Name,اول اسم,01055500033,a@x.com,Addr1\n")
        rep = self.preview(CUSTOMERS_CSV + "Different Name,اسم مختلف,01055500033,b@x.com,Addr2\n")
        self.assertEqual(rep["counts"]["existing"], 1)
        self.assertEqual(rep["counts"]["create"], 0)
        r = self.apply(CUSTOMERS_CSV + "Different Name,اسم مختلف,01055500033,b@x.com,Addr2\n")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["detail"]["code"], "nothing_to_apply")
        c = [c for c in self.customers() if c.phone == "01055500033"]
        self.assertEqual(c[0].name_en, "First Name")  # untouched, not merged

    def test_arabic_indic_digits_phone_is_normalized(self):
        r = self.apply(CUSTOMERS_CSV + "Digits Test,ارقام,٠١٠٥٥٥٠٠٠٤٤,d@x.com,Cairo\n")
        self.assertEqual(r.status_code, 200, r.text)
        c = [c for c in self.customers() if c.name_en == "Digits Test"]
        self.assertEqual(c[0].phone, "01055500044")

    def test_arabic_headers(self):
        data = "الاسم بالعربي,الاسم الانجليزي,رقم الموبايل\nخالد حسن,Khaled Hassan,01055500055\n"
        rep = self.preview(data)
        self.assertEqual(rep["counts"]["create"], 1)

    def test_missing_name_is_filled_from_the_other_language(self):
        r = self.apply(CUSTOMERS_CSV + ",عربي فقط,01055500066,,Cairo\n")
        self.assertEqual(r.status_code, 200, r.text)
        c = [c for c in self.customers() if c.phone == "01055500066"]
        self.assertEqual(c[0].name_en, "عربي فقط")

    def test_apply_refuses_a_file_that_is_not_the_one_previewed(self):
        sha = self.preview(CUSTOMERS_CSV + "A,أ,01055500077,,\n")["file_sha256"]
        r = self.post("apply", CUSTOMERS_CSV + "B,ب,01055500088,,\n", expected_sha256=sha)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["detail"]["code"], "file_changed")

    def test_supplier_import_and_name_dedupe(self):
        r = self.apply(SUPPLIERS_CSV + "El Nile Pharma,النيل للادوية,Mr Samy,01233344455,TAX-99,Net 60\n", kind="suppliers")
        self.assertEqual(r.status_code, 200, r.text)
        rep = self.preview(SUPPLIERS_CSV + "  el nile pharma  ,نيل تانية,,,,\n", kind="suppliers")
        self.assertEqual(rep["counts"]["existing"], 1)
        s = [s for s in self.suppliers() if s.phone == "01233344455"]
        self.assertEqual(s[0].payment_terms, "Net 60")

    def test_cp1256_csv_is_read(self):
        data = CUSTOMERS_CSV + "CP Test,اختبار ويندوز,01055500099,,\n"
        r = self.apply(data.encode("cp1256"), filename="old_windows.csv")
        self.assertEqual(r.status_code, 200, r.text)

    def test_xlsx_is_read(self):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.append(["name_en", "name_ar", "phone"])
        ws.append(["Xlsx Person", "شخص اكسل", "01055500111"])
        buf = io.BytesIO()
        wb.save(buf)
        r = self.apply(buf.getvalue(), filename="book.xlsx")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len([c for c in self.customers() if c.phone == "01055500111"]), 1)

    def test_unknown_kind_404_and_cashier_forbidden(self):
        r = self.post("preview", CUSTOMERS_CSV + "A,أ,1,,\n", kind="vendors")
        self.assertEqual(r.status_code, 404)
        r = self.post("preview", CUSTOMERS_CSV + "A,أ,1,,\n", who="cashier")
        self.assertEqual(r.status_code, 403)

    def test_runs_listed(self):
        self.apply(CUSTOMERS_CSV + "Run Listed,تشغيل,01055500122,,\n")
        r = self.c.get("/api/contacts/import/runs?kind=customers", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        self.assertTrue(any(x["filename"] == "contacts.csv" for x in r.json()))

    def test_empty_file_400(self):
        r = self.post("preview", b"")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["detail"]["code"], "empty_file")


if __name__ == "__main__":
    unittest.main()

"""Catalog import and price-list update through the API: preview writes nothing, apply is all-or-nothing and audited."""
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_catimp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'catimp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch, CatalogImportRun, Medicine, MedicineBatch, MedicinePriceHistory  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402

SAMPLES = Path(__file__).resolve().parent.parent / "scripts" / "sample_data"
HD = "barcode,name_en,name_ar,official_price,selling_price\n"


def gtin13(n: int) -> str:
    body = "622" + str(n).zfill(9)
    return body + str((10 - sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(reversed(body))) % 10) % 10)


class CatalogImportApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls._empty_catalog()
        cls.c = TestClient(app, raise_server_exceptions=False)
        for k in ("admin", "cashier", "pharmacist"):
            sec.clear_failed_logins(f"login:{k}")
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"), "pharmacist": ("pharmacist", "pharma123")})

    @staticmethod
    def _empty_catalog():
        """The seed brings demo medicines with stock and sales; these tests need a catalog that starts empty."""
        tables = [t.name for t in Base.metadata.sorted_tables if "medicine_id" in t.c]
        if engine.dialect.name == "postgresql":
            with engine.begin() as conn:  # CASCADE follows the foreign keys, so the delete order does not matter
                conn.exec_driver_sql("TRUNCATE TABLE medicines RESTART IDENTITY CASCADE")
            return
        raw = engine.raw_connection()
        try:
            raw.execute("PRAGMA foreign_keys=OFF")
            for name in tables:
                raw.execute(f'DELETE FROM "{name}"')
            raw.execute("DELETE FROM medicines")
            raw.commit()
            raw.execute("PRAGMA foreign_keys=ON")
        finally:
            raw.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        from app.core.guards import export_guard
        export_guard.reset()
        self._empty_catalog()
        db = SessionLocal()
        try:
            db.query(CatalogImportRun).delete()
            db.query(AuditLog).filter(AuditLog.action.in_(("CATALOG_IMPORTED", "PRICE_LIST_APPLIED"))).delete()
            db.commit()
        finally:
            db.close()

    # -- helpers
    def post(self, step, data, kind="catalog", filename="f.csv", who="admin", **form):
        if isinstance(data, str):
            data = data.encode("utf-8-sig")
        return self.c.post(f"/api/catalog/import/{kind}/{step}", files={"file": (filename, data, "text/csv")}, data=form, headers=self.h[who])

    def test_rows_that_arrive_one_by_one_are_counted_and_named(self):
        data = (HD + gtin13(9911) + ",PKG-ONE,دواء,10,12\n").encode()
        rep = self.preview(data)
        self.assertEqual(rep["counts"], {"create": 1})
        self.assertEqual(rep["packaging_unconfirmed"], 1,
                         "the file had no packaging columns, so 1x1 is a guess the pharmacist has to confirm")

    def test_a_file_that_states_the_packaging_is_not_counted(self):
        data = ("barcode,name_en,name_ar,official_price,selling_price,strips_per_box,tablets_per_strip\n"
                + gtin13(9912) + ",PKG-TWO,دواء,10,12,2,10\n").encode()
        rep = self.preview(data)
        self.assertEqual(rep["counts"], {"create": 1})
        self.assertEqual(rep["packaging_unconfirmed"], 0, "the file said 2 x 10, so nobody has to confirm anything")

    def preview(self, data, **kw):
        r = self.post("preview", data, **kw)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def apply(self, data, sha=None, **kw):
        if sha is None:
            sha = self.preview(data, **{k: v for k, v in kw.items() if k in ("kind", "overwrite", "allow_large_price_changes", "generate_missing_barcodes")})["file_sha256"]
        return self.post("apply", data, expected_sha256=sha, **kw)

    def med(self, barcode):
        db = SessionLocal()
        try:
            m = db.query(Medicine).filter(Medicine.barcode == barcode).first()
            if m:
                db.expunge(m)
            return m
        finally:
            db.close()

    def count(self, model):
        db = SessionLocal()
        try:
            return db.query(model).count()
        finally:
            db.close()

    # -- tests
    def test_preview_writes_nothing(self):
        rep = self.preview(HD + "AAA111,Panadol,بانادول,10,10\n")
        self.assertEqual(rep["counts"], {"create": 1})
        self.assertEqual(self.count(Medicine), 0)
        self.assertEqual(self.count(CatalogImportRun), 0)

    def test_apply_creates_with_prices_history_run_and_audit(self):
        r = self.apply(HD + f"{gtin13(1)},Panadol,بانادول,36.50,40\n")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["stats"]["created"], 1)
        m = self.med(gtin13(1))
        self.assertEqual((m.official_price, m.selling_price, m.gtin), (36.5, 36.5, gtin13(1).zfill(14)))  # 40 capped to the official price
        db = SessionLocal()
        try:
            run = db.query(CatalogImportRun).one()
            self.assertEqual((run.kind, run.created_count, run.username), ("catalog", 1, "admin"))
            self.assertEqual(len(run.file_sha256), 64)
            h = db.query(MedicinePriceHistory).filter(MedicinePriceHistory.medicine_id == m.id).all()
            self.assertEqual([(x.field, x.old_value, x.new_value, x.run_id) for x in h], [("official_price", None, 36.5, run.id)])
            audit = db.query(AuditLog).filter(AuditLog.action == "CATALOG_IMPORTED", AuditLog.entity_id == str(run.id)).one()
            self.assertIn("1 created", audit.details)
        finally:
            db.close()

    def test_medicine_list_and_detail_carry_official_price(self):
        self.assertEqual(self.apply(HD + "AAA111,Panadol,بانادول,36.50,36.50\nBBB222,Brufen,بروفين,,20\n").status_code, 200)
        rows = {m["barcode"]: m for m in self.c.get("/api/medicines", headers=self.h["admin"]).json()}
        self.assertEqual(rows["AAA111"]["official_price"], 36.5)
        self.assertIsNone(rows["BBB222"]["official_price"])  # never loaded: the screen shows a dash
        one = self.c.get("/api/medicines/barcode/AAA111", headers=self.h["cashier"]).json()
        self.assertEqual(one["official_price"], 36.5)  # public price: the cashier sees it, cost stays hidden
        self.assertNotIn("purchase_price", one)

    def test_applying_the_same_file_again_changes_nothing(self):
        data = HD + "AAA111,Panadol,بانادول,10,10\nBBB222,Brufen,بروفين,20,20\n"
        self.assertEqual(self.apply(data).status_code, 200)
        r = self.apply(data)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["detail"]["code"], "nothing_to_apply")
        self.assertEqual(self.count(Medicine), 2)
        self.assertEqual(self.count(CatalogImportRun), 1)

    def test_apply_refuses_a_file_that_is_not_the_one_previewed(self):
        data = HD + "AAA111,Panadol,بانادول,10,10\n"
        sha = self.preview(data)["file_sha256"]
        r = self.post("apply", data + "BBB222,Other,اخر,5,5\n", expected_sha256=sha)
        self.assertEqual((r.status_code, r.json()["detail"]["code"]), (409, "file_changed"))
        self.assertEqual(self.count(Medicine), 0)

    def test_problem_rows_are_reported_and_the_good_rows_are_applied(self):
        data = HD + "AAA111,Good,جيد,10,10\nBBB222,,,5,5\nCCC333,Bad Price,سيء,abc,1\n"
        rep = self.preview(data)
        self.assertEqual(rep["counts"], {"create": 1, "error": 2})
        self.assertEqual([i["action"] for i in rep["items"]][:2], ["error", "error"])  # problems come first
        self.assertEqual(rep["items"][0]["lines"], [3])
        r = self.apply(data)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNotNone(self.med("AAA111"))
        self.assertIsNone(self.med("BBB222"))
        run = self.c.get(f"/api/catalog/import/runs/{r.json()['run_id']}", headers=self.h["admin"]).json()
        self.assertEqual((run["created"], run["skipped"], run["summary"]["skipped_total"]), (1, 2, 2))

    def test_update_fills_blanks_keeps_local_prices_and_overwrite_changes_them(self):
        self.assertEqual(self.apply(HD + "AAA111,Panadol,بانادول,10,10\n").status_code, 200)
        db = SessionLocal()
        try:
            m = db.query(Medicine).filter(Medicine.barcode == "AAA111").one()
            m.purchase_price, m.min_stock, m.manufacturer = 7.0, 33, ""
            db.commit()
        finally:
            db.close()
        data = "barcode,name_en,manufacturer,purchase_price,min_stock\nAAA111,Panadol,GSK,9,50\n"
        self.assertEqual(self.apply(data).status_code, 200)
        m = self.med("AAA111")
        self.assertEqual((m.manufacturer, m.purchase_price, m.min_stock), ("GSK", 7.0, 33))
        self.assertEqual(self.apply(data, overwrite="true").status_code, 200)
        m = self.med("AAA111")
        self.assertEqual((m.purchase_price, m.min_stock), (9.0, 50))

    def test_gtin_added_by_a_later_file_to_a_medicine_matched_by_barcode(self):
        self.assertEqual(self.apply(HD + "INT-1,Local Syrup,شراب,10,10\n").status_code, 200)
        data = f"barcode,gtin,name_en\nINT-1,{gtin13(5)},Local Syrup\n"
        self.assertEqual(self.apply(data).status_code, 200)
        self.assertEqual(self.med("INT-1").gtin, gtin13(5).zfill(14))
        self.assertEqual(self.count(Medicine), 1)

    def test_conflicts_are_never_written(self):
        self.assertEqual(self.apply(HD + "AAA111,Panadol,بانادول,10,10\nBBB222,Brufen,بروفين,20,20\n").status_code, 200)
        db = SessionLocal()
        try:
            db.query(Medicine).filter(Medicine.barcode == "BBB222").one().egs_tax_code = "EG-100001-X1"
            db.commit()
        finally:
            db.close()
        data = "barcode,egs_code,name_en,official_price\nAAA111,EG-100001-X1,Panadol,15\n"
        rep = self.preview(data)
        self.assertEqual(rep["counts"], {"conflict": 1})
        self.assertIn("different medicines", rep["items"][0]["reason"])
        self.assertEqual(self.post("apply", data, expected_sha256=rep["file_sha256"]).status_code, 409)
        self.assertEqual(self.med("AAA111").official_price, 10.0)

    def test_roles_cashier_cannot_import_pharmacist_can(self):
        r = self.post("preview", HD + "A1B2C3,A,ا,1,1\n", who="cashier")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.post("preview", HD + "A1B2C3,A,ا,1,1\n", who="pharmacist").status_code, 200)
        self.assertEqual(self.c.get("/api/catalog/import/runs", headers=self.h["cashier"]).status_code, 403)

    def test_unreadable_files_are_clear_400s(self):
        for data, name, code in ((b"", "x.csv", "empty_file"), (b"hello\n", "x.csv", "no_header"), (b"barcode,name_en\n1,a\n", "x.xls", "old_excel")):
            r = self.post("preview", data, filename=name)
            self.assertEqual(r.status_code, 400, (name, r.text))
            self.assertEqual(r.json()["detail"]["code"], code)
        self.assertEqual(self.post("preview", HD, kind="nope").status_code, 404)

    def test_oversize_upload_is_413(self):
        big = HD.encode() + b"#" * (10 * 1024 * 1024 + 10)
        self.assertEqual(self.post("preview", big).status_code, 413)

    def test_xlsx_upload_works(self):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.append(["الباركود", "الاسم العربي", "الاسم الانجليزي", "سعر الجمهور", "الشكل الدوائي"])
        ws.append([int(gtin13(8)), "بانادول", "Panadol", 36.5, "قرص"])
        buf = io.BytesIO()
        wb.save(buf)
        r = self.apply(buf.getvalue(), filename="list.xlsx")
        self.assertEqual(r.status_code, 200, r.text)
        m = self.med(gtin13(8))
        self.assertEqual((m.name_ar, m.name_en, m.dosage_form, m.official_price), ("بانادول", "Panadol", "Tablet", 36.5))

    def test_sample_catalog_imports_cleanly_and_a_second_run_is_a_no_op(self):
        data = (SAMPLES / "egypt_catalog_sample.csv").read_bytes()
        r = self.apply(data)
        self.assertEqual(r.status_code, 200, r.text)
        n = r.json()["stats"]["created"]
        self.assertGreaterEqual(n, 70)
        self.assertEqual(self.count(Medicine), n)
        self.assertEqual(self.preview(data)["counts"], {"unchanged": n})

    def test_messy_sample_report(self):
        data = (SAMPLES / "egypt_catalog_messy_sample.csv").read_bytes()
        rep = self.preview(data, generate_missing_barcodes="true")
        self.assertEqual(rep["counts"]["conflict"], 1)
        self.assertEqual(rep["counts"]["error"], 4)
        self.assertGreater(rep["warnings"], 0)

    # -- price list
    def load_prices(self, official="10", selling=None):
        self.assertEqual(self.apply(f"barcode,name_en,official_price,selling_price\n{gtin13(1)},Panadol,{official},{selling or official}\n"
                                    f"{gtin13(2)},Brufen,20,20\n").status_code, 200)

    def test_price_list_updates_official_and_selling_with_history_and_audit(self):
        self.load_prices()
        data = f"gtin,official_price,old_official_price,effective_date\n{gtin13(1)},11,10,{clock.today().isoformat()}\n"
        r = self.apply(data, kind="price_list", source_label="EDA Nov 2026")
        self.assertEqual(r.status_code, 200, r.text)
        m = self.med(gtin13(1))
        self.assertEqual((m.official_price, m.selling_price), (11.0, 11.0))
        self.assertEqual(self.med(gtin13(2)).official_price, 20.0)
        db = SessionLocal()
        try:
            hist = db.query(MedicinePriceHistory).filter(MedicinePriceHistory.medicine_id == m.id).order_by(MedicinePriceHistory.id).all()
            self.assertEqual([(h.field, h.old_value, h.new_value, h.rule) for h in hist[1:]],
                             [("official_price", 10.0, 11.0, "file"), ("selling_price", 10.0, 11.0, "follows")])
            run = db.query(CatalogImportRun).filter(CatalogImportRun.kind == "price_list").one()
            self.assertEqual((run.source_label, run.updated_count), ("EDA Nov 2026", 1))
            self.assertEqual(db.query(AuditLog).filter(AuditLog.action == "PRICE_LIST_APPLIED", AuditLog.entity_id == str(run.id)).count(), 1)
        finally:
            db.close()
        h = self.c.get(f"/api/catalog/medicines/{m.id}/price-history", headers=self.h["admin"]).json()
        self.assertEqual([x["field"] for x in h][:2], ["selling_price", "official_price"])

    def test_price_list_discount_stays_and_cap_applies_on_a_cut(self):
        self.load_prices(official="10", selling="9")
        self.assertEqual(self.apply(f"gtin,official_price\n{gtin13(1)},12\n", kind="price_list").status_code, 200)
        self.assertEqual(self.med(gtin13(1)).selling_price, 9.0)             # discount kept on a rise
        self.assertEqual(self.apply(f"gtin,official_price\n{gtin13(1)},8\n", kind="price_list").status_code, 200)
        self.assertEqual(self.med(gtin13(1)).selling_price, 8.0)             # capped on a cut

    def test_price_cut_caps_batches_on_the_shelf_and_a_rise_leaves_them(self):
        self.load_prices()
        db = SessionLocal()
        try:
            med = db.query(Medicine).filter(Medicine.barcode == gtin13(1)).one()
            branch = db.query(Branch).first()
            for number, price, status in (("B1", 10.0, "active"), ("B2", 7.0, "active"), ("B3", 10.0, "expired")):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=branch.id, batch_number=number, expiry_date=clock.today() + timedelta(days=300),
                                     quantity=5, initial_quantity=5, purchase_price=6.0, selling_price=price, status=status))
            db.commit()
        finally:
            db.close()
        self.assertEqual(self.apply(f"gtin,official_price\n{gtin13(1)},12\n", kind="price_list").status_code, 200)
        self.assertEqual(self.batch_prices(), {"B1": 10.0, "B2": 7.0, "B3": 10.0})
        r = self.apply(f"gtin,official_price\n{gtin13(1)},9\n", kind="price_list")
        self.assertEqual(r.json()["stats"]["batches_capped"], 1)
        self.assertEqual(self.batch_prices(), {"B1": 9.0, "B2": 7.0, "B3": 10.0})

    def batch_prices(self):
        db = SessionLocal()
        try:
            return {b.batch_number: b.selling_price for b in db.query(MedicineBatch).all()}
        finally:
            db.close()

    def test_price_list_big_change_is_held_until_the_owner_allows_it(self):
        self.load_prices()
        data = f"gtin,official_price\n{gtin13(1)},30\n"
        rep = self.preview(data, kind="price_list")
        self.assertEqual(rep["counts"], {"held": 1})
        self.assertEqual(self.apply(data, kind="price_list").status_code, 409)
        self.assertEqual(self.med(gtin13(1)).official_price, 10.0)
        r = self.apply(data, kind="price_list", allow_large_price_changes="true")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.med(gtin13(1)).official_price, 30.0)

    def test_price_list_unknown_product_future_date_and_old_price_mismatch(self):
        self.load_prices()
        tomorrow = (clock.today() + timedelta(days=1)).isoformat()
        data = (f"gtin,name_en,official_price,old_official_price,effective_date\n"
                f",Unknown X,5,4,\n{gtin13(1)},Panadol,11,3,\n{gtin13(2)},Brufen,21,20,{tomorrow}\n")
        rep = self.preview(data, kind="price_list")
        self.assertEqual(rep["counts"], {"unmatched": 1, "update": 1, "held": 1})
        upd = next(i for i in rep["items"] if i["action"] == "update")
        self.assertTrue(any(x["code"] == "old_price_mismatch" for x in upd["issues"]))
        self.assertEqual(self.apply(data, kind="price_list").status_code, 200)
        self.assertEqual(self.med(gtin13(2)).official_price, 20.0)

    def test_price_list_sample_against_the_sample_catalog(self):
        self.assertEqual(self.apply((SAMPLES / "egypt_catalog_sample.csv").read_bytes()).status_code, 200)
        data = (SAMPLES / "egypt_price_list_sample.csv").read_bytes()
        rep = self.preview(data, kind="price_list")
        c = rep["counts"]
        self.assertEqual((c["unmatched"], c["held"]), (1, 1))                 # the unknown brand, the x3 jump
        self.assertGreater(c["update"], 10)
        r = self.apply(data, kind="price_list")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.preview(data, kind="price_list")["counts"].get("update", 0), 0)   # second run: nothing left to do

    def test_one_failure_rolls_the_whole_run_back(self):
        from app.modules.catalog.importing import executor
        data = HD + "AAA111,A,ا,1,1\nBBB222,B,ب,2,2\n"
        sha = self.preview(data)["file_sha256"]
        original = executor.execute

        def boom(db, plan, run, user):
            original(db, plan, run, user)
            raise RuntimeError("disk full")

        executor.execute = boom
        try:
            r = self.post("apply", data, expected_sha256=sha)
        finally:
            executor.execute = original
        self.assertEqual(r.status_code, 500)
        self.assertEqual((self.count(Medicine), self.count(CatalogImportRun), self.count(MedicinePriceHistory)), (0, 0, 0))

    def test_template_download(self):
        r = self.c.get("/api/catalog/import/template/price-list", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"\xef\xbb\xbf") and b"official_price" in r.content)

    def test_run_summary_is_valid_json_with_counts(self):
        r = self.apply(HD + "AAA111,A,ا,1,1\n")
        run = self.c.get(f"/api/catalog/import/runs/{r.json()['run_id']}", headers=self.h["admin"]).json()
        self.assertEqual(run["summary"]["counts"], {"create": 1})
        json.dumps(run)


if __name__ == "__main__":
    unittest.main()

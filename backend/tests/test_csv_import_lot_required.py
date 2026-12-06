"""Opening stock imported from a file sits under the lot printed on the pack, never one the importer makes up (#1462).

A recall names a lot number and quarantines every batch carrying it. A row that brings a quantity but no batch
number used to be given an invented one (`OPEN...`), so the units landed on the shelf under a number nobody can
read off a box, and a recall of the printed lot left them on sale. Both import paths now refuse such a row, and
these tests pin the consequence - what is still sellable after the recall of the printed lot. Isolated temporary
SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}

HD = "barcode,name_en,name_ar,purchase_price,selling_price,quantity,expiry_date,batch_number\n"


class CsvImportLotRequiredTests(_Base):
    locals().update(_INHERITED)

    n = 0

    @property
    def expiry(self):
        return (clock.today() + timedelta(days=400)).isoformat()

    def old(self, text):
        """The Medicines page importer (POST /api/medicines/import/csv)."""
        return self.c.post("/api/medicines/import/csv", files={"file": ("m.csv", text.encode("utf-8-sig"), "text/csv")},
                           headers=self.h["admin"])

    def preview(self, text):
        """The catalog import screen's preview step."""
        return self.c.post("/api/catalog/import/catalog/preview", data={"expected_sha256": ""},
                           files={"file": ("f.csv", text.encode("utf-8-sig"), "text/csv")}, headers=self.h["admin"])

    def apply(self, text, sha):
        return self.c.post("/api/catalog/import/catalog/apply", data={"expected_sha256": sha},
                           files={"file": ("f.csv", text.encode("utf-8-sig"), "text/csv")}, headers=self.h["admin"])

    def med_of(self, barcode):
        db = SessionLocal()
        try:
            return db.query(Medicine.id).filter(Medicine.barcode == barcode).scalar()
        finally:
            db.close()

    def sellable(self, barcode):
        """What a sale can still pick up: active batches that have not expired, with the lots they carry."""
        db = SessionLocal()
        try:
            med = db.query(Medicine).filter(Medicine.barcode == barcode).first()
            if med is None:
                return None
            rows = db.query(MedicineBatch).filter(
                MedicineBatch.medicine_id == med.id,
                MedicineBatch.status == "active",
                MedicineBatch.expiry_date > clock.today(),
            ).all()
            return sum(b.quantity for b in rows), [b.batch_number for b in rows]
        finally:
            db.close()

    def test_the_old_importer_refuses_a_row_with_stock_and_no_batch_number(self):
        type(self).n += 1
        bc = f"CSVLOT{self.n:03d}"
        r = self.old(HD + f"{bc},No lot,بدون,5,8,40,{self.expiry},\n")
        self.assertEqual((r.status_code, r.json().get("code")), (400, "csv_batch_missing"), r.text)
        self.assertIn("Row 2", r.text)
        self.assertIn("السطر 2", r.text)
        self.assertIsNone(self.sellable(bc), "nothing is imported when the row is refused")

    def test_the_old_importer_stores_the_printed_lot_and_a_recall_of_it_takes_the_stock(self):
        type(self).n += 1
        bc = f"CSVLOT{self.n:03d}"
        r = self.old(HD + f"{bc},Has lot,عليه,5,8,40,{self.expiry},LOT-777\n")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.sellable(bc), (40, ["LOT-777"]))
        recall = self.call("admin", "POST", "/api/recalls",
                           {"medicine_id": self.med_of(bc), "batch_number": "LOT-777", "reason": "notice"})
        self.assertEqual(recall.status_code, 200, recall.text)
        self.assertEqual(self.sellable(bc), (0, []), "a recall of the printed lot must reach the imported stock")

    def test_the_catalog_import_preview_reports_the_missing_lot_and_writes_nothing(self):
        type(self).n += 1
        bc = f"CSVLOT{self.n:03d}"
        rep = self.preview(HD + f"{bc},Preview,معاينة,5,8,30,{self.expiry},\n").json()
        bad = [i for i in rep["items"] if i["action"] == "error"]
        self.assertEqual(len(bad), 1, rep)
        self.assertEqual(bad[0]["issues"][0]["code"], "missing_batch", bad[0])
        self.assertIsNone(self.sellable(bc))

    def test_the_catalog_import_refuses_the_row_and_keeps_the_good_one(self):
        type(self).n += 1
        good, bad = f"CSVLOTG{self.n:03d}", f"CSVLOTB{self.n:03d}"
        text = HD + f"{good},Good,جيد,1,2,5,{self.expiry},G1\n{bad},Bad,سيء,1,2,9,{self.expiry},\n"
        rep = self.preview(text).json()
        applied = self.apply(text, rep["file_sha256"])
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(self.sellable(good), (5, ["G1"]))
        self.assertIsNone(self.sellable(bad))

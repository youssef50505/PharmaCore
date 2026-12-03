"""Critic D42: importing opening stock for an existing medicine under a lot that is under an open recall must not
create sellable stock. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_batch_recall as _br  # noqa: E402
from test_batch_recall import SessionLocal, MedicineBatch, clock  # noqa: E402

_Base = _br.BatchRecallTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class CsvImportRecalledLotTests(_Base):
    locals().update(_INHERITED)

    def test_csv_stock_under_a_recalled_lot_is_not_sellable(self):
        med, ids, br, sup = self.lot("RD42")
        self.assertEqual(self.open_recall(med).status_code, 200)
        exp = (clock.today() + timedelta(days=300)).isoformat()
        csv_text = f"barcode,name_en,name_ar,purchase_price,selling_price,quantity,expiry_date,batch_number\nRD42,RD42,دواء,3,6,7,{exp},LOT-A\n"
        r = self.c.post("/api/medicines/import/csv?add_stock_to_existing=true",
                        files={"file": ("m.csv", csv_text.encode("utf-8-sig"), "text/csv")}, headers=self.h["admin"])
        db = SessionLocal()
        try:
            rows = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med, MedicineBatch.batch_number == "LOT-A").all()
            sellable = [(b.id, b.status, b.quantity) for b in rows if b.status == "active" and b.quantity > 0]
            self.assertEqual(r.status_code, 400, r.text)
            self.assertEqual(sellable, [], (r.status_code, r.text, [(b.id, b.status, b.quantity) for b in rows]))
        finally:
            db.close()

    def test_catalog_import_opening_stock_under_a_recalled_lot_is_refused(self):
        from types import SimpleNamespace
        from app.core.errors import ApiError
        from app.models import Medicine
        from app.modules.catalog.importing.executor import _write_lots
        med, ids, br, sup = self.lot("RD43")
        self.assertEqual(self.open_recall(med).status_code, 200)
        db = SessionLocal()
        try:
            m = db.get(Medicine, med)
            lot = {"batch_number": "LOT-A", "expiry_date": clock.today() + timedelta(days=300), "quantity": 3}
            with self.assertRaises(ApiError) as cm:
                _write_lots(db, m, [lot], br[0], SimpleNamespace(id=1), None)
            self.assertEqual(cm.exception.code if hasattr(cm.exception, "code") else cm.exception.detail, "batch_recalled")
        finally:
            db.rollback()
            db.close()

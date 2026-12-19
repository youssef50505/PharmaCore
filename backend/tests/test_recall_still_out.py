"""A recall sheet is what a pharmacist works from to call customers back. It must say how many units are still out
with customers, not how many were sold: units handed back on the same invoice are already on the shelf. Sold,
returned and still out are reported per lot and per sale line. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_recall_still_out_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'recall.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.models.base import local_now  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

NEAR, LATER = "B2602-NEAR", "B2612-M1"


class RecallStillOutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            # a box of 2 strips of 5: 10 tablets, so 8 boxes sold and 3 back reads 5 boxes still out
            med = Medicine(name_en="Cataflam 50mg", name_ar="كاتافلام", barcode="RSO-CATA", category="x",
                           dosage_form="Tablet", strips_per_box=2, tablets_per_strip=5,
                           purchase_price=40, selling_price=79, min_stock=1,
                           requires_prescription=False, controlled_class="")
            db.add(med)
            db.flush()
            today = local_now().date()
            db.add_all([
                MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=NEAR, expiry_date=today + timedelta(days=90),
                              quantity=12, initial_quantity=12, purchase_price=40, selling_price=79, status="active"),
                MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=LATER, expiry_date=today + timedelta(days=300),
                              quantity=8, initial_quantity=8, purchase_price=40, selling_price=79, status="active"),
            ])
            db.commit()
            self.med_id = med.id
            later = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med.id,
                                                   MedicineBatch.batch_number == LATER).one()
            self.later_batch_id = later.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123")})["admin"]
        opened = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 1000})
        self.assertEqual(200, opened.status_code, opened.text)

    def sell_20_boxes(self):
        """20 boxes in one line: the till takes 12 from the near-expiry lot and 8 from the later one."""
        r = self.c.post("/api/sales", headers=self.h, json={"branch_id": 1, "payment_method": "cash",
                                                            "items": [{"medicine_id": self.med_id, "quantity": 20}],
                                                            "amount_paid": 5000})
        self.assertEqual(200, r.status_code, r.text)
        sale = r.json()
        lines = {i["batch_number"]: i for i in sale["items"]}
        self.assertEqual((lines[NEAR]["quantity"], lines[LATER]["quantity"]), (12, 8))
        return sale, lines

    def give_back(self, sale, near_qty, later_qty):
        lines = {i["batch_number"]: i for i in sale["items"]}
        body = {"items": [{"sale_item_id": lines[lot]["id"], "quantity": qty}
                          for lot, qty in ((NEAR, near_qty), (LATER, later_qty)) if qty]}
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h, json=body)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def give_back_without_invoice(self, qty, batch_id):
        """A pack comes back with no invoice to tie it to (the customer lost the receipt). The stock goes back on the
        lot, and the return voucher records the lot but no invoice line."""
        r = self.c.post("/api/returns", headers=self.h, json={"branch_id": 1, "refund_method": "cash", "reason": "no receipt",
                         "items": [{"medicine_id": self.med_id, "quantity": qty, "unit": "box", "batch_id": batch_id}]})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def recall(self, lot):
        r = self.c.post("/api/recalls", headers=self.h, json={"medicine_id": self.med_id, "batch_number": lot, "reason": "supplier notice"})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def detail(self, recall_id):
        r = self.c.get(f"/api/recalls/{recall_id}", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    @staticmethod
    def printed_still_out(line):
        """The figure the sheet prints as still out. A payload with no such figure (main before this fix) prints the
        sold quantity instead, and that is the bug: packs handed back on the same invoice counted as with customers."""
        q = line.get("still_out") or {"boxes": line["quantity"], "loose": 0}
        return q["boxes"], q["loose"]

    def test_a_lot_with_returns_still_out_reads_the_real_number(self):
        sale, lines = self.sell_20_boxes()
        self.give_back(sale, 12, 3)  # 12 boxes off the first line, 3 off the second, on the same invoice
        rid = self.recall(LATER)["id"]
        d = self.detail(rid)

        # the invoice line the pharmacist reads: 8 sold, 3 back, 5 with the customer
        line = d["sold_from_lot"][0]
        self.assertEqual((line["invoice_number"], line["quantity"], line["unit"]), (sale["invoice_number"], 8, "box"))
        self.assertEqual(self.printed_still_out(line), (5, 0))
        self.assertEqual(line["returned"], {"boxes": 3, "loose": 0, "tablets": 30})

        # and the lot's three figures
        self.assertEqual(d["lot_totals"]["sold"], {"boxes": 8, "loose": 0, "tablets": 80})
        self.assertEqual(d["lot_totals"]["returned"], {"boxes": 3, "loose": 0, "tablets": 30})
        self.assertEqual(d["lot_totals"]["still_out"], {"boxes": 5, "loose": 0, "tablets": 50})

        # the quarantine figures are untouched by this: the lot's own stock is what it was (8 sold off it, 3 back)
        self.assertEqual(d["units_quarantined"], 3)
        self.assertEqual(self.c.post("/api/recalls", headers=self.h, json={"medicine_id": self.med_id, "batch_number": LATER, "reason": "again"}).json()["code"],
                         "recall_already_open")

    def test_a_return_with_no_invoice_is_its_own_figure_on_the_sheet(self):
        """#1673: the header counted every return on the lot, the lines only the returns tied to their own invoice, so
        the two numbers on one screen differed by exactly the returns that name no invoice - a difference a pharmacist
        reads as an error in the sheet. The header keeps counting them (they are back on the shelf, so they are not
        still out with a customer) and says how many of them carry no invoice, which is what reconciles the screen."""
        sale, lines = self.sell_20_boxes()
        rid = self.recall(LATER)["id"]

        d = self.detail(rid)
        self.assertEqual(d["lot_totals"]["sold"], {"boxes": 8, "loose": 0, "tablets": 80})
        self.assertEqual(d["lot_totals"]["returned"], {"boxes": 0, "loose": 0, "tablets": 0})
        self.assertEqual(d["lot_totals"]["still_out"], {"boxes": 8, "loose": 0, "tablets": 80})

        self.give_back_without_invoice(3, self.later_batch_id)
        d = self.detail(rid)
        line = d["sold_from_lot"][0]
        self.assertEqual(d["lot_totals"]["returned"], {"boxes": 3, "loose": 0, "tablets": 30})
        self.assertEqual(d["lot_totals"]["still_out"], {"boxes": 5, "loose": 0, "tablets": 50})
        self.assertEqual(line["returned"], {"boxes": 0, "loose": 0, "tablets": 0})
        self.assertEqual(self.printed_still_out(line), (8, 0))
        self.assertEqual(d["lot_totals"]["returned_without_invoice"], {"boxes": 3, "loose": 0, "tablets": 30})

        self.give_back(sale, 0, 2)
        d = self.detail(rid)
        line = d["sold_from_lot"][0]
        self.assertEqual(d["lot_totals"]["returned"], {"boxes": 5, "loose": 0, "tablets": 50})
        self.assertEqual(d["lot_totals"]["still_out"], {"boxes": 3, "loose": 0, "tablets": 30})
        self.assertEqual(line["returned"], {"boxes": 2, "loose": 0, "tablets": 20})
        self.assertEqual(self.printed_still_out(line), (6, 0))
        self.assertEqual(d["lot_totals"]["returned_without_invoice"], {"boxes": 3, "loose": 0, "tablets": 30})

        listed = sum(x["returned"]["tablets"] for x in d["sold_from_lot"])
        self.assertEqual(d["lot_totals"]["returned"]["tablets"],
                         listed + d["lot_totals"]["returned_without_invoice"]["tablets"])

    def test_a_fully_returned_lot_reads_nothing_still_out(self):
        sale, lines = self.sell_20_boxes()
        self.give_back(sale, 12, 8)  # every box of the recalled lot is back on the shelf
        rid = self.recall(LATER)["id"]
        d = self.detail(rid)

        self.assertEqual(self.printed_still_out(d["sold_from_lot"][0]), (0, 0))  # nobody is holding this lot
        self.assertEqual(d["lot_totals"]["sold"], {"boxes": 8, "loose": 0, "tablets": 80})
        self.assertEqual(d["lot_totals"]["returned"], {"boxes": 8, "loose": 0, "tablets": 80})
        self.assertEqual(d["lot_totals"]["still_out"], {"boxes": 0, "loose": 0, "tablets": 0})

    def test_a_part_box_handed_back_reads_as_loose_tablets(self):
        sale, lines = self.sell_20_boxes()
        # 1 box of the recalled lot comes back as 1 strip (5 tablets): 7 boxes + 5 tablets are still out
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": lines[LATER]["id"], "quantity": 1, "unit": "strip"}]})
        self.assertEqual(200, r.status_code, r.text)
        rid = self.recall(LATER)["id"]
        d = self.detail(rid)
        self.assertEqual(self.printed_still_out(d["sold_from_lot"][0]), (7, 5))  # 7 boxes and the 5 loose tablets
        self.assertEqual(d["lot_totals"]["returned"], {"boxes": 0, "loose": 5, "tablets": 5})
        self.assertEqual(d["lot_totals"]["still_out"], {"boxes": 7, "loose": 5, "tablets": 75})


if __name__ == "__main__":
    unittest.main()

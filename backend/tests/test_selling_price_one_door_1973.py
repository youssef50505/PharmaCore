"""One door for every write to a selling price (#1973).

Medicines in Egypt are priced by the state, so a jump from 100.00 to 320.00 in one call is the shelf price the next
customer is charged. The medicine form learned the limit in #2293; the catalogue import and receiving a delivery kept
writing `medicine.selling_price` straight into the row, so the same +220% went through with a 200 and left no row in
`medicine_price_history`. The guard is on the field now: all three paths call `set_selling_price`, so they answer the
same way and leave the same trace.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_price_door_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'p.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["PHARMACORE_DEMO_TAX_RATE"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicinePriceHistory  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

CSV_HEAD = "barcode,name_en,name_ar,purchase_price,selling_price\n"
FUT = (date.today() + timedelta(days=500)).isoformat()


class SellingPriceOneDoorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        token = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        cls.h = {"Authorization": f"Bearer {token}"}

    # --- helpers -------------------------------------------------------------------------------------------
    def price(self, med_id):
        with SessionLocal() as db:
            return float(db.get(Medicine, med_id).selling_price)

    def history(self, med_id):
        with SessionLocal() as db:
            rows = db.query(MedicinePriceHistory).filter(MedicinePriceHistory.medicine_id == med_id).all()
            return [(r.rule, float(r.old_value or 0), float(r.new_value)) for r in rows]

    def two_medicines(self):
        with SessionLocal() as db:
            meds = db.query(Medicine).filter(Medicine.selling_price > 0).order_by(Medicine.id).limit(2).all()
            return [(m.id, m.barcode, float(m.selling_price), float(m.purchase_price or 0)) for m in meds]

    def medicine(self):
        with SessionLocal() as db:
            med = db.query(Medicine).filter(Medicine.selling_price > 0).order_by(Medicine.id).first()
            return med.id, med.barcode, float(med.selling_price), float(med.purchase_price or 0)

    def put_price(self, med_id, price, **extra):
        return self.c.put(f"/api/medicines/{med_id}", headers=self.h, json={"selling_price": price, **extra})

    def import_csv(self, text):
        return self.c.post("/api/medicines/import/csv",
                           files={"file": ("m.csv", text.encode("utf-8-sig"), "text/csv")}, headers=self.h)

    def receive_with_price(self, med_id, unit_cost, new_price):
        po = self.c.post("/api/purchases", headers=self.h,
                         json={"supplier_id": 1, "branch_id": 1,
                               "items": [{"medicine_id": med_id, "quantity_ordered": 4, "unit_cost": unit_cost}]})
        self.assertEqual(po.status_code, 200, po.text)
        po_id = po.json()["id"]
        full = next(p for p in self.c.get("/api/purchases", headers=self.h).json() if p["id"] == po_id)
        return self.c.post(f"/api/purchases/{po_id}/receive", headers=self.h, json={"items": [{
            "item_id": full["items"][0]["id"], "quantity_received": 4,
            "batch_number": f"PD-{med_id}-{int(new_price * 100)}", "expiry_date": FUT,
            "update_default_selling_price": True, "new_default_selling_price": new_price}]})

    # --- the jump, on all three doors -----------------------------------------------------------------------
    def test_the_form_refuses_a_jump_past_the_limit(self):
        med_id, _, old, _ = self.medicine()
        before = self.history(med_id)
        r = self.put_price(med_id, round(old * 3.2, 2))
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"] if "code" in r.json() else r.json()["detail"]["code"], "price_change_needs_approval")
        self.assertEqual(self.price(med_id), old, "the price must not move when the change is refused")
        self.assertEqual(self.history(med_id), before, "a refused change writes no history row")

    def test_the_import_refuses_a_jump_past_the_limit(self):
        med_id, barcode, old, purchase = self.medicine()
        before = self.history(med_id)
        r = self.import_csv(CSV_HEAD + f"{barcode},Form Refused,مرفوض,{purchase},{round(old * 3.2, 2)}\n")
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(self.price(med_id), old, "the import must not move the shelf price past the limit")
        self.assertEqual(self.history(med_id), before, "a refused import writes no history row")

    def test_receiving_a_delivery_refuses_a_jump_past_the_limit(self):
        med_id, _, old, purchase = self.medicine()
        before = self.history(med_id)
        r = self.receive_with_price(med_id, purchase, round(old * 3.2, 2))
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(self.price(med_id), old, "receiving a delivery must not move the shelf price past the limit")
        self.assertEqual(self.history(med_id), before, "a refused receive writes no history row")

    # --- the file that would have half-landed ---------------------------------------------------------------
    def test_an_import_with_one_row_over_the_limit_writes_nothing(self):
        """A pharmacy imports a new price list: one bad row must not leave the other two applied."""
        (good_id, good_barcode, good_price, good_cost), (bad_id, bad_barcode, bad_price, bad_cost) = self.two_medicines()
        history_before = (self.history(good_id), self.history(bad_id))
        with SessionLocal() as db:
            medicines_before = db.query(Medicine).count()
        rows = (f"{good_barcode},Fine Row,سطر سليم,{good_cost},{round(good_price * 1.1, 2)}\n"
                f"PD-NEW-1973,Brand New,جديد,{good_cost},{round(good_price * 1.1, 2)}\n"
                f"{bad_barcode},Too Far,بعيد,{bad_cost},{round(bad_price * 3.2, 2)}\n")
        r = self.import_csv(CSV_HEAD + rows)
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(self.price(good_id), good_price, "the good row in the same file must not land either")
        self.assertEqual(self.price(bad_id), bad_price)
        self.assertEqual((self.history(good_id), self.history(bad_id)), history_before, "no history row from a refused import")
        with SessionLocal() as db:
            self.assertEqual(db.query(Medicine).count(), medicines_before, "the new row must not be created")

    # --- nothing changes for the ordinary day ----------------------------------------------------------------
    def test_a_change_under_the_limit_goes_through_on_every_door(self):
        for door in ("form", "import", "receive"):
            with self.subTest(door=door):
                med_id, barcode, old, purchase = self.medicine()
                new = round(old * 1.1, 2)
                before = len(self.history(med_id))
                if door == "form":
                    r = self.put_price(med_id, new)
                elif door == "import":
                    r = self.import_csv(CSV_HEAD + f"{barcode},Under Limit,تحت الحد,{purchase},{new}\n")
                else:
                    r = self.receive_with_price(med_id, purchase, new)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(self.price(med_id), new)
                rows = self.history(med_id)
                self.assertEqual(len(rows), before + 1, f"exactly one history row from the {door}")
                rule, was, now = rows[-1]
                self.assertEqual((round(was, 2), round(now, 2)), (old, new))
                self.assertEqual(rule, {"form": "manual", "import": "import", "receive": "purchase"}[door])


if __name__ == "__main__":
    unittest.main()

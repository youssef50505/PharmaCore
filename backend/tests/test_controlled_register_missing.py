"""`missing_only` on GET /api/controlled/register: the without-prescription filter runs server-side over the whole
period, so `total` and pagination count only the flagged sales. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Sale, SaleItem, StockMovement, User  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}

NID = "29001011234567"


class RegisterMissingOnlyTests(_Base):
    locals().update(_INHERITED)

    def controlled_med(self, tag):
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="مخدر", barcode=tag, category="x", dosage_form="Tablet", purchase_price=10,
                         selling_price=20, min_stock=1, controlled_class="narcotic")
            db.add(m)
            db.flush()
            b = MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=tag + "-1", expiry_date=clock.today() + timedelta(days=300),
                              quantity=10, initial_quantity=10, purchase_price=10, selling_price=20, status="active")
            db.add(b)
            db.flush()
            db.add(StockMovement(units_per_box=1, medicine_id=m.id, batch_id=b.id, branch_id=self.branch_id, movement_type="purchase", quantity_change=10, reference_type="PO", reference_id=1))
            cashier = db.query(User).first().id
            sale = Sale(invoice_number="C-" + tag, branch_id=self.branch_id, cashier_id=cashier, subtotal=20, total_amount=20, status="completed")
            db.add(sale)
            db.flush()
            db.add(SaleItem(sale_id=sale.id, medicine_id=m.id, batch_id=b.id, medicine_name_en=tag, quantity=2, unit="box", unit_price=20, line_total=40))
            db.add(StockMovement(units_per_box=1, medicine_id=m.id, batch_id=b.id, branch_id=self.branch_id, movement_type="sale", quantity_change=-2, reference_type="SALE", reference_id=sale.id))
            db.commit()
            return m.id, sale.id
        finally:
            db.close()

    def test_missing_only_returns_only_the_flagged_sale_and_counts_it(self):
        med, _ = self.controlled_med("CTL-MO1")
        r = self.call("admin", "GET", f"/api/controlled/register?medicine_id={med}&missing_only=true")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["total"], 1)
        self.assertEqual(len(body["entries"]), 1)
        self.assertEqual(body["entries"][0]["kind"], "sale")
        self.assertTrue(body["entries"][0]["missing_prescription"])
        # the default still returns everything, receipt included
        full = self.call("admin", "GET", f"/api/controlled/register?medicine_id={med}").json()
        self.assertEqual(full["total"], 2)

    def test_missing_only_drops_the_sale_once_its_dispensing_is_recorded(self):
        med, sale = self.controlled_med("CTL-MO2")
        r = self.call("pharmacist", "POST", "/api/controlled/dispensing",
                      {"sale_id": sale, "medicine_id": med, "prescription_no": "RX-9", "patient_name": "Ali",
                       "patient_national_id": NID, "prescriber_name": "Dr Sam"})
        self.assertEqual(r.status_code, 200, r.text)
        body = self.call("admin", "GET", f"/api/controlled/register?medicine_id={med}&missing_only=true").json()
        self.assertEqual(body, {"total": 0, "entries": [], "unknown_unit_rows": 0, "unknown_unit_row_ids": []})

class RegisterMissingOnlyPagingTests(_Base):
    """Fresh database (setUpClass rebuilds per class) so the register holds exactly these two medicines."""
    locals().update(_INHERITED)
    controlled_med = RegisterMissingOnlyTests.controlled_med

    def test_missing_only_total_drives_pagination(self):
        self.controlled_med("CTL-MO3")
        self.controlled_med("CTL-MO4")
        first = self.call("admin", "GET", "/api/controlled/register?missing_only=true&limit=1&offset=0").json()
        second = self.call("admin", "GET", "/api/controlled/register?missing_only=true&limit=1&offset=1").json()
        self.assertEqual(first["total"], 2)
        self.assertEqual(second["total"], 2)
        self.assertEqual(len(first["entries"]), 1)
        self.assertEqual(len(second["entries"]), 1)
        self.assertNotEqual(first["entries"][0]["movement_id"], second["entries"][0]["movement_id"])

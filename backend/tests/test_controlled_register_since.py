"""A medicine flagged as controlled after it had already been selling: the controlled-drug register starts at the
flag. Sales made before it were not controlled dispensing, so they are not listed and not counted as missing
prescriptions. The running balance still accumulates over the full history, so the last balance keeps tying to the
stock on hand. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Sale, SaleItem, StockMovement, User  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class RegisterControlledSinceTests(_Base):
    """Fresh database per class, so the register holds exactly the medicines these tests make."""

    locals().update(_INHERITED)

    def selling_medicine(self, tag):
        """A medicine that already sold two boxes before anyone flagged it as controlled."""
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="مسكن", barcode=tag, category="x", dosage_form="Tablet", purchase_price=10,
                         selling_price=20, min_stock=1)
            db.add(m)
            db.flush()
            b = MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=tag + "-1",
                              expiry_date=clock.today() + timedelta(days=300), quantity=8, initial_quantity=10,
                              purchase_price=10, selling_price=20, status="active")
            db.add(b)
            db.flush()
            db.add(StockMovement(units_per_box=1, medicine_id=m.id, batch_id=b.id, branch_id=self.branch_id, movement_type="purchase",
                                 quantity_change=10, reference_type="PO", reference_id=1))
            cashier = db.query(User).first().id
            sale = Sale(invoice_number="S-" + tag, branch_id=self.branch_id, cashier_id=cashier, subtotal=40,
                        total_amount=40, status="completed")
            db.add(sale)
            db.flush()
            db.add(SaleItem(sale_id=sale.id, medicine_id=m.id, batch_id=b.id, medicine_name_en=tag, quantity=2,
                            unit="box", unit_price=20, line_total=40))
            db.add(StockMovement(units_per_box=1, medicine_id=m.id, batch_id=b.id, branch_id=self.branch_id, movement_type="sale",
                                 quantity_change=-2, reference_type="SALE", reference_id=sale.id))
            db.commit()
            return m.id, b.id
        finally:
            db.close()

    def sell_after_the_flag(self, med, batch, tag):
        db = SessionLocal()
        try:
            cashier = db.query(User).first().id
            sale = Sale(invoice_number="S2-" + tag, branch_id=self.branch_id, cashier_id=cashier, subtotal=60,
                        total_amount=60, status="completed")
            db.add(sale)
            db.flush()
            db.add(SaleItem(sale_id=sale.id, medicine_id=med, batch_id=batch, medicine_name_en=tag, quantity=3,
                            unit="box", unit_price=20, line_total=60))
            db.add(StockMovement(units_per_box=1, medicine_id=med, batch_id=batch, branch_id=self.branch_id, movement_type="sale",
                                 quantity_change=-3, reference_type="SALE", reference_id=sale.id))
            db.commit()
            return sale.id
        finally:
            db.close()

    def flag(self, med, controlled_class):
        r = self.call("admin", "PUT", f"/api/medicines/{med}", {"controlled_class": controlled_class})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def register(self, med, **params):
        query = "&".join(f"{k}={v}" for k, v in params.items())
        r = self.call("admin", "GET", f"/api/controlled/register?medicine_id={med}" + ("&" + query if query else ""))
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_sales_made_before_the_flag_are_not_in_the_register(self):
        med, _batch = self.selling_medicine("CTL-SINCE1")
        self.flag(med, "narcotic")
        body = self.register(med)
        self.assertEqual(body["entries"], [], "a sale made before the medicine was controlled is not controlled dispensing")
        self.assertEqual(self.register(med, missing_only="true")["total"], 0,
                         "an earlier sale must not be reported as a missing prescription")

    def test_a_sale_after_the_flag_is_listed_and_the_balance_still_ties_to_stock(self):
        med, batch = self.selling_medicine("CTL-SINCE2")
        self.flag(med, "psychotropic")
        self.sell_after_the_flag(med, batch, "CTL-SINCE2")
        body = self.register(med)
        self.assertEqual(len(body["entries"]), 1)
        entry = body["entries"][0]
        self.assertEqual(entry["kind"], "sale")
        self.assertTrue(entry["missing_prescription"])
        self.assertEqual(entry["balance_after"], 5,
                         "the balance must still run over the whole history: 10 received - 2 before - 3 after")

    def test_unflagging_and_flagging_again_starts_a_new_window(self):
        med, batch = self.selling_medicine("CTL-SINCE3")
        self.flag(med, "narcotic")
        self.flag(med, "")
        self.assertEqual(self.register(med)["entries"], [])
        self.flag(med, "narcotic")
        self.assertEqual(self.register(med)["entries"], [],
                         "stock that moved while the medicine was not controlled is not in the new window")
        self.sell_after_the_flag(med, batch, "CTL-SINCE3")
        self.assertEqual(len(self.register(med)["entries"]), 1)

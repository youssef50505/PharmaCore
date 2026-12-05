"""D53: the controlled register CSV shows the branch by name, not by id."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Branch, Sale, SaleItem, StockMovement, User  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}

NID = "29001011234567"


class RegisterExportBranchTests(_Base):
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

    def test_the_branch_column_is_a_name_an_inspector_can_read(self):
        med, _sale = self.controlled_med("CTL-BR")
        db = SessionLocal()
        try:
            b = db.query(Branch).get(self.branch_id)
            en, ar = b.name_en, b.name_ar
        finally:
            db.close()
        text = self.call("admin", "GET", f"/api/controlled/register/export?medicine_id={med}").content.decode("utf-8")
        self.assertIn(f'"{en}"', text.splitlines()[1])
        text_ar = self.call("admin", "GET", f"/api/controlled/register/export?medicine_id={med}&lang=ar").content.decode("utf-8")
        self.assertIn(f'"{ar}"', text_ar.splitlines()[1])

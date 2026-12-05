"""The controlled register must not add a row whose unit is unknown to its tablet balances.

#1204 stamped `units_per_box` on every movement row it converted; a row it could not classify keeps its stored
number with `units_per_box` NULL ("legacy, not converted"). The register's running balance was a window sum of every
row labelled unit "tablet", so a legacy purchase row holding boxes was added to a tablet balance: a 3x10 medicine
with a batch of 5 boxes, a legacy purchase row of 5 and a stamped sale of -10 printed balances 5 and -5 tablets
while the batch held 150 - on the narcotics page an inspector reads.

Those rows now stay out of the balance and out of the entry list, and the register reports how many it could not
place. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import StockMovement  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class ControlledRegisterUnknownUnitTests(_Base):
    locals().update(_INHERITED)

    def med(self, tag, boxes=5, legacy=None, sale_qty=-10):
        """A 3x10 controlled medicine (30 tablets a box) with `boxes` on the shelf, an optional legacy purchase row
        (`legacy` = its stored number, left unstamped) and one sale row stamped 30."""
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="مخدر", barcode=tag, category="x", dosage_form="Tablet", purchase_price=10,
                         selling_price=20, min_stock=1, controlled_class="narcotic",
                         strips_per_box=3, tablets_per_strip=10)
            db.add(m)
            db.flush()
            b = MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=tag + "-1",
                              expiry_date=clock.today() + timedelta(days=300), quantity=boxes, initial_quantity=boxes,
                              purchase_price=10, selling_price=20, status="active")
            db.add(b)
            db.flush()
            ids = []
            if legacy is not None:
                old = StockMovement(medicine_id=m.id, batch_id=b.id, branch_id=self.branch_id, movement_type="purchase",
                                    quantity_change=legacy, reference_type="PO", reference_id=1)
                db.add(old)
                db.flush()
                ids.append(old.id)
            sale = StockMovement(medicine_id=m.id, batch_id=b.id, branch_id=self.branch_id, movement_type="sale",
                                 quantity_change=sale_qty, units_per_box=30, reference_type="SALE", reference_id=1)
            db.add(sale)
            db.commit()
            ids.append(sale.id)
            return m.id, ids
        finally:
            db.close()

    def register(self, mid, **params):
        qs = "".join(f"&{k}={v}" for k, v in params.items())
        r = self.call("admin", "GET", f"/api/controlled/register?medicine_id={mid}{qs}")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_legacy_box_row_is_not_added_to_the_tablet_balance(self):
        """#1233's repro: balances of 5 and -5 tablets while the batch holds 150."""
        mid, (legacy_id, sale_id) = self.med("CTL-UNK", boxes=5, legacy=5)
        body = self.register(mid)
        self.assertEqual([e["movement_id"] for e in body["entries"]], [sale_id])  # the legacy row is not listed as tablets
        self.assertEqual([e["balance_after"] for e in body["entries"]], [-10])
        self.assertNotIn(5, [e["balance_after"] for e in body["entries"]])
        self.assertEqual(body["unknown_unit_rows"], 1)
        self.assertEqual(body["unknown_unit_row_ids"], [legacy_id])

    def test_stamped_rows_still_build_the_balance(self):
        mid, ids = self.med("CTL-KNOWN", boxes=5, legacy=None)
        sale_id = ids[-1]
        body = self.register(mid)
        self.assertEqual([e["movement_id"] for e in body["entries"]], [sale_id])
        self.assertEqual([e["balance_after"] for e in body["entries"]], [-10])
        self.assertEqual(body["unknown_unit_rows"], 0)
        self.assertEqual(body["unknown_unit_row_ids"], [])

    def test_the_count_is_reported_by_the_export_rows_too(self):
        """The CSV an inspector asks for must not hide the rows the register could not place."""
        from app.modules.catalog import controlled_service
        mid, (legacy_id, _) = self.med("CTL-EXP", boxes=5, legacy=5)
        db = SessionLocal()
        try:
            from app.models import User
            admin = db.query(User).filter(User.username == "admin").first()
            rows = controlled_service.register_export_rows(db, admin, mid, None, None, None, False)
            self.assertEqual(len(rows), 1)
            body = controlled_service.register(db, admin, mid, None, None, None, 50, 0)
            self.assertEqual(body["unknown_unit_row_ids"], [legacy_id])
        finally:
            db.close()

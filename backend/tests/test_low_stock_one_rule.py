"""One rule decides "below the minimum", and every screen that decides it asks the same question.

The low-stock flag on a medicine, the low-stock list, the reorder suggestions and the alert raised after a sale all
have to agree: sellable tablets (boxes x pack + the opened box's loose tablets) against min_stock x pack. The alert
after a sale summed whole boxes and compared them to min_stock, so a medicine holding 1 box plus 25 loose tablets of a
30 pack (55 tablets against a minimum of 30) raised "Low Stock" while every other screen said it was fine.
Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Branch, Notification, SystemSetting  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}

PACK = 30  # 3 strips of 10


class LowStockOneRuleTests(_Base):
    locals().update(_INHERITED)

    def med(self, tag, boxes, loose, min_stock=1, branch=None):
        db = SessionLocal()
        try:
            br = branch or db.query(Branch).order_by(Branch.id).first().id
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet",
                         purchase_price=3, selling_price=6, min_stock=min_stock, strips_per_box=3, tablets_per_strip=10)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=br, batch_number="L-" + tag, expiry_date=clock.today() + timedelta(days=100),
                                 quantity=boxes, initial_quantity=boxes, loose_units=loose, purchase_price=3, selling_price=6, status="active"))
            db.commit()
            return m.id, br, tag
        finally:
            db.close()

    def alerts(self, med_id, tag):
        db = SessionLocal()
        try:
            return [n for n in db.query(Notification).all() if tag in (n.title_en or "")]
        finally:
            db.close()

    def flagged_in_list(self, med_id):
        rows = self.call("admin", "GET", "/api/medicines?low_stock_only=true&limit=500").json()
        rows = rows["items"] if isinstance(rows, dict) else rows
        return med_id in [r["id"] for r in rows]

    def serialize_flag(self, barcode):
        """The medicine detail screen's own flag (barcode lookup returns serialize_medicine)."""
        return self.call("admin", "GET", f"/api/medicines/barcode/{barcode}").json()["is_low_stock"]

    def sell(self, br, med_id, unit="tablet", qty=1):
        self.call("cashier", "POST", "/api/shifts/open", {"opening_cash": 500})
        r = self.call("cashier", "POST", "/api/sales", {"branch_id": br, "payment_method": "cash", "amount_paid": 100,
                                                       "items": [{"medicine_id": med_id, "quantity": qty, "unit": unit}]})
        self.assertEqual(r.status_code, 200, r.text)

    def test_an_opened_box_above_the_minimum_is_not_low_stock_anywhere(self):
        med, br, tag = self.med("LS1", 1, 25)  # 55 tablets against a minimum of 30
        self.assertFalse(self.serialize_flag(tag))
        self.assertFalse(self.flagged_in_list(med))
        self.sell(br, med, "tablet", 1)   # 54 tablets left, still above the minimum
        self.assertEqual(self.alerts(med, tag), [])

    def test_the_owner_switch_turns_the_sale_alert_off(self):
        db = SessionLocal()
        try:
            db.add(SystemSetting(key="alert_low_stock", value="0"))
            db.commit()
        finally:
            db.close()
        try:
            med, br, tag = self.med("LS4", 1, 0)  # at the minimum; selling it out would normally alert
            self.sell(br, med, "box", 1)
            self.assertEqual(self.alerts(med, tag), [])
        finally:
            db = SessionLocal()
            try:
                db.query(SystemSetting).filter(SystemSetting.key == "alert_low_stock").delete()
                db.commit()
            finally:
                db.close()

    def test_the_alert_names_its_units_in_the_right_number(self):
        med, br, tag = self.med("LS3", 2, 0, min_stock=2)  # two boxes against a minimum of two
        self.sell(br, med, "box", 1)                      # one box left: below the minimum
        alerts = self.alerts(med, tag)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].message_en, "Remaining stock is 1 box and 0 tablets (minimum: 2 boxes).")
        self.assertEqual(alerts[0].message_ar, "الرصيد المتبقي 1 علبة و0 قرص (الحد الأدنى: 2 علبتين).")

    def test_stock_at_the_minimum_is_low_stock_everywhere(self):
        med, br, tag = self.med("LS2", 1, 0)  # exactly one box: at the minimum, not under it
        self.assertTrue(self.serialize_flag(tag))
        self.assertTrue(self.flagged_in_list(med))
        self.sell(br, med, "box", 1)     # nothing left
        self.assertEqual(len(self.alerts(med, tag)), 1)


if __name__ == "__main__":
    import unittest
    unittest.main()

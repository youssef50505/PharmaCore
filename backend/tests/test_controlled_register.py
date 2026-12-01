"""Controlled-drug register: the flag on a medicine, a running-balance register built from stock movements, and
prescription details recorded against a sale. Isolated temporary SQLite database."""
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


class ControlledRegisterTests(_Base):
    locals().update(_INHERITED)

    def controlled_med(self, tag, cls="narcotic"):
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="مخدر", barcode=tag, category="x", dosage_form="Tablet", purchase_price=10,
                         selling_price=20, min_stock=1, controlled_class=cls)
            db.add(m)
            db.flush()
            b = MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=tag + "-1", expiry_date=clock.today() + timedelta(days=300),
                              quantity=10, initial_quantity=10, purchase_price=10, selling_price=20, status="active")
            db.add(b)
            db.flush()
            db.add(StockMovement(medicine_id=m.id, batch_id=b.id, branch_id=self.branch_id, movement_type="purchase", quantity_change=10, reference_type="PO", reference_id=1))
            cashier = db.query(User).first().id
            sale = Sale(invoice_number="C-" + tag, branch_id=self.branch_id, cashier_id=cashier, subtotal=20, total_amount=20, status="completed")
            db.add(sale)
            db.flush()
            db.add(SaleItem(sale_id=sale.id, medicine_id=m.id, batch_id=b.id, medicine_name_en=tag, quantity=2, unit="box", unit_price=20, line_total=40))
            db.add(StockMovement(medicine_id=m.id, batch_id=b.id, branch_id=self.branch_id, movement_type="sale", quantity_change=-2, reference_type="SALE", reference_id=sale.id))
            db.commit()
            return m.id, sale.id
        finally:
            db.close()

    def body(self, sale, med, **kw):
        d = {"sale_id": sale, "medicine_id": med, "prescription_no": "RX-1", "patient_name": "Ali", "patient_national_id": NID, "prescriber_name": "Dr Sam"}
        d.update(kw)
        return d

    def test_flag_is_saved_and_listed(self):
        r = self.call("admin", "POST", "/api/medicines", {"name_en": "Ctl", "name_ar": "منظم", "barcode": "CTL-API", "category": "x",
                                                           "purchase_price": 1, "selling_price": 2, "controlled_class": "psychotropic"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["controlled_class"], "psychotropic")
        bad = self.call("admin", "POST", "/api/medicines", {"name_en": "Ctl2", "name_ar": "منظم", "barcode": "CTL-BAD", "category": "x",
                                                             "purchase_price": 1, "selling_price": 2, "controlled_class": "heroin"})
        self.assertEqual(bad.status_code, 422)

    def test_register_has_running_balance_and_flags_missing_prescription(self):
        med, sale = self.controlled_med("CTL-REG")
        r = self.call("admin", "GET", f"/api/controlled/register?medicine_id={med}")
        self.assertEqual(r.status_code, 200, r.text)
        e = r.json()["entries"]
        self.assertEqual([(x["kind"], x["quantity_change"], x["balance_after"]) for x in e], [("receipt", 10, 10), ("sale", -2, 8)])
        self.assertTrue(e[1]["missing_prescription"])
        self.assertFalse(e[0]["missing_prescription"])

    def test_dispensing_fills_the_register_entry(self):
        med, sale = self.controlled_med("CTL-DSP")
        r = self.call("pharmacist", "POST", "/api/controlled/dispensing", self.body(sale, med))
        self.assertEqual(r.status_code, 200, r.text)
        e = self.call("admin", "GET", f"/api/controlled/register?medicine_id={med}").json()["entries"][1]
        self.assertEqual((e["prescription_no"], e["patient_name"], e["patient_national_id"], e["prescriber_name"]), ("RX-1", "Ali", NID, "Dr Sam"))
        self.assertFalse(e["missing_prescription"])
        again = self.call("admin", "POST", "/api/controlled/dispensing", self.body(sale, med))
        self.assertEqual((again.status_code, again.json()["code"]), (400, "dispensing_already_recorded"))

    def test_dispensing_guards(self):
        med, sale = self.controlled_med("CTL-GRD")
        plain, _ = self.controlled_med("CTL-PLAIN", cls="")
        _, other_sale = self.controlled_med("CTL-OTH")
        self.assertEqual(self.call("admin", "POST", "/api/controlled/dispensing", self.body(sale, plain)).json()["code"], "medicine_not_controlled")
        self.assertEqual(self.call("admin", "POST", "/api/controlled/dispensing", self.body(other_sale, med)).json()["code"], "medicine_not_in_sale")
        self.assertEqual(self.call("admin", "POST", "/api/controlled/dispensing", self.body(99999, med)).status_code, 404)
        self.assertEqual(self.call("admin", "POST", "/api/controlled/dispensing", self.body(sale, med, patient_national_id="123")).status_code, 422)
        self.assertIn(self.call("cashier", "POST", "/api/controlled/dispensing", self.body(sale, med)).status_code, (401, 403))
        self.assertIn(self.call("cashier", "GET", "/api/controlled/register").status_code, (401, 403))

    def test_register_ignores_medicines_that_are_not_controlled(self):
        plain, _ = self.controlled_med("CTL-NONE", cls="")
        r = self.call("admin", "GET", f"/api/controlled/register?medicine_id={plain}")
        self.assertEqual(r.json(), {"total": 0, "entries": []})

    def test_blank_prescription_details_are_refused(self):
        med, sale = self.controlled_med("CTL-BLK")
        for field in ("prescription_no", "patient_name", "prescriber_name"):
            r = self.call("admin", "POST", "/api/controlled/dispensing", self.body(sale, med, **{field: "   "}))
            self.assertEqual(r.status_code, 422, field)
        stored = SessionLocal()
        try:
            from app.models import ControlledDispensing
            self.assertEqual(stored.query(ControlledDispensing).filter(ControlledDispensing.sale_id == sale).count(), 0)
        finally:
            stored.close()

    def test_account_without_a_branch_sees_an_empty_register(self):
        from app.modules.catalog import controlled_service
        self.controlled_med("CTL-NOBR")
        db = SessionLocal()
        try:
            nobody = User(username="nobranch-ctl", role="pharmacist", branch_id=None)
            self.assertEqual(controlled_service.register(db, nobody, None, None, None, None, 50, 0), {"total": 0, "entries": []})
        finally:
            db.close()

    def test_changing_the_controlled_flag_is_audited_as_a_warning(self):
        from app.models import AuditLog
        med, _ = self.controlled_med("CTL-FLAG")
        r = self.call("admin", "PUT", f"/api/medicines/{med}", {"controlled_class": ""})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            row = db.query(AuditLog).filter(AuditLog.action == "CONTROLLED_CLASS_CHANGED", AuditLog.entity_id == str(med)).first()
            self.assertIsNotNone(row)
            self.assertEqual(row.severity, "warning")
            self.assertIn("narcotic -> none", row.details)
        finally:
            db.close()

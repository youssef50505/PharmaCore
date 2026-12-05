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

    def test_dispensing_normalizes_arabic_digit_id_and_refuses_blank_text(self):
        med, sale = self.controlled_med("CTL-AR")
        for field in ("prescription_no", "patient_name", "prescriber_name"):
            r = self.call("pharmacist", "POST", "/api/controlled/dispensing", self.body(sale, med, **{field: "  "}))
            self.assertEqual(r.status_code, 422, field)
        r = self.call("pharmacist", "POST", "/api/controlled/dispensing", self.body(sale, med, patient_national_id="٢٩٠٠١٠١١٢٣٤٥٦٧"))
        self.assertEqual(r.status_code, 200, r.text)
        e = self.call("admin", "GET", f"/api/controlled/register?medicine_id={med}").json()["entries"][1]
        self.assertEqual(e["patient_national_id"], NID)

    def test_register_date_edges(self):
        med, sale = self.controlled_med("CTL-DT")
        base = f"/api/controlled/register?medicine_id={med}"
        far = self.call("admin", "GET", base + "&date_to=9999-12-31")
        self.assertEqual(far.status_code, 200, far.text)
        self.assertGreater(far.json()["total"], 0)
        bad = self.call("admin", "GET", base + "&date_from=2026-12-02&date_to=2026-12-01")
        self.assertEqual((bad.status_code, bad.json()["code"]), (400, "date_range_invalid"))
        same = self.call("admin", "GET", base + "&date_from=2026-12-01&date_to=2026-12-01")
        self.assertEqual(same.status_code, 200)

    def test_register_ignores_medicines_that_are_not_controlled(self):
        plain, _ = self.controlled_med("CTL-NONE", cls="")
        r = self.call("admin", "GET", f"/api/controlled/register?medicine_id={plain}")
        self.assertEqual(r.json(), {"total": 0, "entries": [], "unknown_unit_rows": 0, "unknown_unit_row_ids": []})

    def test_register_pages_keep_the_running_balance_from_all_history(self):
        """Paging and the date filter happen in SQL; the balance must still count every earlier movement."""
        med, _ = self.controlled_med("CTL-PAGE")
        db = SessionLocal()
        try:
            base = db.query(StockMovement).filter(StockMovement.medicine_id == med).order_by(StockMovement.id).first()
            for i in range(5):
                db.add(StockMovement(units_per_box=1, medicine_id=med, batch_id=base.batch_id, branch_id=self.branch_id, movement_type="adjustment_in",
                                     quantity_change=1, reference_type="ADJ", reference_id=i))
            db.commit()
        finally:
            db.close()
        full = self.call("admin", "GET", f"/api/controlled/register?medicine_id={med}").json()
        self.assertEqual(full["total"], 7)
        self.assertEqual([x["balance_after"] for x in full["entries"]], [10, 8, 9, 10, 11, 12, 13])
        page = self.call("admin", "GET", f"/api/controlled/register?medicine_id={med}&limit=3&offset=4").json()
        self.assertEqual(page["total"], 7)
        self.assertEqual([x["balance_after"] for x in page["entries"]], [11, 12, 13])
        self.assertEqual([x["movement_id"] for x in page["entries"]], [x["movement_id"] for x in full["entries"][4:]])
        future = self.call("admin", "GET", f"/api/controlled/register?medicine_id={med}&date_from=2999-01-01").json()
        self.assertEqual(future, {"total": 0, "entries": [], "unknown_unit_rows": 0, "unknown_unit_row_ids": []})

    def test_damage_movement_has_a_known_register_kind(self):
        """D45: a controlled drug written off as damage showed the raw movement code 'damage' in the register and its CSV."""
        med, _sale = self.controlled_med("CTL-DMG")
        db = SessionLocal()
        try:
            batch = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med).first().id
        finally:
            db.close()
        r = self.call("admin", "POST", "/api/inventory/adjust", {"medicine_id": med, "branch_id": self.branch_id, "batch_id": batch,
                                                              "movement_type": "damage", "quantity": 1, "reason": "broken ampoule"})
        self.assertEqual(r.status_code, 200, r.text)
        kinds = [x["kind"] for x in self.call("admin", "GET", f"/api/controlled/register?medicine_id={med}").json()["entries"]]
        self.assertEqual(kinds[-1], "damage")
        from app.modules.catalog.api.controlled_api import KIND_AR
        self.assertIn(kinds[-1], KIND_AR)

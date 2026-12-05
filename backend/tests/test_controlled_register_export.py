"""GET /api/controlled/register/export (CSV for inspectors) and the 731-day period cap on the register.
Isolated temporary SQLite database."""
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


class RegisterExportTests(_Base):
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

    def test_register_refuses_a_period_longer_than_two_years(self):
        r = self.call("admin", "GET", "/api/controlled/register?date_from=2024-01-01&date_to=2026-06-01")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "date_range_too_long"))
        ok = self.call("admin", "GET", "/api/controlled/register?date_from=2024-06-01&date_to=2026-06-01")
        self.assertEqual(ok.status_code, 200, ok.text)

    def test_export_is_a_quoted_bom_csv_with_the_register_rows(self):
        med, sale = self.controlled_med("CTL-EXP")
        r = self.call("admin", "GET", f"/api/controlled/register/export?medicine_id={med}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("text/csv", r.headers["content-type"])
        self.assertIn("pharmacore_controlled_register.csv", r.headers["content-disposition"])
        text = r.content.decode("utf-8")
        self.assertTrue(text.startswith("\ufeff"), "CSV must open as UTF-8 in Excel (BOM)")
        lines = text.lstrip("\ufeff").splitlines()
        self.assertEqual(lines[0].replace('"', '').split(","), ["Date", "Medicine", "Class", "Movement", "Qty (tablets)", "Balance after (tablets)",
                                                               "Prescription no", "Patient name", "Patient national ID",
                                                               "Prescriber name", "Prescriber license", "Branch", "Reason", "Missing prescription"])
        self.assertEqual(len(lines), 3)  # header + receipt + sale
        self.assertIn('"CTL-EXP"', lines[1])
        self.assertIn('"sale"', lines[2])
        self.assertIn('"Yes"', lines[2])  # no dispensing recorded yet

    def test_export_respects_missing_only_and_the_recorded_dispensing(self):
        med, sale = self.controlled_med("CTL-EXM")
        body = {"sale_id": sale, "medicine_id": med, "prescription_no": "RX-EXP", "patient_name": "Mona",
                "patient_national_id": NID, "prescriber_name": "Dr Sam"}
        r = self.call("pharmacist", "POST", "/api/controlled/dispensing", body)
        self.assertEqual(r.status_code, 200, r.text)
        text = self.call("admin", "GET", f"/api/controlled/register/export?medicine_id={med}").content.decode("utf-8")
        self.assertIn("RX-EXP", text)
        self.assertIn(NID, text)
        missing = self.call("admin", "GET", f"/api/controlled/register/export?medicine_id={med}&missing_only=true").content.decode("utf-8")
        self.assertIn("No movements in this period", missing)

    def test_export_masks_the_national_id_for_the_inventory_manager(self):
        med, sale = self.controlled_med("CTL-EXI")
        self.call("pharmacist", "POST", "/api/controlled/dispensing",
                  {"sale_id": sale, "medicine_id": med, "prescription_no": "RX-I", "patient_name": "Mona",
                   "patient_national_id": NID, "prescriber_name": "Dr Sam"})
        admin_text = self.call("admin", "GET", f"/api/controlled/register/export?medicine_id={med}").content.decode("utf-8")
        self.assertIn(NID, admin_text)
        # the base fixture has no inventory-manager login, so make one
        from app.core.security import hash_password
        db = SessionLocal()
        try:
            db.add(User(username="invmgr-exp", full_name_en="Inv", full_name_ar="م", email="i@b.c", role="inventory_manager",
                        branch_id=self.branch_id, password_hash=hash_password("inv123"), is_active=True))
            db.commit()
        finally:
            db.close()
        tok = self.c.post("/api/auth/login", json={"username": "invmgr-exp", "password": "inv123"}).json()["access_token"]
        inv_text = self.c.get(f"/api/controlled/register/export?medicine_id={med}",
                              headers={"Authorization": f"Bearer {tok}"}).content.decode("utf-8")
        self.assertNotIn(NID, inv_text)
        self.assertIn("*" * 10 + NID[-4:], inv_text)

    def test_export_sanitizes_spreadsheet_formulas(self):
        med, sale = self.controlled_med("CTL-EXF")
        self.call("pharmacist", "POST", "/api/controlled/dispensing",
                  {"sale_id": sale, "medicine_id": med, "prescription_no": "=1+1", "patient_name": "=HYPERLINK",
                   "patient_national_id": NID, "prescriber_name": "Dr Sam"})
        text = self.call("admin", "GET", f"/api/controlled/register/export?medicine_id={med}").content.decode("utf-8")
        self.assertIn("\"'=1+1\"", text)
        self.assertIn("\"'=HYPERLINK\"", text)

    def test_export_arabic_headers_and_labels(self):
        med, _ = self.controlled_med("CTL-EXA")
        text = self.call("admin", "GET", f"/api/controlled/register/export?medicine_id={med}&lang=ar").content.decode("utf-8")
        first = text.lstrip("\ufeff").splitlines()[0]
        self.assertIn("التاريخ", first)
        self.assertIn("الرقم القومي للمريض", first)
        self.assertIn('"استلام"', text)
        self.assertIn('"مخدر"', text)

    def test_export_is_audited_and_role_gated(self):
        med, _ = self.controlled_med("CTL-EXG")
        self.assertIn(self.call("cashier", "GET", f"/api/controlled/register/export?medicine_id={med}").status_code, (401, 403))
        r = self.call("admin", "GET", f"/api/controlled/register/export?medicine_id={med}")
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            from app.models import AuditLog
            hit = db.query(AuditLog).filter(AuditLog.action == "CONTROLLED_REGISTER_EXPORTED").first()
            self.assertIsNotNone(hit)
        finally:
            db.close()

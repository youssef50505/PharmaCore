"""Tests for Clinical Safety Guardrails, Smart Generics/Alternatives, and GS1 DataMatrix parser."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_clinical_"))
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(TMP / 'clinical.db').as_posix()}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import Depends, FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.modules.catalog.clinical import (
    check_cart_safety,
    normalize_ingredient,
    normalize_strength,
    split_ingredients,
)  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.modules.catalog.gs1 import parse_gs1_barcode  # noqa: E402
from app.models import Branch, Customer, Medicine, MedicineBatch, User  # noqa: E402
from app.modules.catalog.api import clinical_api  # noqa: E402
from app.core.security import branch_scope, create_access_token  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _build_test_app() -> FastAPI:
    test_app = FastAPI()
    test_app.include_router(clinical_api.router, dependencies=[Depends(branch_scope)])
    return test_app


class ClinicalAndAlternativesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            main_branch = db.query(Branch).filter(Branch.is_main == True).first()  # noqa: E712
            maadi_branch = db.query(Branch).filter(Branch.code == "BR-MAD-02").first()
            cls.main_branch_id = main_branch.id
            cls.maadi_branch_id = maadi_branch.id

            # Create dedicated medicines to test exact generics sorting, other_branches, DDIs, and category fallback
            future = clock.today() + timedelta(days=365)

            m_src = Medicine(
                name_en="Amoxil 1g Source",
                name_ar="أموكسيل 1 جم",
                brand_name="Amoxil",
                active_ingredient="Amoxicillin + Clavulanic Acid",
                barcode="6229990000011",
                category="Antibiotics",
                dosage_form="Tablet",
                strength="1000mg",
                purchase_price=110.0,
                selling_price=150.0,
                requires_prescription=True,
                is_active=True,
            )
            m_cheaper_instock = Medicine(
                name_en="Curam 1g",
                name_ar="كيورام 1 جم",
                brand_name="Curam",
                active_ingredient="Clavulanic Acid + Amoxicillin",
                barcode="6229990000028",
                category="Antibiotics",
                dosage_form="Tablet",
                strength="1g",
                purchase_price=70.0,
                selling_price=95.0,
                requires_prescription=True,
                is_active=True,
            )
            m_pricier_instock = Medicine(
                name_en="Megamox 1g",
                name_ar="ميجاموكس 1 جم",
                brand_name="Megamox",
                active_ingredient="Amoxicillin + Clavulanate Potassium",
                barcode="6229990000035",
                category="Antibiotics",
                dosage_form="Tablet",
                strength="1000 mg",
                purchase_price=90.0,
                selling_price=130.0,
                requires_prescription=True,
                is_active=True,
            )
            m_oos_main_instock_maadi = Medicine(
                name_en="E-Moxclav 1g",
                name_ar="إيموكسكلاف 1 جم",
                brand_name="E-Moxclav",
                active_ingredient="Amoxicillin + Clavulanic Acid",
                barcode="6229990000042",
                category="Antibiotics",
                dosage_form="Tablet",
                strength="1000mg",
                purchase_price=50.0,
                selling_price=75.0,
                requires_prescription=True,
                is_active=True,
            )
            m_peer_diff_strength = Medicine(
                name_en="Amoxil 625mg Peer",
                name_ar="أموكسيل 625 مجم",
                brand_name="Amoxil",
                active_ingredient="Amoxicillin + Clavulanic Acid",
                barcode="6229990000059",
                category="Antibiotics",
                dosage_form="Tablet",
                strength="625mg",
                purchase_price=60.0,
                selling_price=85.0,
                requires_prescription=True,
                is_active=True,
            )

            # DDI test medicines
            m_warfarin = Medicine(
                name_en="Marevan 5mg",
                name_ar="ماريفان 5 مجم",
                brand_name="Marevan",
                active_ingredient="Warfarin Sodium",
                barcode="6229990000066",
                category="Anticoagulants",
                dosage_form="Tablet",
                strength="5mg",
                purchase_price=20.0,
                selling_price=30.0,
                requires_prescription=True,
                is_active=True,
            )
            m_sildenafil = Medicine(
                name_en="Viagra 50mg",
                name_ar="فياجرا 50 مجم",
                brand_name="Viagra",
                active_ingredient="Sildenafil Citrate",
                barcode="6229990000073",
                category="Urology",
                dosage_form="Tablet",
                strength="50mg",
                purchase_price=40.0,
                selling_price=60.0,
                requires_prescription=True,
                is_active=True,
            )
            m_nitrate = Medicine(
                name_en="Dinitra 5mg",
                name_ar="دينيترا 5 مجم",
                brand_name="Dinitra",
                active_ingredient="Isosorbide Dinitrate",
                barcode="6229990000080",
                category="Cardiovascular",
                dosage_form="Tablet",
                strength="5mg",
                purchase_price=15.0,
                selling_price=25.0,
                requires_prescription=True,
                is_active=True,
            )
            m_cipro = Medicine(
                name_en="Ciprofar 500mg",
                name_ar="سيبروفار 500 مجم",
                brand_name="Ciprofar",
                active_ingredient="Ciprofloxacin HCl",
                barcode="6229990000097",
                category="Antibiotics",
                dosage_form="Tablet",
                strength="500mg",
                purchase_price=35.0,
                selling_price=50.0,
                requires_prescription=True,
                is_active=True,
            )
            m_calcium = Medicine(
                name_en="Osteocare Calcium",
                name_ar="أوستيوكير كالسيوم",
                brand_name="Osteocare",
                active_ingredient="Calcium Carbonate",
                barcode="6229990000103",
                category="Vitamins",
                dosage_form="Tablet",
                strength="400mg",
                purchase_price=55.0,
                selling_price=80.0,
                requires_prescription=False,
                is_active=True,
            )
            m_pred = Medicine(
                name_en="Hostacortin 5mg",
                name_ar="هوستاكورتين 5 مجم",
                brand_name="Hostacortin",
                active_ingredient="Prednisolone",
                barcode="6229990000110",
                category="Steroids",
                dosage_form="Tablet",
                strength="5mg",
                purchase_price=18.0,
                selling_price=28.0,
                requires_prescription=True,
                is_active=True,
            )
            m_no_ing_1 = Medicine(
                name_en="Herbal Bandage A",
                name_ar="ضمادة أ",
                brand_name="Care",
                active_ingredient="",
                barcode="6229990000127",
                category="First Aid",
                dosage_form="Patch",
                strength="",
                purchase_price=10.0,
                selling_price=20.0,
                requires_prescription=False,
                is_active=True,
            )
            m_no_ing_2 = Medicine(
                name_en="Sterile Gauze B",
                name_ar="شاش معقم ب",
                brand_name="Care",
                active_ingredient="",
                barcode="6229990000134",
                category="First Aid",
                dosage_form="Gauze",
                strength="",
                purchase_price=12.0,
                selling_price=22.0,
                requires_prescription=False,
                is_active=True,
            )

            db.add_all([
                m_src, m_cheaper_instock, m_pricier_instock, m_oos_main_instock_maadi,
                m_peer_diff_strength, m_warfarin, m_sildenafil, m_nitrate,
                m_cipro, m_calcium, m_pred, m_no_ing_1, m_no_ing_2,
            ])
            db.flush()

            db.add_all([
                MedicineBatch(
                    medicine_id=m_cheaper_instock.id, branch_id=cls.main_branch_id,
                    batch_number="CUR-M1", expiry_date=future, quantity=12, initial_quantity=12,
                    purchase_price=70.0, selling_price=95.0, status="active",
                ),
                MedicineBatch(
                    medicine_id=m_pricier_instock.id, branch_id=cls.main_branch_id,
                    batch_number="MEG-M1", expiry_date=future, quantity=8, initial_quantity=8,
                    purchase_price=90.0, selling_price=130.0, status="active",
                ),
                MedicineBatch(
                    medicine_id=m_oos_main_instock_maadi.id, branch_id=cls.maadi_branch_id,
                    batch_number="EMX-M2", expiry_date=future, quantity=25, initial_quantity=25,
                    purchase_price=50.0, selling_price=75.0, status="active",
                ),
                MedicineBatch(
                    medicine_id=m_peer_diff_strength.id, branch_id=cls.main_branch_id,
                    batch_number="AMX625-M1", expiry_date=future, quantity=5, initial_quantity=5,
                    purchase_price=60.0, selling_price=85.0, status="active",
                ),
            ])

            cust_penicillin = Customer(
                name_en="Tariq Mansour",
                name_ar="طارق منصور",
                phone="01099880011",
                allergies="بنسلين (Penicillin)",
                chronic_conditions="قرحة معدة، ربو",
            )
            db.add(cust_penicillin)
            db.commit()

            cls.ids = {
                "src": m_src.id,
                "cheaper": m_cheaper_instock.id,
                "pricier": m_pricier_instock.id,
                "oos_maadi": m_oos_main_instock_maadi.id,
                "peer_625": m_peer_diff_strength.id,
                "warfarin": m_warfarin.id,
                "sildenafil": m_sildenafil.id,
                "nitrate": m_nitrate.id,
                "cipro": m_cipro.id,
                "calcium": m_calcium.id,
                "pred": m_pred.id,
                "no_ing_1": m_no_ing_1.id,
                "no_ing_2": m_no_ing_2.id,
                "panadol": db.query(Medicine).filter(Medicine.barcode == "6221001000014").first().id,
                "comtrex": db.query(Medicine).filter(Medicine.barcode == "6221001000144").first().id,
                "augmentin": db.query(Medicine).filter(Medicine.barcode == "6221001000021").first().id,
                "hibiotic": db.query(Medicine).filter(Medicine.barcode == "6221001000120").first().id,
                "brufen": db.query(Medicine).filter(Medicine.barcode == "6221001000106").first().id,
                "glucophage": db.query(Medicine).filter(Medicine.barcode == "6221001000052").first().id,
                "cust_penicillin": cust_penicillin.id,
            }

            cls.headers = {}
            for uname in ("admin", "pharmacist", "assistant", "delivery", "inventory"):
                u = db.query(User).filter(User.username == uname).first()
                tok = create_access_token(u)
                cls.headers[uname] = {"Authorization": f"Bearer {tok}"}
        finally:
            db.close()

        cls.client = TestClient(_build_test_app())

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_acknowledge_logs_an_audit_row(self):
        from app.models import AuditLog
        body = {"sale_id": 42, "customer_id": None,
                "alerts": [{"code": "drug_interaction", "rule_id": "ddi_x", "severity": "critical", "medicine_ids": [2, 1]},
                            {"code": "duplicate_ingredient", "severity": "warning", "medicine_ids": [1]}]}
        r = self.client.post("/api/clinical/acknowledge", json=body, headers=self.headers["pharmacist"])
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json(), {"logged": True, "alerts": 2})
        db = SessionLocal()
        try:
            row = db.query(AuditLog).filter(AuditLog.action == "CLINICAL_ALERT_ACK").order_by(AuditLog.id.desc()).first()
            self.assertIsNotNone(row, "the acknowledgement must land in the audit log")
            self.assertEqual((row.entity_type, row.entity_id, row.severity), ("sale", "42", "warning"))
            self.assertIn("drug_interaction", row.details)
            self.assertIn("duplicate_ingredient", row.details)
            self.assertIn("1,2", row.details)  # medicine ids, sorted and de-duplicated
        finally:
            db.close()

    def test_acknowledge_without_a_sale_still_logs_with_info_severity(self):
        from app.models import AuditLog
        body = {"context": "customer_profile", "alerts": [{"code": "allergy_match", "severity": "info", "medicine_ids": []}]}
        r = self.client.post("/api/clinical/acknowledge", json=body, headers=self.headers["assistant"])
        self.assertEqual(r.status_code, 201, r.text)
        db = SessionLocal()
        try:
            row = db.query(AuditLog).filter(AuditLog.action == "CLINICAL_ALERT_ACK").order_by(AuditLog.id.desc()).first()
            self.assertEqual((row.entity_type, row.entity_id, row.severity), ("clinical_check", "", "info"))
            self.assertIn("customer_profile", row.details)
        finally:
            db.close()

    def test_acknowledge_validation_and_roles(self):
        self.assertEqual(
            self.client.post("/api/clinical/acknowledge", json={"sale_id": 1, "alerts": []}, headers=self.headers["pharmacist"]).status_code, 422)
        self.assertEqual(
            self.client.post("/api/clinical/acknowledge", json={"sale_id": 1, "alerts": [{"code": "x", "severity": "info"}]},
                               headers=self.headers["delivery"]).status_code, 403)
        self.assertEqual(
            self.client.post("/api/clinical/acknowledge", json={"sale_id": 1, "alerts": [{"code": "x", "severity": "info"}]}).status_code, 401)

    def test_normalization_helpers(self):
        self.assertEqual(
            normalize_ingredient("Amoxicillin + Clavulanic Acid"),
            normalize_ingredient("Clavulanate Potassium + Amoxicillin Trihydrate"),
        )
        self.assertEqual(normalize_strength("1 g"), "1000mg")
        self.assertEqual(normalize_strength("1000 mg"), "1000mg")
        self.assertEqual(split_ingredients("Calcium Carbonate"), ["calcium"])
        self.assertEqual(split_ingredients("Diclofenac Potassium"), ["diclofenac"])

    def test_alternatives_sorting_other_branches_and_peers(self):
        r = self.client.get(
            f"/api/clinical/alternatives/{self.ids['src']}?branch_id={self.main_branch_id}",
            headers=self.headers["admin"],
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()

        exact_ids = [x["id"] for x in data["exact_generics"]]
        # Cheaper in-stock (95) before pricier in-stock (130), and out-of-stock-here (75) after in-stock!
        self.assertIn(self.ids["cheaper"], exact_ids)
        self.assertIn(self.ids["pricier"], exact_ids)
        self.assertIn(self.ids["oos_maadi"], exact_ids)
        self.assertLess(exact_ids.index(self.ids["cheaper"]), exact_ids.index(self.ids["pricier"]))
        self.assertLess(exact_ids.index(self.ids["pricier"]), exact_ids.index(self.ids["oos_maadi"]))

        oos_item = next(x for x in data["exact_generics"] if x["id"] == self.ids["oos_maadi"])
        self.assertEqual(oos_item["available_boxes"], 0)
        self.assertTrue(any(b["branch_id"] == self.maadi_branch_id and b["available_boxes"] == 25 for b in oos_item["other_branches"]))

        peer_ids = [x["id"] for x in data["therapeutic_peers"]]
        self.assertIn(self.ids["peer_625"], peer_ids)

        # Category fallback when active_ingredient is empty
        r_cat = self.client.get(
            f"/api/clinical/alternatives/{self.ids['no_ing_1']}",
            headers=self.headers["admin"],
        )
        self.assertEqual(r_cat.status_code, 200)
        self.assertIn(self.ids["no_ing_2"], [x["id"] for x in r_cat.json()["therapeutic_peers"]])

    def test_cost_hidden_from_assistant_visible_to_admin_and_pharmacist(self):
        r_ast = self.client.get(f"/api/clinical/alternatives/{self.ids['src']}", headers=self.headers["assistant"])
        self.assertEqual(r_ast.status_code, 200, r_ast.text)
        body_ast = r_ast.json()
        self.assertNotIn("purchase_price", body_ast["source"])
        for item in body_ast["exact_generics"] + body_ast["therapeutic_peers"]:
            self.assertNotIn("purchase_price", item)

        r_ph = self.client.get(f"/api/clinical/alternatives/{self.ids['src']}", headers=self.headers["pharmacist"])
        self.assertEqual(r_ph.status_code, 200)
        self.assertIn("purchase_price", r_ph.json()["source"])

        r_gs1_ast = self.client.get("/api/clinical/parse-gs1?code=6221001000014", headers=self.headers["assistant"])
        self.assertEqual(r_gs1_ast.status_code, 200)
        self.assertIsNotNone(r_gs1_ast.json()["medicine"])
        self.assertNotIn("purchase_price", r_gs1_ast.json()["medicine"])

    def test_delivery_blocked_403_and_unauth_401_and_branch_scope(self):
        # Unauthenticated -> 401
        self.assertEqual(self.client.get(f"/api/clinical/alternatives/{self.ids['src']}").status_code, 401)
        self.assertEqual(self.client.post("/api/clinical/check", json={"medicine_ids": []}).status_code, 401)
        self.assertEqual(self.client.get("/api/clinical/parse-gs1?code=123").status_code, 401)

        # Delivery role -> 403 on all clinical routes
        self.assertEqual(
            self.client.get(f"/api/clinical/alternatives/{self.ids['src']}", headers=self.headers["delivery"]).status_code,
            403,
        )
        self.assertEqual(
            self.client.post("/api/clinical/check", json={"medicine_ids": [self.ids["src"]]}, headers=self.headers["delivery"]).status_code,
            403,
        )
        self.assertEqual(
            self.client.get("/api/clinical/parse-gs1?code=6221001000014", headers=self.headers["delivery"]).status_code,
            403,
        )

        # Non-owner in Maadi cannot query Main branch alternatives
        r_cross = self.client.get(
            f"/api/clinical/alternatives/{self.ids['src']}?branch_id={self.main_branch_id}",
            headers=self.headers["inventory"],
        )
        self.assertEqual(r_cross.status_code, 403)

    def test_duplicate_ingredient_alerts(self):
        # Paracetamol in Panadol Extra + Comtrex -> critical duplicate
        r = self.client.post(
            "/api/clinical/check",
            json={"medicine_ids": [self.ids["panadol"], self.ids["comtrex"]]},
            headers=self.headers["pharmacist"],
        )
        self.assertEqual(r.status_code, 200, r.text)
        alerts = r.json()["alerts"]
        dup = [a for a in alerts if a["code"] == "duplicate_ingredient"]
        self.assertTrue(dup)
        self.assertEqual(dup[0]["severity"], "critical")
        self.assertCountEqual(dup[0]["medicine_ids"], [self.ids["panadol"], self.ids["comtrex"]])

        # Augmentin + Hibiotic -> warning duplicate (Amoxicillin + Clavulanic Acid)
        r2 = self.client.post(
            "/api/clinical/check",
            json={"medicine_ids": [self.ids["augmentin"], self.ids["hibiotic"]]},
            headers=self.headers["assistant"],
        )
        self.assertEqual(r2.status_code, 200)
        dup2 = [a for a in r2.json()["alerts"] if a["code"] == "duplicate_ingredient"]
        self.assertEqual(len(dup2), 2)
        self.assertTrue(all(a["severity"] == "warning" for a in dup2))

        # Passing the same medicine twice must NOT emit duplicate_ingredient
        r3 = self.client.post(
            "/api/clinical/check",
            json={"medicine_ids": [self.ids["panadol"], self.ids["panadol"]]},
            headers=self.headers["assistant"],
        )
        self.assertEqual([a for a in r3.json()["alerts"] if a["code"] == "duplicate_ingredient"], [])

    def test_setting_turns_hints_off_and_notice_is_returned(self):
        from app.models import SystemSetting
        body = {"medicine_ids": [self.ids["panadol"], self.ids["comtrex"]]}
        r = self.client.post("/api/clinical/check", json=body, headers=self.headers["pharmacist"])
        self.assertTrue(r.json()["enabled"])
        self.assertEqual(r.json()["review_status"], "pending_pharmacist_review")
        self.assertTrue(r.json()["notice_en"])
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "clinical_alerts_enabled").first()
            if row is None:
                row = SystemSetting(key="clinical_alerts_enabled", value="0")
                db.add(row)
            else:
                row.value = "0"
            db.commit()
            r = self.client.post("/api/clinical/check", json=body, headers=self.headers["pharmacist"])
            self.assertEqual(r.status_code, 200)
            self.assertFalse(r.json()["enabled"])
            self.assertEqual(r.json()["alerts"], [])
            row.value = "1"
            db.commit()
        finally:
            db.close()

    def test_warfarin_ibuprofen_and_other_ddis(self):
        r = self.client.post(
            "/api/clinical/check",
            json={"medicine_ids": [self.ids["warfarin"], self.ids["brufen"]]},
            headers=self.headers["pharmacist"],
        )
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        ddis = [a for a in body["alerts"] if a["code"] == "drug_interaction"]
        self.assertEqual(len(ddis), 1)
        self.assertEqual(ddis[0]["severity"], "critical")
        self.assertCountEqual(ddis[0]["medicine_ids"], [self.ids["warfarin"], self.ids["brufen"]])
        self.assertGreaterEqual(body["summary"]["critical"], 1)

        # Sildenafil + Nitrate -> critical; Cipro + Calcium -> warning; Metformin + Prednisolone -> info
        r2 = self.client.post(
            "/api/clinical/check",
            json={
                "medicine_ids": [
                    self.ids["sildenafil"],
                    self.ids["nitrate"],
                    self.ids["cipro"],
                    self.ids["calcium"],
                    self.ids["glucophage"],
                    self.ids["pred"],
                ]
            },
            headers=self.headers["pharmacist"],
        )
        self.assertEqual(r2.status_code, 200)
        ddis2 = [a for a in r2.json()["alerts"] if a["code"] == "drug_interaction"]
        severities = {a["severity"] for a in ddis2}
        self.assertEqual(severities, {"critical", "warning", "info"})

    def test_customer_penicillin_allergy_and_chronic_conditions(self):
        r = self.client.post(
            "/api/clinical/check",
            json={
                "medicine_ids": [self.ids["augmentin"], self.ids["brufen"]],
                "customer_id": self.ids["cust_penicillin"],
            },
            headers=self.headers["pharmacist"],
        )
        self.assertEqual(r.status_code, 200, r.text)
        alerts = r.json()["alerts"]
        codes = {a["code"] for a in alerts}
        self.assertIn("allergy_conflict", codes)
        self.assertIn("chronic_conflict", codes)
        self.assertIn("rx_required", codes)

        allergy = next(a for a in alerts if a["code"] == "allergy_conflict")
        self.assertEqual(allergy["severity"], "critical")
        self.assertIn(self.ids["augmentin"], allergy["medicine_ids"])

    def test_gs1_datamatrix_parsing_and_endpoint(self):
        # Backend helper unit checks
        raw_fnc1 = "]d201062210010000141727120010LOT99\x1d21SN12345"
        parsed = parse_gs1_barcode(raw_fnc1)
        self.assertTrue(parsed["is_gs1"])
        self.assertEqual(parsed["gtin"], "06221001000014")
        self.assertEqual(parsed["ean13"], "6221001000014")
        self.assertEqual(parsed["expiry_date"], "2027-12-31")
        self.assertEqual(parsed["batch_number"], "LOT99")
        self.assertEqual(parsed["serial_number"], "SN12345")
        self.assertFalse(parsed["is_expired"])

        # Leap year Feb 00 -> Feb 29
        leap = parse_gs1_barcode("(01)06221001000014(17)240200(10)LEAP")
        self.assertEqual(leap["expiry_date"], "2024-02-29")
        self.assertTrue(leap["is_expired"])

        # Plain EAN-13 passthrough
        plain = parse_gs1_barcode("6221001000014")
        self.assertFalse(plain["is_gs1"])
        self.assertEqual(plain["ean13"], "6221001000014")

        # API endpoint matches seeded Panadol Extra by extracted EAN-13
        r = self.client.get(
            "/api/clinical/parse-gs1",
            params={"code": raw_fnc1},
            headers=self.headers["admin"],
        )
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body["is_gs1"])
        self.assertIsNotNone(body["medicine"])
        self.assertEqual(body["medicine"]["id"], self.ids["panadol"])
        self.assertIn("purchase_price", body["medicine"])

    def test_pure_check_cart_safety_empty(self):
        self.assertEqual(check_cart_safety([], None), [])

    def test_alternatives_sql_prefilter_matches_synonyms_and_skips_unrelated_batches(self):
        from sqlalchemy import event

        sql_statements: list[str] = []

        def _record(_conn, _cursor, statement, _params, _ctx, _many):
            sql_statements.append(statement)

        event.listen(engine, "before_cursor_execute", _record)
        try:
            r = self.client.get(
                f"/api/clinical/alternatives/{self.ids['src']}",
                headers=self.headers["admin"],
            )
        finally:
            event.remove(engine, "before_cursor_execute", _record)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        # Megamox uses "Clavulanate Potassium" (synonym of Clavulanic Acid) and must still be found via SQL prefilter
        exact_ids = {item["id"] for item in body["exact_generics"]}
        self.assertIn(self.ids["pricier"], exact_ids)
        # Verify the candidates query applied a WHERE LIKE + LIMIT filter instead of loading the entire catalog
        med_queries = [s for s in sql_statements if "FROM medicines" in s and "LIKE" in s.upper()]
        self.assertTrue(med_queries, f"Expected SQL LIKE pre-filter on medicines, got: {sql_statements}")
        self.assertTrue(any("LIMIT" in s.upper() for s in med_queries), med_queries)


if __name__ == "__main__":
    unittest.main()

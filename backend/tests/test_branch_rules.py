"""Branch creation and transfer rules: duplicate code, phone format, inactive branches, last active branch (Arabic messages)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_branchrules_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bu.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class BranchRulesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.main = db.query(Branch).filter(Branch.is_main == True).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def post(self, **kw):
        body = {"name_en": "Temp", "name_ar": "مؤقت", "code": "TMP-1"}
        body.update(kw)
        return self.c.post("/api/branches", headers=self.h, json=body)

    def test_a_duplicate_code_any_case_gets_arabic_message(self):
        self.assertEqual(self.post(code="TMP-1", name_en="One", name_ar="واحد").status_code, 200)
        r = self.post(code="tmp-1", name_en="Two", name_ar="اتنين")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["detail"], "كود الفرع مستخدم بالفعل.")

    def test_c_phone_validation(self):
        self.assertEqual(self.post(code="TMP-4", name_en="Four", name_ar="أربعة", phone="abc").status_code, 422)
        self.assertEqual(self.post(code="TMP-5", name_en="Five", name_ar="خمسة", phone="٠١٠٠١٢٣٤٥٦٧").status_code, 200)
        self.assertEqual(self.post(code="TMP-6", name_en="Six", name_ar="ستة", phone="").status_code, 200)

    def test_d_transfer_same_unknown_or_inactive_branch(self):
        body = {"from_branch_id": self.main, "to_branch_id": self.main, "medicine_id": 1, "quantity": 1}
        r = self.c.post("/api/branches/transfers", headers=self.h, json=body)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "لازم فرع المصدر يختلف عن فرع الوجهة."))
        r = self.c.post("/api/branches/transfers", headers=self.h, json={**body, "to_branch_id": 99999})
        self.assertEqual(r.status_code, 404)
        bid = self.post(code="TMP-7", name_en="Seven", name_ar="سبعة").json()["id"]
        self.c.patch(f"/api/branches/{bid}", headers=self.h, json={"is_active": False})
        r = self.c.post("/api/branches/transfers", headers=self.h, json={**body, "to_branch_id": bid})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "لا يمكن التحويل من أو إلى فرع موقوف."))

    def test_e_last_active_branch_cannot_be_deactivated(self):
        db = SessionLocal()
        try:
            keep = db.query(Branch).filter(Branch.is_main == False).order_by(Branch.id).first()
            keep_id = keep.id
            for b in db.query(Branch).all():
                b.is_active = b.id == keep_id
            db.commit()
        finally:
            db.close()
        r = self.c.patch(f"/api/branches/{keep_id}", headers=self.h, json={"is_active": False})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "لا يمكن إيقاف آخر فرع نشط."))


if __name__ == "__main__":
    unittest.main()

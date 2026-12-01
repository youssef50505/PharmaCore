"""Every medicines endpoint x every role (incl. retired role names still stored on old accounts)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_medrole_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'm.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, User  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

PW = "pw12345678"
ROLES = ["admin", "pharmacist", "assistant", "delivery", "cashier", "shift_manager", "inventory_manager"]


class MedicinesRoleMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        seed_database(db)
        cls.branch = db.query(User).filter(User.username == "admin").first().branch_id
        for r in ROLES[1:]:
            db.add(User(username="t_"+r, full_name_en=r, full_name_ar=r, password_hash=hash_password(PW), role=r,
                        branch_id=cls.branch, is_active=True))
        db.commit()
        m = db.query(Medicine).first()
        cls.mid, cls.barcode = m.id, m.barcode
        db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for r in ROLES:
            pw = "admin123" if r == "admin" else PW
            res = cls.c.post("/api/auth/login", json={"username": r if r == "admin" else "t_"+r, "password": pw})
            assert res.status_code == 200, res.text
            cls.h[r] = {"Authorization": f"Bearer {res.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, **kw):
        return self.c.request(method, path, headers=self.h[role], **kw)

    def test_print_matrix(self):
        mid = self.mid
        eps = [
            ("GET", "/api/medicines", {}), ("GET", f"/api/medicines/barcode/{self.barcode}", {}),
            ("GET", "/api/medicines/export/csv", {}), ("GET", f"/api/medicines/{mid}/history", {}),
            ("GET", f"/api/medicines/{mid}/image", {}),
            ("PUT", f"/api/medicines/{mid}/image", {"json": {}}), ("DELETE", f"/api/medicines/{mid}/image", {}),
            ("POST", "/api/medicines/import/csv", {"files": {"file": ("a.csv", b"x")}}),
            ("POST", "/api/medicines", {"json": {}}), ("PUT", f"/api/medicines/{mid}", {"json": {}}),
            ("DELETE", f"/api/medicines/{mid}", {}), ("POST", "/api/medicines/batches", {"json": {}}),
            ("GET", f"/api/catalog/medicines/{mid}/price-history", {}), ("GET", "/api/catalog/import/template/medicines", {}),
            ("GET", f"/api/clinical/alternatives/{mid}", {}), ("GET", "/api/clinical/dataset", {}),
            ("GET", f"/api/clinical/lasa/{mid}", {}), ("GET", "/api/controlled/register", {}),
        ]
        print()
        print("%-6s %-42s " % ("", "") + " ".join("%-6s" % r[:6] for r in ROLES))
        for m, p, kw in eps:
            row = []
            for r in ROLES:
                row.append("%-6s" % self.call(r, m, p, **kw).status_code)
            print("%-6s %-42s " % (m, p) + " ".join(row))
        # cost visibility
        for r in ROLES:
            it = self.call(r, "GET", "/api/medicines").json()
            it = it if isinstance(it, list) else it.get("items", [])
            print(r, "list cost field:", "purchase_price" in (it[0] if it else {}),
                  "| csv cost col:", "purchase_price" in self.call(r, "GET", "/api/medicines/export/csv").text.splitlines()[0],
                  "| history unit_cost:", any("unit_cost" in x for x in self.call(r, "GET", f"/api/medicines/{mid}/history").json()))
        mid = self.mid
        for r in ("delivery",):
            for path in ("/api/medicines", f"/api/medicines/barcode/{self.barcode}", "/api/medicines/export/csv", f"/api/medicines/{mid}/history"):
                self.assertEqual(self.call(r, "GET", path).status_code, 403, (r, path))
        for r in ("assistant", "cashier"):
            self.assertNotIn("purchase_price", self.call(r, "GET", "/api/medicines/export/csv").text.splitlines()[0])
        self.assertEqual(self.c.get("/api/medicines").status_code, 401)
        print("anon image:", self.c.get(f"/api/medicines/{mid}/image").status_code,
              "anon list:", self.c.get("/api/medicines").status_code)

if __name__ == "__main__":
    unittest.main()

"""Undo of a contacts import run: deletes only the created unreferenced rows, lists the kept ones."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ctundo_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ctundo.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Customer, Sale, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402


def csv_for(tag: str) -> str:
    return f"name_en,name_ar,phone\nUndo {tag} A,شخص {tag},0107{tag}0001\nUndo {tag} B,تنين {tag},0107{tag}0002\n"


class ContactsImportUndoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)
        for k in ("admin", "pharmacist"):
            sec.clear_failed_logins(f"login:{k}")
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        from app.core.guards import export_guard
        export_guard.reset()

    def _import(self, data, kind="customers"):
        r = self.c.post(f"/api/contacts/import/{kind}/preview", files={"file": ("c.csv", data, "text/csv")}, headers=self.h["admin"])
        assert r.status_code == 200, r.text
        sha = r.json()["file_sha256"]
        r = self.c.post(f"/api/contacts/import/{kind}/apply", files={"file": ("c.csv", data, "text/csv")},
                        data={"expected_sha256": sha}, headers=self.h["admin"])
        assert r.status_code == 200, r.text
        return r.json()["run_id"]

    def _phones(self, tag):
        with SessionLocal() as db:
            return db.query(Customer).filter(Customer.phone.like(f"0107{tag}%")).all()

    def test_undo_deletes_created_unreferenced_rows(self):
        run_id = self._import(csv_for("111"))
        self.assertEqual(len(self._phones("111")), 2)
        r = self.c.post(f"/api/contacts/import/runs/{run_id}/undo", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        rep = r.json()
        self.assertEqual(rep["deleted"], 2)
        self.assertEqual(rep["kept"], [])
        self.assertEqual(len(self._phones("111")), 0)

    def test_undo_is_idempotent(self):
        run_id = self._import(csv_for("222"))
        self.c.post(f"/api/contacts/import/runs/{run_id}/undo", headers=self.h["admin"])
        r = self.c.post(f"/api/contacts/import/runs/{run_id}/undo", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["deleted"], 0)
        self.assertEqual(r.json()["already_gone"], 2)

    def test_referenced_row_is_kept_and_listed(self):
        run_id = self._import(csv_for("333"))
        with SessionLocal() as db:
            cust = db.query(Customer).filter(Customer.phone == "01073330001").first()
            branch = db.query(Branch).first()
            cashier = db.query(User).filter(User.username == "admin").first()
            db.add(Sale(invoice_number="UNDO-REF-1", branch_id=branch.id, customer_id=cust.id, cashier_id=cashier.id,
                        status="completed", total_amount=0, amount_paid=0, payment_method="cash"))
            db.commit()
        r = self.c.post(f"/api/contacts/import/runs/{run_id}/undo", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        rep = r.json()
        self.assertEqual(rep["deleted"], 1)
        self.assertEqual(len(rep["kept"]), 1)
        self.assertEqual(rep["kept"][0]["references"], ["sales"])
        with SessionLocal() as db:
            self.assertIsNotNone(db.query(Customer).filter(Customer.phone == "01073330001").first())
            self.assertIsNone(db.query(Customer).filter(Customer.phone == "01073330002").first())

    def test_undo_requires_admin(self):
        run_id = self._import(csv_for("444"))
        r = self.c.post(f"/api/contacts/import/runs/{run_id}/undo", headers=self.h["pharmacist"])
        self.assertEqual(r.status_code, 403)
        self.assertEqual(len(self._phones("444")), 2)

    def test_unknown_run_404(self):
        r = self.c.post("/api/contacts/import/runs/999999/undo", headers=self.h["admin"])
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["detail"]["code"], "unknown_run")


if __name__ == "__main__":
    unittest.main()

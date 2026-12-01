"""A supplier return sent twice with the same Idempotency-Key makes one credit note and moves stock once."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retidem_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import MedicineBatch, Supplier, SupplierCreditNote  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SupplierReturnIdempotencyTests(unittest.TestCase):
    def test_same_key_replays_and_no_key_still_works(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            sid = db.query(Supplier).order_by(Supplier.id).first().id
            b = db.query(MedicineBatch).filter(MedicineBatch.quantity >= 6, MedicineBatch.status == "active").first()
            b.supplier_id, bid, q0 = sid, b.id, b.quantity
            db.commit()
        c = TestClient(app)
        t = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        h = {"Authorization": "Bearer " + t}
        body = {"batch_id": bid, "quantity": 2, "reason": "damaged"}
        a = c.post(f"/api/suppliers/{sid}/returns", headers={**h, "Idempotency-Key": "ret-1"}, json=body)
        r = c.post(f"/api/suppliers/{sid}/returns", headers={**h, "Idempotency-Key": "ret-1"}, json=body)
        self.assertEqual((a.status_code, r.status_code), (200, 200), (a.text, r.text))
        self.assertEqual(a.json(), r.json())
        self.assertEqual(r.headers.get("idempotent-replayed"), "true")
        with SessionLocal() as db:
            self.assertEqual(db.query(SupplierCreditNote).filter(SupplierCreditNote.supplier_id == sid).count(), 1)
            self.assertEqual(db.get(MedicineBatch, bid).quantity, q0 - 2)
        # no header: the request runs as before, so a deliberate second return still works
        n = c.post(f"/api/suppliers/{sid}/returns", headers=h, json=body)
        self.assertEqual(n.status_code, 200, n.text)
        with SessionLocal() as db:
            self.assertEqual(db.get(MedicineBatch, bid).quantity, q0 - 4)
        engine.dispose()


if __name__ == "__main__":
    unittest.main()

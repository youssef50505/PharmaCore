"""Medicines, suppliers, customers: stale If-Match is refused with 412, fresh accepted, no header keeps working, simultaneous saves: one wins."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_teametag_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bu.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


_SEQ = [0]


def _next_id() -> int:
    """A counter, not `hash(name)`: Python randomises string hashing per process, so two names could share a number
    and the test would fail for a reason nobody can reproduce (#2586)."""
    _SEQ[0] += 1
    return _SEQ[0]



class TeammateEtagTests(unittest.TestCase):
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

    def meds(self):
        return {m["id"]: m for m in self.c.get("/api/medicines", headers=self.h).json()}

    def _race(self, url, make_body, tag):
        import threading
        codes = []

        def save(n):
            codes.append(self.c.put(url, headers={**self.h, "If-Match": tag}, json=make_body(n)).status_code)

        ts = [threading.Thread(target=save, args=(i,)) for i in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(codes), [200] + [412] * 5)

    # ---- medicines
    def test_medicine_stale_write_refused_fresh_accepted_and_stock_does_not_conflict(self):
        m = next(iter(self.meds().values()))
        self.assertRegex(m["etag"], r'^"[0-9a-f]{16}"$')
        r1 = self.c.put(f"/api/medicines/{m['id']}", headers={**self.h, "If-Match": m["etag"]}, json={"manufacturer": "A"})
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertNotEqual(r1.json()["etag"], m["etag"])
        r2 = self.c.put(f"/api/medicines/{m['id']}", headers={**self.h, "If-Match": m["etag"]}, json={"manufacturer": "B"})
        self.assertEqual(r2.status_code, 412, r2.text)
        self.assertEqual(self.meds()[m["id"]]["manufacturer"], "A")
        self.assertEqual(self.c.put(f"/api/medicines/{m['id']}", headers={**self.h, "If-Match": r1.json()["etag"]}, json={"manufacturer": "C"}).status_code, 200)

    def test_medicine_without_header_and_deactivate(self):
        m = list(self.meds().values())[1]
        self.assertEqual(self.c.put(f"/api/medicines/{m['id']}", headers=self.h, json={"strength": "1g"}).status_code, 200)
        cur = self.meds()[m["id"]]["etag"]
        self.assertEqual(self.c.delete(f"/api/medicines/{m['id']}", headers={**self.h, "If-Match": '"0000000000000000"'}).status_code, 412)
        self.assertTrue(self.meds().get(m["id"]))
        self.assertEqual(self.c.delete(f"/api/medicines/{m['id']}", headers={**self.h, "If-Match": cur}).status_code, 200)

    def test_simultaneous_medicine_saves_only_one_wins(self):
        m = list(self.meds().values())[2]
        self._race(f"/api/medicines/{m['id']}", lambda n: {"manufacturer": f"Race {n}"}, m["etag"])

    # ---- suppliers
    def test_supplier_stale_refused_fresh_accepted(self):
        s = self.c.get("/api/suppliers", headers=self.h).json()[0]
        r1 = self.c.put(f"/api/suppliers/{s['id']}", headers={**self.h, "If-Match": s["etag"]}, json={"phone": "01011112222"})
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertEqual(self.c.put(f"/api/suppliers/{s['id']}", headers={**self.h, "If-Match": s["etag"]}, json={"phone": "01033334444"}).status_code, 412)
        self.assertEqual(self.c.put(f"/api/suppliers/{s['id']}", headers={**self.h, "If-Match": r1.json()["etag"]}, json={"phone": "01055556666"}).status_code, 200)
        self.assertEqual(self.c.put(f"/api/suppliers/{s['id']}", headers=self.h, json={"address": "x"}).status_code, 200)

    def test_simultaneous_supplier_saves_only_one_wins(self):
        s = self.c.get("/api/suppliers", headers=self.h).json()[1]
        self._race(f"/api/suppliers/{s['id']}", lambda n: {"address": f"Race {n}"}, s["etag"])

    # ---- customers
    def new_customer(self, name):
        r = self.c.post("/api/customers", headers=self.h, json={"name_en": name, "name_ar": name, "phone": "0100" + str(_next_id()).zfill(7), "address": "Cairo"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def customer(self, cid):
        return next(c for c in self.c.get("/api/customers", headers=self.h).json() if c["id"] == cid)

    def test_customer_stale_refused_fresh_accepted_debt_does_not_change_tag(self):
        cid = self.new_customer("Etag One")
        c0 = self.customer(cid)
        r1 = self.c.put(f"/api/customers/{cid}", headers={**self.h, "If-Match": c0["etag"]}, json={"notes": "first"})
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertEqual(self.c.put(f"/api/customers/{cid}", headers={**self.h, "If-Match": c0["etag"]}, json={"notes": "second"}).status_code, 412)
        self.assertEqual(self.customer(cid)["notes"], "first")
        tag = r1.json()["etag"]
        self.assertEqual(self.c.put(f"/api/customers/{cid}", headers={**self.h, "If-Match": tag}, json={"debt_balance": 50}).status_code, 200)
        self.assertEqual(self.customer(cid)["etag"], tag)  # debt moves with sales: it must not raise false conflicts
        self.assertEqual(self.c.put(f"/api/customers/{cid}", headers=self.h, json={"address": "x"}).status_code, 200)

    def test_simultaneous_customer_saves_only_one_wins(self):
        cid = self.new_customer("Etag Race")
        self._race(f"/api/customers/{cid}", lambda n: {"notes": f"Race {n}"}, self.customer(cid)["etag"])


if __name__ == "__main__":
    unittest.main()

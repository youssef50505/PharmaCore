"""Every sale carries an open drawer session belonging to the cashier who made it.

The attribution layer stamps `Sale.session_id` from the token's `sid` claim, and the login token carries no `sid`, so
a sale made before a session was started recorded `session_id = NULL` - the money reached the shift's expected cash
and by_person was right, but the session link was missing. A sale is never refused for that (the drawer guard has
already passed and the till must sell); the first sale opens the session instead. The shift's members and the
by-person attribution are left as they are. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_salesession_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ss.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from sqlalchemy import func  # noqa: E402

from app.models import Medicine, MedicineBatch, Sale, Shift, ShiftMember, WorkSession  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SaleSessionNeverNullTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="SESS-A", name_ar="SESS-A", barcode="SESS-A", purchase_price=10,
                           selling_price=30, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="SESS-B", quantity=100,
                                 purchase_price=10, selling_price=30,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med_id = med.id
            cls.baseline = db.query(func.max(Sale.id)).scalar() or 0  # the demo seed's own sales have no session
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h, cls.uid = {}, {}
        for name, (user, pwd) in {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": user, "password": pwd})
            assert r.status_code == 200, r.text
            cls.h[name] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            cls.uid[name] = cls.c.get("/api/auth/me", headers=cls.h[name]).json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            for shift in db.query(Shift).filter(Shift.status == "open").all():
                self.c.post(f"/api/shifts/{shift.id}/close", headers=self.h["admin"],
                            json={"counted_cash": 0, "difference_reason": "cleanup", "notes": "",
                                  "close_reason": "cleanup between cases"})
        finally:
            db.close()

    def _open_by_admin(self, name):
        reg = self.c.post("/api/registers", headers=self.h["admin"], json={"branch_id": 1, "name": name}).json()["id"]
        r = self.c.post("/api/shifts/open", headers=self.h["admin"],
                        json={"branch_id": 1, "opening_cash": 100, "register_id": reg})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def _sell(self, who="cashier"):
        r = self.c.post("/api/sales", headers=self.h[who],
                        json={"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                              "items": [{"medicine_id": self.med_id, "unit": "box", "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_cashier_outside_the_shift_sells_and_the_sale_carries_their_session(self):
        shift_id = self._open_by_admin("Sess Other")
        sale = self._sell("cashier")  # the cashier is not a member of the admin's shift
        db = SessionLocal()
        try:
            row = db.query(Sale).filter(Sale.invoice_number == sale["invoice_number"]).one()
            self.assertIsNotNone(row.session_id, "a sale never records a null session")
            self.assertEqual(row.shift_id, shift_id, "the money still belongs to that drawer")
            session = db.query(WorkSession).filter(WorkSession.id == row.session_id).one()
            self.assertEqual(session.user_id, self.uid["cashier"], "the session belongs to the cashier")
            self.assertEqual(session.status, "open")
            # the members list is left as it was: nobody was added to the shift by selling
            self.assertEqual(db.query(ShiftMember).filter(ShiftMember.shift_id == shift_id).count(), 1)
        finally:
            db.close()

    def test_the_second_sale_reuses_the_session_it_opened(self):
        self._open_by_admin("Sess Twice")
        self._sell("cashier")
        self._sell("cashier")
        db = SessionLocal()
        try:
            ids = [r.session_id for r in db.query(Sale).filter(Sale.id > self.baseline).order_by(Sale.id).all()]
            self.assertNotIn(None, ids)
            self.assertEqual(len(set(ids)), 1, "one session covers the cashier's sales, not one per sale")
        finally:
            db.close()

    def test_a_cashier_working_in_their_own_session_keeps_it(self):
        shift_id = self._open_by_admin("Sess Own")
        sale = self._sell("cashier")
        db = SessionLocal()
        try:
            made = db.query(Sale).filter(Sale.invoice_number == sale["invoice_number"]).one()
            again = db.query(WorkSession).filter(WorkSession.user_id == self.uid["cashier"],
                                                 WorkSession.status == "open").count()
            self.assertEqual(again, 1, "exactly one open session for the cashier")
            self.assertEqual(made.shift_id, shift_id)
        finally:
            db.close()

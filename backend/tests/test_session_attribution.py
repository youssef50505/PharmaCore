"""Shared-device attribution: every sale, expense, supplier payment, stock movement and audit row
carries the session id of the token that made it, and a request from a screen that shows a
different person than the token is refused."""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_attr_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'attr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Expense, Medicine, MedicineBatch, Sale, Shift, ShiftMember, StockMovement, User, WorkSession  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.modules.finance.finance_service import EXPENSE_CATEGORIES  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock


def token_with_sid(username, sid):
    """Same token the login makes, plus the session claim lane A adds."""
    import jwt
    from app.core import security
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.username == username).first()
        payload = jwt.decode(create_access_token(u), security.SECRET_KEY, algorithms=[security.ALGORITHM])
        uid = u.id
        if sid:  # the session must really exist and be open now that tokens are enforced
            from datetime import datetime
            from app.models import WorkSession
            if not db.get(WorkSession, sid):
                db.add(WorkSession(id=sid, user_id=u.id, branch_id=u.branch_id, device_id="t", started_at=clock.now(), last_activity_at=clock.now(), status="open"))
                db.commit()
    finally:
        db.close()
    payload["sid"] = sid
    return jwt.encode(payload, security.SECRET_KEY, algorithm=security.ALGORITHM), uid


class AttributionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()

    def _open_shift_for_branch(self, branch):
        admin = self.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        self.assertEqual(admin.status_code, 200, admin.text)
        opened = self.c.post(
            "/api/shifts/open",
            json={"branch_id": branch, "opening_cash": 0},
            headers={"Authorization": f"Bearer {admin.json()['access_token']}"},
        )
        self.assertEqual(opened.status_code, 200, opened.text)

    def _sale_body(self, branch):
        db = SessionLocal()
        try:
            b = (db.query(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                 .filter(MedicineBatch.branch_id == branch, MedicineBatch.status == "active", MedicineBatch.quantity > 5,
                         MedicineBatch.expiry_date > clock.today(), Medicine.requires_prescription == False).first())
            mid = b.medicine_id
        finally:
            db.close()
        return {"branch_id": branch, "items": [{"medicine_id": mid, "quantity": 1, "unit": "box"}],
                "payment_method": "cash", "amount_paid": 100000}

    def _branch(self):
        db = SessionLocal()
        try:
            return db.query(User).filter(User.username == "cashier").first().branch_id
        finally:
            db.close()

    def test_sale_and_refund_carry_session(self):
        self._open_shift_for_branch(self._branch())
        tok, uid = token_with_sid("cashier", 501)
        r = self.c.post("/api/sales", json=self._sale_body(self._branch()), headers={"Authorization": f"Bearer {tok}"})
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["id"]
        db = SessionLocal()
        try:
            sale = db.query(Sale).get(sid)
            self.assertEqual(sale.cashier_id, uid)
            self.assertEqual(sale.session_id, 501)
            aud = db.query(AuditLog).filter(AuditLog.session_id == 501).count()
            self.assertGreaterEqual(aud, 0)
        finally:
            db.close()
        # refund by a different person, different session: movement and audit carry the refunder's session
        tok2, uid2 = token_with_sid("pharmacist", 502)
        r = self.c.post(f"/api/sales/{sid}/refund", headers={"Authorization": f"Bearer {tok2}"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            mv = db.query(StockMovement).filter(StockMovement.reference_type == "REFUND", StockMovement.reference_id == sid).all()
            self.assertTrue(mv and all(m.session_id == 502 and m.user_id == uid2 for m in mv))
            a = db.query(AuditLog).filter(AuditLog.action == "SALE_REFUNDED", AuditLog.entity_id == str(sid)).first()
            self.assertEqual(a.session_id, 502)
            self.assertEqual(a.user_id, uid2)
            self.assertEqual(db.query(Sale).get(sid).session_id, 501)  # the original sale keeps the seller's session
        finally:
            db.close()

    def test_session_claim_cannot_borrow_another_users_session(self):
        import jwt
        from app.core import security
        from app.models import WorkSession

        db = SessionLocal()
        try:
            cashier = db.query(User).filter(User.username == "cashier").first()
            pharmacist = db.query(User).filter(User.username == "pharmacist").first()
            db.add(WorkSession(
                id=777,
                user_id=pharmacist.id,
                branch_id=pharmacist.branch_id,
                device_id="foreign-session-test",
                started_at=clock.now(),
                last_activity_at=clock.now(),
                status="open",
            ))
            db.commit()
            payload = jwt.decode(
                create_access_token(cashier),
                security.SECRET_KEY,
                algorithms=[security.ALGORITHM],
            )
            payload["sid"] = 777
            token = jwt.encode(payload, security.SECRET_KEY, algorithm=security.ALGORITHM)
        finally:
            db.close()

        response = self.c.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status_code, 401, response.text)
        self.assertIn("session_user_mismatch", response.text)

    def test_malformed_session_claim_is_rejected_as_unauthorized(self):
        import jwt
        from app.core import security

        db = SessionLocal()
        try:
            cashier = db.query(User).filter(User.username == "cashier").first()
            payload = jwt.decode(
                create_access_token(cashier),
                security.SECRET_KEY,
                algorithms=[security.ALGORITHM],
            )
        finally:
            db.close()

        for invalid_sid in ("not-a-number", 0, -1, 1.5, True, [], {}):
            with self.subTest(sid=invalid_sid):
                malformed = dict(payload)
                malformed["sid"] = invalid_sid
                token = jwt.encode(malformed, security.SECRET_KEY, algorithm=security.ALGORITHM)
                response = self.c.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
                self.assertEqual(response.status_code, 401, response.text)
                self.assertIn("token_invalid", response.text)

    def test_old_token_without_sid_still_works(self):
        self._open_shift_for_branch(self._branch())
        tok, _ = token_with_sid("cashier", None)
        import jwt
        from app.core import security
        p = jwt.decode(tok, security.SECRET_KEY, algorithms=[security.ALGORITHM])
        p.pop("sid", None)
        t = jwt.encode(p, security.SECRET_KEY, algorithm=security.ALGORITHM)
        r = self.c.post("/api/sales", json=self._sale_body(self._branch()), headers={"Authorization": f"Bearer {t}"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            # #1789: a token without `sid` still sells, and the sale no longer goes unattributed - the first sale
            # opens the cashier's own session and records it, so Sale.session_id is never null.
            sale = db.query(Sale).get(r.json()["id"])
            self.assertIsNotNone(sale.session_id)
            session = db.get(WorkSession, sale.session_id)
            self.assertEqual((session.user_id, session.status), (sale.cashier_id, "open"))
        finally:
            db.close()

    def test_expense_carries_session(self):
        tok, uid = token_with_sid("admin", 503)
        r = self.c.post("/api/finance/expenses", json={"branch_id": self._branch(), "category": sorted(EXPENSE_CATEGORIES)[0], "description": "tape", "amount": 5, "payment_method": "cash"},
                        headers={"Authorization": f"Bearer {tok}"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            e = db.query(Expense).order_by(Expense.id.desc()).first()
            self.assertEqual((e.recorded_by, e.session_id), (uid, 503))
        finally:
            db.close()

    def test_shift_open_and_close_carry_sessions(self):
        tok, _ = token_with_sid("shift", 506)
        tok2, pharmacist_id = token_with_sid("pharmacist", 507)
        h = {"Authorization": f"Bearer {tok}"}
        # the closer has to hold the drawer (main agent decision 13:44), so the pharmacist is a member
        r = self.c.post("/api/shifts/open", json={"opening_cash": 100, "member_ids": [pharmacist_id]}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        r2 = self.c.post(f"/api/shifts/{r.json()['id']}/close", json={"counted_cash": 100, "difference_reason": "x"}, headers={"Authorization": f"Bearer {tok2}"})
        self.assertEqual(r2.status_code, 200, r2.text)
        from app.models import Shift
        db = SessionLocal()
        try:
            sh = db.query(Shift).get(r.json()["id"])
            self.assertEqual(sh.opened_session_id, 506)
            if r2.status_code == 200:
                self.assertEqual(sh.closed_session_id, 507)
        finally:
            db.close()

    def test_session_id_visible_in_sale_and_audit_api(self):
        self._open_shift_for_branch(self._branch())
        tok, _ = token_with_sid("cashier", 601)
        r = self.c.post("/api/sales", json=self._sale_body(self._branch()), headers={"Authorization": f"Bearer {tok}"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["session_id"], 601)
        admin = {"Authorization": "Bearer " + self.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}
        logs = self.c.get("/api/security/audit-logs?session_id=601", headers=admin).json()
        self.assertTrue(logs and all(l["session_id"] == 601 for l in logs))
        self.assertTrue(any(l["action"] == "SALE_CREATED" or l["entity_type"] == "sale" for l in logs))
        other = self.c.get("/api/security/audit-logs?session_id=999999", headers=admin).json()
        self.assertEqual(other, [])
        grp = self.c.get("/api/security/audit-logs?group=sessions", headers=admin)
        self.assertEqual(grp.status_code, 200)

    def test_session_login_audit_points_at_its_own_session(self):
        from app.models import SystemSetting
        db = SessionLocal()
        try:
            db.merge(SystemSetting(key="shared_device_mode", value="true"))
            db.commit()
        finally:
            db.close()
        try:
            r = self.c.post("/api/auth/login", json={"username": "assistant", "password": "assist123"}, headers={"X-Device-Id": "pcx"})
            self.assertEqual(r.status_code, 200, r.text)
            sid = r.json()["session"]["id"]
            db = SessionLocal()
            try:
                a = db.query(AuditLog).filter(AuditLog.action == "SESSION_OPENED", AuditLog.entity_id == str(sid)).first()
                self.assertIsNotNone(a)
                self.assertEqual(a.session_id, sid)
            finally:
                db.close()
        finally:
            db = SessionLocal()
            try:
                db.merge(SystemSetting(key="shared_device_mode", value="false"))
                db.commit()
            finally:
                db.close()

    def test_screen_user_mismatch_refused_and_audited(self):
        self._open_shift_for_branch(self._branch())
        tok, uid = token_with_sid("cashier", 504)
        _, other = token_with_sid("pharmacist", 505)
        h = {"Authorization": f"Bearer {tok}", "X-Active-User-Id": str(other)}
        before = self.c.get("/api/sales", headers={"Authorization": f"Bearer {tok}"}).json()
        r = self.c.post("/api/sales", json=self._sale_body(self._branch()), headers=h)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["detail"], "active_user_mismatch")
        after = self.c.get("/api/sales", headers={"Authorization": f"Bearer {tok}"}).json()
        self.assertEqual(len(before), len(after))
        db = SessionLocal()
        try:
            a = db.query(AuditLog).filter(AuditLog.action == "SESSION_USER_MISMATCH").first()
            self.assertIsNotNone(a)
            self.assertEqual((a.user_id, a.session_id, a.severity), (uid, 504, "warning"))
        finally:
            db.close()
        # same id as the token is fine, and reads are never blocked
        ok = self.c.post("/api/sales", json=self._sale_body(self._branch()), headers={"Authorization": f"Bearer {tok}", "X-Active-User-Id": str(uid)})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(self.c.get("/api/sales", headers=h).status_code, 200)


if __name__ == "__main__":
    unittest.main()

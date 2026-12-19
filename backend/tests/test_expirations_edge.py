"""Expirations page (page 9) edge and negative cases.

Boundary dates (expires today / tomorrow / exactly 30 / 31 / 90 / 91 days out), zero-quantity
batches, double dispose, dispose of unknown or foreign-branch batches, invalid ids and query
params, the `days` filter boundary, the app-clock rule, and the summary-counts contract:
`counts` and `X-Total-Count` describe the whole filtered set, the bucket lists only the page.
Isolated DB.
"""
import os
import sys
import tempfile
import unittest
import uuid
from datetime import timedelta
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expedge_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'edge.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Expense, Medicine, MedicineBatch, StockMovement, Supplier, SupplierCreditNote, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


def _bucket_of(payload, batch_id):
    for name, rows in payload["buckets"].items():
        for row in rows:
            if row["id"] == batch_id:
                return name, row
    return None, None


class ExpirationsEdgeTests(unittest.TestCase):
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
        cls.h = login_headers(cls.c, {
            "admin": ("admin", "admin123"),
            "pharmacist": ("pharmacist", "pharma123"),
            "cashier": ("cashier", "cash123"),
            "inventory": ("inventory", "inv123"),  # pharmacist role, second branch
        })
        db = SessionLocal()
        try:
            cls.main_branch_id = db.query(User).filter(User.username == "admin").first().branch_id
            cls.other_branch_id = db.query(User).filter(User.username == "inventory").first().branch_id
            cls.medicine_id = db.query(Medicine).first().id
        finally:
            db.close()
        assert cls.main_branch_id != cls.other_branch_id

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _mk_batch(self, days_left, qty=10, price=5.0, status="active", branch_id=None, supplier_id=None):
        db = SessionLocal()
        try:
            b = MedicineBatch(
                medicine_id=self.medicine_id,
                branch_id=branch_id or self.main_branch_id,
                supplier_id=supplier_id,
                batch_number=f"EDGE-{uuid.uuid4().hex[:12]}",
                expiry_date=clock.today() + timedelta(days=days_left),
                quantity=qty,
                initial_quantity=qty,
                purchase_price=price,
                selling_price=price * 2,
                status=status,
            )
            db.add(b)
            db.commit()
            return b.id
        finally:
            db.close()

    def _expected_counts(self):
        """The bucket counts the whole filtered set should produce, computed straight from the DB."""
        db = SessionLocal()
        try:
            today = clock.today()
            out = {"expired": 0, "critical_30": 0, "warning_90": 0, "safe": 0}
            for exp, status in db.query(MedicineBatch.expiry_date, MedicineBatch.status).filter(MedicineBatch.quantity > 0):
                days_left = (exp - today).days
                if status in ("disposed", "returned"):
                    continue
                if days_left <= 0 or status == "expired":
                    out["expired"] += 1
                elif days_left <= 30:
                    out["critical_30"] += 1
                elif days_left <= 90:
                    out["warning_90"] += 1
                else:
                    out["safe"] += 1
            total = db.query(MedicineBatch).filter(MedicineBatch.quantity > 0).count()
            return out, total
        finally:
            db.close()

    # --- boundary dates -----------------------------------------------------

    def test_boundary_dates_land_in_expected_buckets(self):
        ids = {d: self._mk_batch(d) for d in (-1, 0, 1, 30, 31, 90, 91)}
        r = self.c.get("/api/expirations", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        payload = r.json()
        expected = {-1: "expired", 0: "expired", 1: "critical_30", 30: "critical_30",
                    31: "warning_90", 90: "warning_90", 91: "safe"}
        for d, bucket in expected.items():
            got, row = _bucket_of(payload, ids[d])
            self.assertEqual(got, bucket, f"expiry in {d} days should be {bucket}")
            self.assertEqual(row["days_left"], d)

    def test_expiry_day_itself_shows_zero_days_left_and_expired_status(self):
        bid = self._mk_batch(0)
        payload = self.c.get("/api/expirations", headers=self.h["admin"]).json()
        bucket, row = _bucket_of(payload, bid)
        self.assertEqual(bucket, "expired")
        self.assertEqual(row["days_left"], 0)
        self.assertEqual(row["status"], "expired")

    # --- empty / hidden stock -------------------------------------------------

    def test_zero_quantity_batches_are_never_listed(self):
        bid = self._mk_batch(-10, qty=0)
        r = self.c.get("/api/expirations", headers=self.h["admin"])
        self.assertIsNone(_bucket_of(r.json(), bid)[0])
        _, total = self._expected_counts()
        self.assertEqual(int(r.headers["X-Total-Count"]), total)

    def test_disposed_batch_leaves_the_list(self):
        bid = self._mk_batch(-3, qty=4)
        r = self.c.post(f"/api/expirations/{bid}/action?action=dispose", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        payload = self.c.get("/api/expirations", headers=self.h["admin"]).json()
        self.assertIsNone(_bucket_of(payload, bid)[0])

    # --- summary counts vs pagination -----------------------------------------

    def test_summary_counts_cover_the_whole_set_not_just_the_page(self):
        expected, total = self._expected_counts()
        r = self.c.get("/api/expirations?limit=1", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        payload = r.json()
        page_rows = sum(len(v) for v in payload["buckets"].values())
        self.assertEqual(page_rows, 1)
        self.assertEqual(int(r.headers["X-Total-Count"]), total)
        for key, want in expected.items():
            self.assertEqual(payload["counts"][key], want, f"counts.{key} must cover all pages")

    def test_summary_counts_stable_across_offsets(self):
        expected, _ = self._expected_counts()
        first = self.c.get("/api/expirations?limit=2&offset=0", headers=self.h["admin"]).json()
        second = self.c.get("/api/expirations?limit=2&offset=2", headers=self.h["admin"]).json()
        self.assertEqual(first["counts"], second["counts"])
        for key, want in expected.items():
            self.assertEqual(first["counts"][key], want)

    # --- dispose / return actions ----------------------------------------------

    def test_double_dispose_is_rejected_and_books_loss_once(self):
        bid = self._mk_batch(-2, qty=7, price=5.0)
        r = self.c.post(f"/api/expirations/{bid}/action?action=dispose", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["cleared_quantity"], 7)
        again = self.c.post(f"/api/expirations/{bid}/action?action=dispose", headers=self.h["admin"])
        self.assertEqual(again.status_code, 400)
        ret = self.c.post(f"/api/expirations/{bid}/action?action=return_supplier", headers=self.h["admin"])
        self.assertEqual(ret.status_code, 400)
        db = SessionLocal()
        try:
            moves = db.query(StockMovement).filter(StockMovement.batch_id == bid, StockMovement.movement_type == "disposal").all()
            self.assertEqual(len(moves), 1)
            batch = db.get(MedicineBatch, bid)
            pack = max(1, batch.medicine.strips_per_box or 1) * max(1, batch.medicine.tablets_per_strip or 1)
            self.assertEqual(moves[0].quantity_change, -7 * pack, "the ledger counts tablets, the batch counts boxes")
            expenses = db.query(Expense).filter(Expense.description.contains(batch.batch_number)).all()
            self.assertEqual(len(expenses), 1)
            self.assertAlmostEqual(expenses[0].amount, 35.0, places=2)
        finally:
            db.close()

    def test_return_to_supplier_floors_balance_at_zero(self):
        db = SessionLocal()
        try:
            sup = db.query(Supplier).first()
            sup.balance_due = 10.0
            db.commit()
            sup_id = sup.id
        finally:
            db.close()
        bid = self._mk_batch(-5, qty=10, price=5.0, supplier_id=sup_id)  # worth 50, balance 10
        r = self.c.post(f"/api/expirations/{bid}/action?action=return_supplier", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "returned")
        db = SessionLocal()
        try:
            self.assertEqual(db.get(Supplier, sup_id).balance_due, 0)
            self.assertEqual(db.get(MedicineBatch, bid).quantity, 0)
            # the full 50 becomes a credit note: 10 applied to the balance, 40 kept as
            # unapplied supplier credit (#459) - the excess must not silently vanish
            notes = db.query(SupplierCreditNote).filter(SupplierCreditNote.batch_id == bid).all()
            self.assertEqual(len(notes), 1)
            self.assertAlmostEqual(notes[0].amount, 50.0, places=2)
            self.assertAlmostEqual(notes[0].applied_amount, 10.0, places=2)
        finally:
            db.close()

    def test_unknown_batch_id_is_404(self):
        r = self.c.post("/api/expirations/99999999/action?action=dispose", headers=self.h["admin"])
        self.assertEqual(r.status_code, 404)

    # --- branch scoping ----------------------------------------------------------

    def test_other_branch_batch_is_invisible_to_staff(self):
        bid = self._mk_batch(-1, branch_id=self.main_branch_id)
        r = self.c.post(f"/api/expirations/{bid}/action?action=dispose", headers=self.h["inventory"])
        self.assertEqual(r.status_code, 404)  # foreign stock answers like it does not exist
        db = SessionLocal()
        try:
            self.assertEqual(db.get(MedicineBatch, bid).quantity, 10)  # untouched
        finally:
            db.close()

    def test_staff_cannot_pass_a_foreign_branch_id(self):
        r = self.c.get(f"/api/expirations?branch_id={self.main_branch_id}", headers=self.h["inventory"])
        self.assertEqual(r.status_code, 403)

    def test_staff_list_is_narrowed_to_their_own_branch(self):
        bid = self._mk_batch(-1, branch_id=self.other_branch_id)
        r = self.c.get("/api/expirations", headers=self.h["inventory"])
        self.assertEqual(r.status_code, 200)
        db = SessionLocal()
        try:
            want = db.query(MedicineBatch).filter(
                MedicineBatch.quantity > 0, MedicineBatch.branch_id == self.other_branch_id
            ).count()
        finally:
            db.close()
        self.assertEqual(int(r.headers["X-Total-Count"]), want)
        self.assertIsNotNone(_bucket_of(r.json(), bid)[0])

    # --- auth and validation -------------------------------------------------------

    def test_assistant_role_is_denied(self):
        self.assertEqual(self.c.get("/api/expirations", headers=self.h["cashier"]).status_code, 403)
        bid = self._mk_batch(-1)
        self.assertEqual(
            self.c.post(f"/api/expirations/{bid}/action?action=dispose", headers=self.h["cashier"]).status_code, 403
        )

    def test_request_without_token_is_401(self):
        self.assertEqual(self.c.get("/api/expirations").status_code, 401)

    def test_invalid_query_params_are_422(self):
        for qs in ("limit=0", "limit=1001", "offset=-1", "days=-1", "days=3651"):
            r = self.c.get(f"/api/expirations?{qs}", headers=self.h["admin"])
            self.assertEqual(r.status_code, 422, qs)
        bid = self._mk_batch(-1)
        r = self.c.post(f"/api/expirations/{bid}/action?action=burn", headers=self.h["admin"])
        self.assertEqual(r.status_code, 422)

    # --- days filter and the app clock ------------------------------------------------

    def test_days_filter_includes_the_boundary_day(self):
        bid = self._mk_batch(5)
        r_in = self.c.get("/api/expirations?days=5", headers=self.h["admin"])
        self.assertIsNotNone(_bucket_of(r_in.json(), bid)[0])
        r_out = self.c.get("/api/expirations?days=4", headers=self.h["admin"])
        self.assertIsNone(_bucket_of(r_out.json(), bid)[0])
        r_zero = self.c.get("/api/expirations?days=0", headers=self.h["admin"])
        for rows in r_zero.json()["buckets"].values():
            for row in rows:
                self.assertLessEqual(row["days_left"], 0)

    def test_days_left_follows_the_app_clock_not_the_server(self):
        bid = self._mk_batch(10)
        fake_today = clock.today() + timedelta(days=5)
        with mock.patch.object(clock, "today", return_value=fake_today):
            payload = self.c.get("/api/expirations", headers=self.h["admin"]).json()
        bucket, row = _bucket_of(payload, bid)
        self.assertEqual(bucket, "critical_30")
        self.assertEqual(row["days_left"], 5)


if __name__ == "__main__":
    unittest.main()

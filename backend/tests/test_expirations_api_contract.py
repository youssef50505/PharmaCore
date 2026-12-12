"""API contract for the Expirations page (page 9 review): status codes, shapes,
pagination params, filters and error bodies for every endpoint the page calls.

Covers:
  GET  /api/expirations                        (bucket list the page renders)
  POST /api/expirations/{batch_id}/action      (dispose / return to supplier)
  GET  /api/inventory/expiry-discounts         (discount suggestions panel)
  GET  /api/reports/export?report_type=expired (PDF/XLSX download button)

Isolated DB, seeded demo data.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_p9exp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'p9.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Expense, MedicineBatch, StockMovement, Supplier, SupplierCreditNote  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ExpirationsApiContractTests(unittest.TestCase):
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
        cls.h = login_headers(
            cls.c,
            {
                "admin": ("admin", "admin123"),
                "pharmacist": ("pharmacist", "pharma123"),
                "assistant": ("cashier", "cash123"),
                "delivery": ("delivery", "deliver123"),
                "other_branch": ("inventory", "inv123"),  # pharmacist in the Maadi branch
            },
        )

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # ---- helpers -----------------------------------------------------------

    def _batch(self, **over):
        db = SessionLocal()
        try:
            b = db.query(MedicineBatch).filter(MedicineBatch.quantity > 0).first()
            self.assertIsNotNone(b, "seed should leave at least one stocked batch")
            return b.id
        finally:
            db.close()

    # ---- GET /api/expirations: auth and shape ------------------------------

    def test_unauthenticated_is_401(self):
        self.assertEqual(self.c.get("/api/expirations").status_code, 401)

    def test_roles_without_the_page_are_403(self):
        self.assertEqual(self.c.get("/api/expirations", headers=self.h["assistant"]).status_code, 403)
        self.assertEqual(self.c.get("/api/expirations", headers=self.h["delivery"]).status_code, 403)

    def test_shape_counts_buckets_and_total_header(self):
        r = self.c.get("/api/expirations", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(
            set(d["counts"]),
            {"expired", "critical_30", "warning_90", "safe", "expired_value", "near_expiry_value"},
        )
        self.assertEqual(
            set(d["buckets"]),
            {"expired", "critical_30", "warning_90", "safe", "disposed_or_returned"},
        )
        self.assertIn("x-total-count", {k.lower() for k in r.headers})
        total = int(r.headers["X-Total-Count"])
        # the header counts the whole filtered set; the body holds only the default first page (500)
        self.assertEqual(
            sum(len(d["buckets"][k]) for k in ("expired", "critical_30", "warning_90", "safe", "disposed_or_returned")),
            min(total, 500),
        )
        # per-bucket counts describe the whole filtered set, so compare them against a
        # fully-fetched listing (explicit max limit), not the default first page
        full = self.c.get("/api/expirations?limit=1000", headers=self.h["admin"]).json()
        for key in ("expired", "critical_30", "warning_90", "safe"):
            self.assertEqual(d["counts"][key], len(full["buckets"][key]))
        row_keys = {
            "id", "medicine_id", "medicine_name_en", "medicine_name_ar", "barcode",
            "branch_name_en", "branch_name_ar", "supplier_name", "batch_number",
            # the supplier's id, not only its name: a lot with none cannot go back to a supplier, and the page leaves
            # the return button off on that (#1787)
            "supplier_id",
            "expiry_date", "days_left", "quantity", "unit", "loose_units", "loose_unit",
            "units_per_box", "cost_value", "status",
        }
        for rows in d["buckets"].values():
            for row in rows:
                self.assertEqual(set(row), row_keys)

    def test_counts_cover_the_whole_set_when_paginating(self):
        """With limit/offset the buckets hold only the returned page, but counts and
        X-Total-Count both describe the whole filtered set (#457)."""
        full = self.c.get("/api/expirations", headers=self.h["admin"]).json()
        r = self.c.get("/api/expirations?limit=2&offset=1", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        d = r.json()
        page_rows = sum(len(v) for v in d["buckets"].values())
        self.assertLessEqual(page_rows, 2)
        self.assertEqual(int(r.headers["X-Total-Count"]), sum(full["counts"][k] for k in ("expired", "critical_30", "warning_90", "safe")) + len(full["buckets"]["disposed_or_returned"]))
        for key in ("expired", "critical_30", "warning_90", "safe", "expired_value", "near_expiry_value"):
            self.assertEqual(d["counts"][key], full["counts"][key], key)

    def test_default_limit_caps_the_page_but_not_the_total(self):
        """A caller omitting `limit` gets the first page (500 rows), not the whole set;
        X-Total-Count and the KPI counts still describe the whole filtered set."""
        db = SessionLocal()
        try:
            src = db.query(MedicineBatch).filter(MedicineBatch.quantity > 0).first()
            base = db.query(MedicineBatch).filter(
                (MedicineBatch.quantity > 0) | (MedicineBatch.loose_units > 0)).count()
            today = clock.today()
            db.add_all([
                MedicineBatch(
                    medicine_id=src.medicine_id, branch_id=src.branch_id, supplier_id=src.supplier_id,
                    batch_number=f"BIG-{i}", expiry_date=today + timedelta(days=200),
                    quantity=1, loose_units=0, initial_quantity=1,
                    purchase_price=src.purchase_price, selling_price=src.selling_price, status="active")
                for i in range(505)
            ])
            db.commit()
        finally:
            db.close()
        r = self.c.get("/api/expirations", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(int(r.headers["X-Total-Count"]), base + 505)
        self.assertEqual(sum(len(v) for v in d["buckets"].values()), 500, "the default page is 500 rows")
        self.assertEqual(
            sum(d["counts"][k] for k in ("expired", "critical_30", "warning_90", "safe")),
            base + 505, "counts still describe the whole filtered set")
        r = self.c.get("/api/expirations?limit=1000", headers=self.h["admin"])
        self.assertEqual(sum(len(v) for v in r.json()["buckets"].values()), base + 505,
                         "an explicit higher limit still returns everything up to the max")

    def test_param_validation(self):
        for qs in ("limit=0", "limit=-3", "limit=1001", "offset=-1", "days=-1", "days=3651"):
            r = self.c.get(f"/api/expirations?{qs}", headers=self.h["admin"])
            self.assertEqual(r.status_code, 422, qs)
            self.assertEqual(r.json()["code"], "validation_error", qs)

    def test_days_filter_only_bounds_expiry(self):
        today = clock.today()
        r = self.c.get("/api/expirations?days=30", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        for rows in r.json()["buckets"].values():
            for row in rows:
                self.assertLessEqual(row["days_left"], 30)
        # days=0 keeps only batches expiring today or earlier
        r0 = self.c.get("/api/expirations?days=0", headers=self.h["admin"])
        for rows in r0.json()["buckets"].values():
            for row in rows:
                self.assertLessEqual(row["days_left"], 0)
        _ = today

    def test_branch_filter_matches_unfiltered_subset(self):
        db = SessionLocal()
        try:
            b = db.query(MedicineBatch).filter(MedicineBatch.quantity > 0).first()
            branch_id = b.branch_id
        finally:
            db.close()
        all_rows = self.c.get("/api/expirations", headers=self.h["admin"]).json()["buckets"]
        filtered = self.c.get(f"/api/expirations?branch_id={branch_id}", headers=self.h["admin"]).json()["buckets"]
        for key in filtered:
            for row in filtered[key]:
                self.assertIn(row["id"], {r["id"] for rows in all_rows.values() for r in rows})

    def test_unknown_branch_returns_empty_not_error(self):
        r = self.c.get("/api/expirations?branch_id=999999", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["X-Total-Count"], "0")

    # ---- POST /api/expirations/{batch_id}/action ---------------------------

    def test_action_param_validation(self):
        bid = self._batch()
        r = self.c.post(f"/api/expirations/{bid}/action?action=burn", headers=self.h["admin"])
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["code"], "validation_error")

    def test_action_missing_param_is_422(self):
        bid = self._batch()
        r = self.c.post(f"/api/expirations/{bid}/action", headers=self.h["admin"])
        self.assertEqual(r.status_code, 422)

    def test_unknown_batch_is_404_batch_not_found(self):
        r = self.c.post("/api/expirations/999999/action?action=dispose", headers=self.h["admin"])
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["code"], "batch_not_found")

    def test_other_branch_batch_is_invisible(self):
        db = SessionLocal()
        try:
            b = (
                db.query(MedicineBatch)
                .filter(MedicineBatch.quantity > 0, MedicineBatch.branch_id != 2)
                .first()
            )
            bid = b.id
        finally:
            db.close()
        # the Maadi pharmacist must not dispose another branch's batch
        r = self.c.post(f"/api/expirations/{bid}/action?action=dispose", headers=self.h["other_branch"])
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["code"], "batch_not_found")

    def test_assistant_cannot_act(self):
        bid = self._batch()
        r = self.c.post(f"/api/expirations/{bid}/action?action=dispose", headers=self.h["assistant"])
        self.assertEqual(r.status_code, 403)

    def test_dispose_zeroes_stock_logs_movement_and_expense_then_400(self):
        bid = self._batch()
        r = self.c.post(f"/api/expirations/{bid}/action?action=dispose&reason=expired", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(set(body), {"status", "cleared_quantity", "cleared_boxes", "cleared_loose_tablets", "cleared_tablets"})
        self.assertEqual(body["status"], "disposed")
        self.assertGreater(body["cleared_quantity"], 0)
        db = SessionLocal()
        try:
            b = db.query(MedicineBatch).get(bid)
            self.assertEqual(b.quantity, 0)
            self.assertEqual(b.status, "disposed")
            mv = (
                db.query(StockMovement)
                .filter(StockMovement.batch_id == bid, StockMovement.movement_type == "disposal")
                .all()
            )
            self.assertEqual(len(mv), 1)
            pack = max(1, b.medicine.strips_per_box or 1) * max(1, b.medicine.tablets_per_strip or 1)
            self.assertEqual(mv[0].quantity_change, -body["cleared_quantity"] * pack,
                             "the ledger counts tablets, the batch counts boxes")
            exp = db.query(Expense).filter(Expense.category == "damage_loss").all()
            self.assertTrue(any(str(bid) in e.description or "disposal" in e.description for e in exp))
        finally:
            db.close()
        # a second disposal is a clean 400, not a 500 or a silent no-op
        r2 = self.c.post(f"/api/expirations/{bid}/action?action=dispose", headers=self.h["admin"])
        self.assertEqual(r2.status_code, 400)
        self.assertEqual(r2.json()["code"], "batch_empty")

    def _loose_batch(self, qty, loose):
        db = SessionLocal()
        try:
            b = db.query(MedicineBatch).filter(MedicineBatch.quantity > 0).first()
            b.quantity = qty
            b.loose_units = loose
            db.commit()
            med = b.medicine
            tpb = max(1, med.strips_per_box or 1) * max(1, med.tablets_per_strip or 1)
            return b.id, float(b.purchase_price or 0), tpb
        finally:
            db.close()

    def test_dispose_with_loose_tablets_books_both_movements(self):
        bid, cost, tpb = self._loose_batch(qty=2, loose=7)
        r = self.c.post(f"/api/expirations/{bid}/action?action=dispose&reason=expired", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        # the answer names its units: the boxes it cleared, the loose tablets, and the tablets the ledger moved
        # (#1631 - before this it answered 2 while the ledger moved 2*tpb+7 and nothing said which was which)
        body = r.json()
        self.assertEqual(body["cleared_boxes"], 2)
        self.assertEqual(body["cleared_loose_tablets"], 7)
        self.assertEqual(body["cleared_tablets"], 2 * tpb + 7)
        db = SessionLocal()
        try:
            b = db.query(MedicineBatch).get(bid)
            self.assertEqual((b.quantity, b.loose_units, b.status), (0, 0, "disposed"))
            mvs = (db.query(StockMovement).filter(StockMovement.batch_id == bid, StockMovement.movement_type == "disposal")
                   .order_by(StockMovement.id).all())
            self.assertEqual(len(mvs), 2, "boxes and loose tablets each leave a ledger row")
            self.assertEqual(mvs[0].quantity_change, -2 * tpb, "two boxes leave as the tablets they hold")
            self.assertEqual(mvs[0].unit_cost, cost)
            self.assertEqual(mvs[1].quantity_change, -7)
            self.assertAlmostEqual(float(mvs[1].unit_cost_per_tablet), float(cost) / tpb, places=4,
                                   msg="the tablet row carries the box price over the pack, not the box price")
            self.assertIn("loose", mvs[1].reason)
        finally:
            db.close()

    def test_dispose_loose_only_batch_is_not_a_zero_ledger_row(self):
        bid, cost, tpb = self._loose_batch(qty=0, loose=7)
        r = self.c.post(f"/api/expirations/{bid}/action?action=dispose&reason=expired", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            mvs = (db.query(StockMovement).filter(StockMovement.batch_id == bid, StockMovement.movement_type == "disposal")
                   .order_by(StockMovement.id).all())
            self.assertEqual(len(mvs), 2)
            self.assertEqual(mvs[1].quantity_change, -7)
        finally:
            db.close()

    def test_return_to_supplier_marks_returned(self):
        bid = self._batch()
        r = self.c.post(f"/api/expirations/{bid}/action?action=return_supplier", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "returned")
        db = SessionLocal()
        try:
            mv = (
                db.query(StockMovement)
                .filter(StockMovement.batch_id == bid, StockMovement.movement_type == "return_supplier")
                .all()
            )
            self.assertEqual(len(mv), 1)
        finally:
            db.close()

    def test_return_to_supplier_creates_credit_note_and_keeps_excess_credit(self):
        """The expirations return flow must record the same supplier credit as the
        purchasing return flow: a credit note for the full return value, applied to the
        balance only up to what is still owed, the rest kept as unapplied credit."""
        db = SessionLocal()
        try:
            b = db.query(MedicineBatch).filter(MedicineBatch.quantity > 0, MedicineBatch.supplier_id != None).first()  # noqa: E711
            self.assertIsNotNone(b, "seed should leave a stocked batch with a supplier")
            bid = b.id
            sup = db.query(Supplier).get(b.supplier_id)
            expected = round(b.quantity * b.purchase_price, 2)
            sup.balance_due = round(expected / 2, 2)  # owe less than the return is worth
            db.commit()
        finally:
            db.close()
        r = self.c.post(f"/api/expirations/{bid}/action?action=return_supplier", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        db = SessionLocal()
        try:
            notes = db.query(SupplierCreditNote).filter(SupplierCreditNote.batch_id == bid).all()
            self.assertEqual(len(notes), 1)
            self.assertAlmostEqual(notes[0].amount, expected, places=2)
            self.assertAlmostEqual(notes[0].applied_amount, round(expected / 2, 2), places=2)
            sup = db.query(Supplier).get(notes[0].supplier_id)
            self.assertAlmostEqual(sup.balance_due, 0.0, places=2)
            mv = (
                db.query(StockMovement)
                .filter(StockMovement.batch_id == bid, StockMovement.movement_type == "return_supplier")
                .one()
            )
            self.assertEqual(mv.reference_type, "SUPPLIER_RETURN")
            self.assertEqual(mv.reference_id, sup.id)
        finally:
            db.close()

    # ---- GET /api/inventory/expiry-discounts -------------------------------

    def test_discounts_param_validation(self):
        for qs in ("days=0", "days=366", "days=abc"):
            r = self.c.get(f"/api/inventory/expiry-discounts?{qs}", headers=self.h["admin"])
            self.assertEqual(r.status_code, 422, qs)

    def test_discounts_role_gate(self):
        self.assertEqual(self.c.get("/api/inventory/expiry-discounts", headers=self.h["assistant"]).status_code, 403)
        self.assertEqual(self.c.get("/api/inventory/expiry-discounts", headers=self.h["admin"]).status_code, 200)

    def test_discounts_shape(self):
        d = self.c.get("/api/inventory/expiry-discounts", headers=self.h["admin"]).json()
        self.assertEqual(set(d), {"days", "branch_id", "total", "rows"})
        self.assertEqual(d["total"], len(d["rows"]))
        for row in d["rows"]:
            self.assertLessEqual(row["suggested_price"], row["selling_price"])
            self.assertGreaterEqual(row["suggested_discount_pct"], 0)

    def test_discounts_branch_scoping_for_staff(self):
        d = self.c.get("/api/inventory/expiry-discounts", headers=self.h["other_branch"]).json()
        for row in d["rows"]:
            self.assertEqual(row["branch_id"], 2)  # Maadi seed branch

    # ---- GET /api/reports/export?report_type=expired ------------------------

    def test_expired_export_pdf(self):
        r = self.c.get("/api/reports/export?report_type=expired&fmt=pdf", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        self.assertIn("pdf", r.headers.get("content-type", "").lower())
        self.assertTrue(r.content[:5] == b"%PDF-", r.content[:20])

    def test_expired_export_xlsx(self):
        r = self.c.get("/api/reports/export?report_type=expired&fmt=xlsx", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content[:2] == b"PK", r.content[:20])

    def test_export_param_validation(self):
        r = self.c.get("/api/reports/export?report_type=expired&fmt=csv", headers=self.h["admin"])
        self.assertEqual(r.status_code, 422)
        r = self.c.get("/api/reports/export?report_type=expirations&fmt=pdf", headers=self.h["admin"])
        self.assertEqual(r.status_code, 422)


if __name__ == "__main__":
    unittest.main()

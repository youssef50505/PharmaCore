"""High-load DB concurrency, SQLite WAL PRAGMAs, advisory locks, single-query auth cache,
Alembic 0013 composite indexes, product_movement SQL aggregation, and shifts open message."""
import json
import os
import sys
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_high_load_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'hl.db').as_posix()}"
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.autogenerate import compare_metadata  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.migration import MigrationContext  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event, inspect, text  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.concurrency import advisory_write_lock  # noqa: E402
from app.core.database import (
    Base,
    IS_SQLITE,
    PROCESS_WRITE_LOCK,
    SessionLocal,
    WRITE_LOCK,
    _NoopLock,
    engine,
    set_sqlite_pragma,
)
from app.main import app  # noqa: E402
from support import run_closing_migration  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Sale, SaleItem, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


def _alembic_cfg() -> Config:
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(BACKEND / "migrations"))
    return c


class HighLoadDbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            br = db.query(Branch).order_by(Branch.id).first()
            admin = db.query(User).filter(User.username == "admin").first()

            # Create distinct medicines to test product_movement selective loading + SQL cost aggregation
            m_sold = Medicine(
                name_en="HL Sold Med",
                name_ar="دواء مباع",
                barcode="HL-SOLD-001",
                category="Test",
                purchase_price=10.0,
                selling_price=20.0,
                is_active=True,
            )
            m_slow = Medicine(
                name_en="HL Slow Med",
                name_ar="دواء بطيء",
                barcode="HL-SLOW-001",
                category="Test",
                purchase_price=12.5,
                selling_price=25.0,
                is_active=True,
            )
            m_unused = Medicine(
                name_en="HL Unused Med",
                name_ar="دواء غير مستخدم",
                barcode="HL-UNUSED-001",
                category="Test",
                purchase_price=5.0,
                selling_price=10.0,
                is_active=True,
            )
            db.add_all([m_sold, m_slow, m_unused])
            db.flush()

            db.add(
                MedicineBatch(
                    medicine_id=m_slow.id,
                    branch_id=br.id,
                    batch_number="HL-B-1",
                    expiry_date=clock.today() + timedelta(days=90),
                    quantity=4,
                    initial_quantity=4,
                    purchase_price=12.5,
                    selling_price=25.0,
                    status="active",
                )
            )
            s = Sale(
                invoice_number="HL-INV-1",
                branch_id=br.id,
                cashier_id=admin.id,
                subtotal=115.0,
                total_amount=115.0,
                total_cost=65.0,
                status="completed",
                created_at=clock.now(),
            )
            db.add(s)
            db.flush()
            # 2 boxes (unit_cost=10 -> 20) + 3 tablets (unit_cost=15 -> 45), revenue=40+75=115, profit=115-65=50
            db.add(
                SaleItem(
                    sale_id=s.id,
                    medicine_id=m_sold.id,
                    medicine_name_en=m_sold.name_en,
                    quantity=2,
                    unit="box",
                    unit_price=20.0,
                    unit_cost=10.0,
                    line_total=40.0,
                )
            )
            db.add(
                SaleItem(
                    sale_id=s.id,
                    medicine_id=m_sold.id,
                    medicine_name_en=m_sold.name_en,
                    quantity=3,
                    unit="tablet",
                    unit_price=25.0,
                    unit_cost=15.0,
                    line_total=75.0,
                )
            )
            db.commit()
            cls.sold_id = m_sold.id
            cls.slow_id = m_slow.id
            cls.unused_id = m_unused.id
            cls.branch_id = br.id
        finally:
            db.close()

        cls.c = TestClient(app)
        cls.h = login_headers(
            cls.c,
            {
                "admin": ("admin", "admin123"),
                "pharmacist": ("pharmacist", "pharma123"),
                "cashier": ("cashier", "cash123"),
            },
        )

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_sqlite_pragmas_and_process_write_lock(self):
        if not IS_SQLITE:
            self.skipTest("SQLite-only pragma check")
        self.assertIs(PROCESS_WRITE_LOCK, WRITE_LOCK)
        with _NoopLock():
            pass

        with engine.connect() as conn:
            # Re-verify pragma listener works directly on a raw DBAPI connection as well
            raw = conn.connection.driver_connection
            set_sqlite_pragma(raw, None)
            jm = conn.execute(text("PRAGMA journal_mode")).scalar()
            sync = conn.execute(text("PRAGMA synchronous")).scalar()
            cache = conn.execute(text("PRAGMA cache_size")).scalar()
            temp_store = conn.execute(text("PRAGMA temp_store")).scalar()
            fk = conn.execute(text("PRAGMA foreign_keys")).scalar()
            busy = conn.execute(text("PRAGMA busy_timeout")).scalar()
            mmap = conn.execute(text("PRAGMA mmap_size")).scalar()

        self.assertEqual(str(jm).lower(), "wal")
        self.assertEqual(int(sync), 2)  # FULL == 2: a committed sale must survive a power cut
        self.assertEqual(int(cache), -64000)
        self.assertEqual(int(temp_store), 2)  # MEMORY == 2
        self.assertEqual(int(fk), 1)
        self.assertEqual(int(busy), 15000)
        self.assertGreaterEqual(int(mmap), 0)

    def test_advisory_write_lock_sqlite_and_postgres(self):
        # SQLite path (SQLite engine only): enters WRITE_LOCK so another thread cannot acquire it non-blocking
        if IS_SQLITE:
            db = SessionLocal()
            try:
                acquired_in_thread = []
                with advisory_write_lock(db, 987654):
                    def _probe():
                        got = WRITE_LOCK.acquire(blocking=False)
                        acquired_in_thread.append(got)
                        if got:
                            WRITE_LOCK.release()

                    t = threading.Thread(target=_probe)
                    t.start()
                    t.join()
                self.assertEqual(acquired_in_thread, [False])
            finally:
                db.close()

        # PostgreSQL path: calls pg_advisory_xact_lock(:k)
        mock_db = MagicMock()
        mock_db.bind.dialect.name = "postgresql"
        with advisory_write_lock(mock_db, 424242):
            pass
        self.assertEqual(mock_db.execute.call_count, 1)
        stmt, params = mock_db.execute.call_args[0]
        self.assertIn("pg_advisory_xact_lock", str(stmt))
        self.assertEqual(params, {"k": 424242})

    def test_single_users_select_per_authenticated_request(self):
        # Create a fresh non-owner branch-scoped token and an owner token
        headers = login_headers(self.c, {"pharmacist": ("pharmacist", "pharma123")})["pharmacist"]
        user_selects = []

        def _count_sql(conn, cursor, statement, parameters, context, executemany):
            sql = statement.lower()
            if "select" in sql and "from users" in sql:
                user_selects.append(statement)

        event.listen(engine, "before_cursor_execute", _count_sql)
        try:
            r1 = self.c.get("/api/auth/me", headers=headers)
            self.assertEqual(r1.status_code, 200, r1.text)
            self.assertEqual(len(user_selects), 1, f"Expected 1 SELECT on users, got {len(user_selects)}: {user_selects}")

            user_selects.clear()
            r2 = self.c.get("/api/shifts", headers=headers)
            self.assertEqual(r2.status_code, 200, r2.text)
            self.assertEqual(len(user_selects), 1, f"Expected 1 SELECT on users, got {len(user_selects)}: {user_selects}")
        finally:
            event.remove(engine, "before_cursor_execute", _count_sql)

        # Security checks still enforced when cache hits:
        # 1) invalid token -> 401
        self.assertEqual(self.c.get("/api/auth/me", headers={"Authorization": "Bearer invalid.jwt.token"}).status_code, 401)
        # 2) logged out token -> 401
        self.assertEqual(self.c.post("/api/auth/logout", headers=headers).status_code, 200)
        self.assertEqual(self.c.get("/api/auth/me", headers=headers).status_code, 401)
        # 3) bumped token_version -> 401 even if active (use assistant so cls.h["pharmacist"] stays valid)
        fresh = login_headers(self.c, {"assistant": ("assistant", "assist123")})["assistant"]
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "assistant").first()
            u.token_version = int(u.token_version or 0) + 1
            db.commit()
        finally:
            db.close()
        self.assertEqual(self.c.get("/api/auth/me", headers=fresh).status_code, 401)

    def test_product_movement_sql_aggregation_and_selective_load(self):
        med_queries = []

        def _spy_meds(conn, cursor, statement, parameters, context, executemany):
            sql = statement.lower()
            if "from medicines" in sql:
                med_queries.append(statement)

        event.listen(engine, "before_cursor_execute", _spy_meds)
        try:
            r = self.c.get(f"/api/reports/product-movement?days=7&branch_id={self.branch_id}&limit=50", headers=self.h["admin"])
            self.assertEqual(r.status_code, 200, r.text)
        finally:
            event.remove(engine, "before_cursor_execute", _spy_meds)

        # one read of the (few) inactive ids, then one IN query for only the rows that are shown
        self.assertEqual(len(med_queries), 2)
        self.assertEqual(sum(" in " in q.lower() for q in med_queries), 1)

        d = r.json()
        sold_row = next(row for row in d["top"] if row["medicine_id"] == self.sold_id)
        self.assertEqual(sold_row["boxes_sold"], 2)
        self.assertEqual(sold_row["loose_units_sold"], 3)
        self.assertAlmostEqual(sold_row["revenue"], 115.0, places=2)
        self.assertAlmostEqual(sold_row["profit"], 50.0, places=2)

        slow_row = next(row for row in d["slow"] if row["medicine_id"] == self.slow_id)
        self.assertEqual(slow_row["stock_boxes"], 4)
        self.assertAlmostEqual(slow_row["stock_cost_value"], 50.0, places=2)

        all_ids = {row["medicine_id"] for row in d["top"]} | {row["medicine_id"] for row in d["slow"]}
        self.assertNotIn(self.unused_id, all_ids)

        # Non-owner hides cost/profit fields
        r_ph = self.c.get(f"/api/reports/product-movement?days=7&branch_id={self.branch_id}&limit=50", headers=self.h["pharmacist"])
        self.assertEqual(r_ph.status_code, 200, r_ph.text)
        ph_sold = next(row for row in r_ph.json()["top"] if row["medicine_id"] == self.sold_id)
        self.assertNotIn("profit", ph_sold)
        self.assertNotIn("slow_stock_cost_value", r_ph.json())

    def test_shifts_open_permission_denied_message(self):
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "cashier").first()
            u.perm_deny = json.dumps(["close_shift"])
            db.commit()
            r = self.c.post("/api/shifts/open", json={"opening_cash": 0}, headers=self.h["cashier"])
        finally:
            u = db.query(User).filter(User.username == "cashier").first()
            if u:
                u.perm_deny = "[]"
                db.commit()
            db.close()
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["detail"], "Permission denied. You do not have permission to open a shift.")

    def test_alembic_0013_single_head_roundtrip_and_zero_index_drift(self):
        cfg = _alembic_cfg()
        script = ScriptDirectory.from_config(cfg)
        heads = script.get_heads()
        self.assertEqual(len(heads), 1, f"Expected single Alembic head, got {heads}")
        revisions = {rev.revision for rev in script.walk_revisions()}
        self.assertIn("0013_high_load_indexes", revisions)

        own = create_engine(f"sqlite:///{(TMP / 'alembic_0013.db').as_posix()}")
        try:
            with own.begin() as conn:
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "head")

            expected = {
                "purchase_order_items": {"ix_po_items_po_id"},
                "medicine_batches": {"ix_batches_branch_status_expiry"},
                "sales": {"ix_sales_branch_status_created"},
                "medicines": {"ix_medicines_ingredient_strength"},
            }
            insp = inspect(own)
            for table, idx_names in expected.items():
                have = {i["name"] for i in insp.get_indexes(table)}
                self.assertTrue(idx_names <= have, f"{table} missing {idx_names - have}")

            # Verify zero index drift between Alembic 0013 and SQLAlchemy Base.metadata
            with own.connect() as conn:
                mc = MigrationContext.configure(conn)
                diffs = compare_metadata(mc, Base.metadata)
            idx_diffs = [d for d in diffs if isinstance(d, tuple) and d[0] in ("add_index", "remove_index")]
            self.assertEqual(idx_diffs, [], f"Unexpected index drift: {idx_diffs}")

            # Downgrade to 0012 drops the 4 new indexes, then upgrade back to head restores them
            with own.begin() as conn:
                cfg.attributes["connection"] = conn
                command.downgrade(cfg, "0012_money_numeric_rest")
            insp = inspect(own)
            for table, idx_names in expected.items():
                have = {i["name"] for i in insp.get_indexes(table)}
                self.assertFalse(idx_names & have, f"{table} still had {idx_names & have} after downgrade")

            with own.begin() as conn:
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "head")
            insp = inspect(own)
            for table, idx_names in expected.items():
                have = {i["name"] for i in insp.get_indexes(table)}
                self.assertTrue(idx_names <= have, f"{table} missing {idx_names - have} after re-upgrade")
        finally:
            own.dispose()

        # Also verify the closing migration adds them idempotently
        run_closing_migration(engine)
        run_closing_migration(engine)
        insp_app = inspect(engine)
        for table, idx_names in {
            "purchase_order_items": {"ix_po_items_po_id"},
            "medicine_batches": {"ix_batches_branch_status_expiry"},
            "sales": {"ix_sales_branch_status_created"},
            "medicines": {"ix_medicines_ingredient_strength"},
        }.items():
            have = {i["name"] for i in insp_app.get_indexes(table)}
            self.assertTrue(idx_names <= have, f"app engine {table} missing {idx_names - have}")


if __name__ == "__main__":
    unittest.main()


class MovementCustomerIndexTests(unittest.TestCase):
    def test_indexes_exist_after_create_all(self):
        from sqlalchemy import inspect

        insp = inspect(engine)
        mov = {i["name"]: i["column_names"] for i in insp.get_indexes("stock_movements")}
        sal = {i["name"]: i["column_names"] for i in insp.get_indexes("sales")}
        self.assertEqual(mov["ix_stock_movements_reference"], ["reference_type", "reference_id", "created_at"])
        self.assertEqual(sal["ix_sales_customer_created"], ["customer_id", "created_at"])
        self.assertEqual(mov["ix_stock_movements_ledger"], ["branch_id", "medicine_id", "created_at", "movement_type", "quantity_change"])

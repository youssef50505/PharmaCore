"""Supplier lookups are indexed (migration 0051): the per-supplier queries on the Suppliers page use an index. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_supidx_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'si.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import inspect, text  # noqa: E402

from app.core.database import Base, engine  # noqa: E402
import app.models  # noqa: E402,F401

WANTED = {
    "purchase_orders": "ix_purchase_orders_supplier_status",
    "supplier_payments": "ix_supplier_payments_supplier_paid",
    "supplier_credit_notes": "ix_supplier_credit_notes_supplier",
    "medicine_batches": "ix_batches_supplier",
}


class SupplierIndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_indexes_exist(self):
        insp = inspect(engine)
        for table, name in WANTED.items():
            self.assertIn(name, {i["name"] for i in insp.get_indexes(table)}, table)

    @unittest.skipUnless(engine.dialect.name == "sqlite", "EXPLAIN QUERY PLAN is SQLite syntax; Postgres is covered by test_indexes_exist")
    def test_supplier_queries_use_the_indexes(self):
        with engine.connect() as c:
            for table, name in WANTED.items():
                plan = " ".join(str(r) for r in c.execute(text(f"EXPLAIN QUERY PLAN SELECT * FROM {table} WHERE supplier_id = 1")).fetchall())
                self.assertIn(name, plan, plan)

    def test_migration_matches_models(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("m0051", Path(__file__).resolve().parent.parent / "migrations/versions/0051_supplier_lookup_indexes.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        self.assertEqual({(n, t) for n, t, _ in m.INDEXES}, {(n, t) for t, n in WANTED.items()})


if __name__ == "__main__":
    unittest.main()

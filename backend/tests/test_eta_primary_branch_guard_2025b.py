"""Two guards for the primary-branch rule (#2025).

1. Every function that decides a document's identity passes `branch_ids`. A new `load_config` call inside one of them
   that forgets it would silently bring back the branch-1 default, and this test turns red instead.
2. Reading the branch list does not grow with the batch: one sale and ten sales cost the same number of statements.

`process_due` and `poll_submitted` are deliberately out of the first guard: their `load_config(settings)` calls only
read `.enabled` and build a status client, so they decide no identity. Their identity-building calls do pass
`branch_ids`, which the inventory in the PR body names line by line.
"""
import ast
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_eta_guard_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'eta.db').as_posix()}"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import event  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, Sale, SaleItem, SystemSetting, User  # noqa: E402
from app.modules.finance import einvoice_queue  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

IDENTITY_FUNCTIONS = {
    "branch_identity", "receipt_eta", "sale_payload", "enqueue_sale_receipt",
    "_ingest_sales", "_ingest_returns", "_ingest_full_refunds",
    "_retry_blocked_sales", "_retry_blocked_returns", "reissue", "return_receipt_eta",
}
SOURCES = [
    ROOT / "app/modules/finance/einvoice_config.py",
    ROOT / "app/modules/finance/einvoice_service.py",
    ROOT / "app/modules/finance/einvoice_queue.py",
]
SETTINGS = {
    "eta_enabled": "true", "eta_rin": "774552901", "eta_pos_serial": "POS-1", "eta_branch_code": "BR-1",
    "eta_branch_governorate": "Ismailia", "eta_branch_region_city": "Ismailia", "eta_branch_street": "Main",
    "eta_branch_building": "1", "eta_start_at": "2020-01-01", "pharmacy_name_ar": "صيدلية",
}


def _identity_calls(path: Path):
    """(function name, line, called name, has branch_ids) for every identity call in the file."""
    tree = ast.parse(path.read_text())
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name not in IDENTITY_FUNCTIONS:
            continue
        for call in ast.walk(node):
            if not isinstance(call, ast.Call):
                continue
            name = getattr(call.func, "id", None) or getattr(call.func, "attr", None)
            if name not in ("load_config", "branch_identity"):
                continue
            kwargs = {k.arg for k in call.keywords if k.arg}
            out.append((node.name, call.lineno, name, "branch_ids" in kwargs))
    return out


class IdentityCallsPassBranchIds(unittest.TestCase):
    def test_every_identity_call_names_the_branches(self):
        missing = []
        checked = 0
        for path in SOURCES:
            for fn, line, name, ok in _identity_calls(path):
                checked += 1
                if not ok:
                    missing.append(f"{path.name}:{line} {fn} -> {name}(...)")
        self.assertGreater(checked, 8, "the guard found almost nothing: it is not reading the right functions")
        self.assertEqual(missing, [], "these identity calls do not pass branch_ids: " + ", ".join(missing))


class BranchListIsReadOncePerBatch(unittest.TestCase):
    def _seed(self, sales: int):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            first = db.query(Branch).order_by(Branch.id).first()
            db.add(Branch(name_en="Second", name_ar="الفرع التاني", code="BR2", address=""))
            med = Medicine(name_en="Panadol", name_ar="بنادول", barcode="6221234567891",
                           purchase_price=25, selling_price=36.5)
            db.add(med)
            db.flush()
            cashier = db.query(User).order_by(User.id).first()
            for n in range(sales):
                sale = Sale(invoice_number=f"INV-{n}", branch_id=first.id, cashier_id=cashier.id,
                            subtotal=36.5, discount_amount=0.0, tax_amount=0.0, total_amount=36.5,
                            amount_paid=36.5, change_amount=0.0, payment_method="cash", status="completed",
                            created_at=clock.now())
                db.add(sale)
                db.flush()
                db.add(SaleItem(sale_id=sale.id, medicine_id=med.id, medicine_name_en="Panadol",
                                medicine_name_ar="بنادول", quantity=1, unit="box", unit_price=36.5, line_total=36.5))
            present = {row[0] for row in db.query(SystemSetting.key).all()}
            for k, v in SETTINGS.items():
                if k in present:
                    db.query(SystemSetting).filter(SystemSetting.key == k).update({SystemSetting.value: v})
                else:
                    db.add(SystemSetting(key=k, value=v))
            db.commit()
            return first.id
        finally:
            db.close()

    def _count_statements(self, sales: int):
        """(statements against the branches table, all statements) for one ingest pass."""
        self._seed(sales)
        db = SessionLocal()
        counter = {"branches": 0, "all": 0}

        def before(conn, cursor, statement, parameters, context, executemany):
            counter["all"] += 1
            if "FROM branches" in statement:
                counter["branches"] += 1

        event.listen(engine, "before_cursor_execute", before)
        try:
            settings = {k: v for k, v in SETTINGS.items()}
            from app.shared.services import get_settings_dict
            settings = get_settings_dict(db)
            einvoice_queue._ingest_sales(db, settings, clock.now() - timedelta(days=1), 100, clock.now())
        finally:
            event.remove(engine, "before_cursor_execute", before)
            db.close()
        return counter["branches"], counter["all"]

    def test_the_branch_list_is_read_once_however_big_the_batch(self):
        branches_one, all_one = self._count_statements(1)
        branches_ten, all_ten = self._count_statements(10)
        # the branch list is a property of the shop, not of the batch: one read for one sale, one read for ten
        self.assertEqual(branches_one, 1, f"the branch list was read {branches_one} times for one sale")
        self.assertEqual(branches_ten, 1, f"the branch list was read {branches_ten} times for ten sales")
        # every sale still costs its own insert: total statements grow with the batch, and that is not this guard
        self.assertGreater(all_ten, all_one)
        print(f"branches reads: 1 sale={branches_one}, 10 sales={branches_ten}; all statements: {all_one} vs {all_ten}")


if __name__ == "__main__":
    unittest.main()

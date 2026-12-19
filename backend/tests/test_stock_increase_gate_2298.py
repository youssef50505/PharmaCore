"""Stock appearing with no document behind it goes through one door, and the owner's limit sees it (#2298).

`stock_increase_limit_pct` was enforced on the manual stock screen only. The same shelf grew from three other doors -
a new batch, the Add-medicine CSV importer, and the catalogue importer - and none of them asked: a batch of 5,000
units answered 200 and put 250,000.00 of stock on the shelf, a CSV row of 4,000 answered 200 and put 200,000.00,
both with no approval and no review line, while the manual screen refused 51 units on a shelf of 100 with 422.

The numbers in this file are the ones measured in the issue, not illustrations.

The last test is the one that keeps it true: every place in `app/` that raises a batch's quantity has to be either
inside `stock_increase` or one of the documented movements that book their own way, and a new one fails the test by
name instead of opening the hole again in silence.
"""
import ast
import os
import re
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_stockgate_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'stockgate.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.errors import ApiError  # noqa: E402
from app.models import AuditLog, Branch, Medicine, MedicineBatch, User  # noqa: E402
from app.modules.catalog import medicines_service  # noqa: E402
from app.modules.inventory import stock_increase  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.schemas.catalog_inventory import BatchCreate  # noqa: E402

EXPIRY = clock.today() + timedelta(days=365)
APP = Path(__file__).resolve().parent.parent / "app"

# Every function that raises a batch quantity, and why it is allowed to write it itself. Each entry is a decision.
DOCUMENTED_INCREASES = {
    "modules/inventory/stock_increase.py::increase_stock": "the door itself",
    "modules/catalog/medicines_service.py::_add_medicine_batch_locked":
        "the new-batch screen: refuses through stock_increase.refuse_over_shelf, then writes its own row with the "
        "supplier, the manufacture date and the prices that only this screen has",
    "modules/inventory/stock_service.py::apply_stocktake": "an approved stock count: the count is the document",
    "modules/inventory/stock_service.py::adjust_inventory":
        "the manual stock screen: increase_approval.refuse_if_needed before it writes",
    "modules/inventory/branch_service.py::create_stock_transfer": "a branch transfer: the transfer is the document",
    "modules/inventory/transit_service.py::_pour": "stock arriving from transit: the transfer it belongs to",
    "modules/pos/returns_service.py::_receiving_batch_for_closed_lot": "a customer return into a closed lot",
    "modules/pos/returns_service.py::_put_sale_item_back": "a customer return: the return is the document",
    "modules/pos/returns_service.py::create_return_invoice": "a customer return: the return is the document",
    "modules/purchasing/purchases_service.py::_merge_into_batch": "a purchase receipt: the order and its receipt",
    "shared/stock_adjust.py::_adjust_loose": "a loose-unit correction inside a sale or a count, not new stock",
}

RAISE_PATTERNS = (
    r"quantity\s*=\s*MedicineBatch\.quantity\s*\+",
    r"\.quantity\s*=\s*(?:int\()?[^=]*\+\s*",
    r"\b\w+\.quantity\s*=\s*[^=]",
    r"MedicineBatch\([^)]*quantity\s*=",
)


def _raise_sites():
    """(file::function) for every place in app/ that raises a batch's quantity."""
    pattern = re.compile("|".join(RAISE_PATTERNS))
    found = {}
    for path in sorted(APP.rglob("*.py")):
        rel = path.relative_to(APP).as_posix()
        text = path.read_text(encoding="utf-8")
        if not pattern.search(text):
            continue
        spans = []
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                end = max((getattr(n, "lineno", node.lineno) for n in ast.walk(node)), default=node.lineno)
                spans.append((node.lineno, end, node.name))
        for match in pattern.finditer(text):
            line = text[:match.start()].count("\n") + 1
            inner = None
            for start, end, name in spans:
                if start <= line <= end and (inner is None or start > inner[0]):
                    inner = (start, name)
            key = f"{rel}::{inner[1] if inner else '<module>'}"
            found[key] = found.get(key, 0) + 1
    return found


def _settings_with_limit(db, pct="50"):
    from app.models import SystemSetting
    row = db.query(SystemSetting).filter(SystemSetting.key == "stock_increase_limit_pct").first()
    if row is None:
        row = SystemSetting(key="stock_increase_limit_pct", value=pct)
        db.add(row)
    else:
        row.value = pct
    db.commit()


class TheStockDoor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()

    def setUp(self):
        self.db = SessionLocal()
        self.branch = self.db.query(Branch).order_by(Branch.id).first()
        self.owner = self.db.query(User).filter(User.role == "admin").first()
        self.pharmacist = self.db.query(User).filter(User.role == "pharmacist").first() or self.owner
        self.med = self.db.query(Medicine).order_by(Medicine.id).first()
        _settings_with_limit(self.db, "50")

    def tearDown(self):
        self.db.rollback()
        self.db.close()

    def _shelf(self):
        return stock_increase.units_on_hand(self.db, self.med.id, self.branch.id)

    def _seed_shelf(self, units=100):
        type(self)._n = getattr(type(self), "_n", 0) + 1
        batch = MedicineBatch(medicine_id=self.med.id, branch_id=self.branch.id,
                              batch_number=f"GATE-{units}-{type(self)._n}",
                              expiry_date=EXPIRY, quantity=units, initial_quantity=units,
                              purchase_price=50.0, selling_price=68.0, status="active")
        self.db.add(batch)
        self.db.commit()
        return batch

    # --- the measured hole: a new lot, and the CSV import ------------------------------------------------

    def test_a_new_batch_of_5000_units_is_refused_for_a_pharmacist(self):
        """The issue's number: 5,000 units at 50.00 cost is 250,000.00, and it answered 200."""
        before = self._shelf()
        payload = BatchCreate(medicine_id=self.med.id, branch_id=self.branch.id, batch_number="HOLE-5000",
                              expiry_date=EXPIRY, quantity=5000, purchase_price=50.0)
        with self.assertRaises(ApiError) as caught:
            medicines_service.add_medicine_batch(self.db, self.pharmacist, payload)
        self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(caught.exception.code, "stock_increase_needs_approval")
        self.assertIsNone(self.db.query(MedicineBatch).filter(MedicineBatch.batch_number == "HOLE-5000").first(),
                          "a refused batch was written anyway")
        self.assertEqual(self._shelf(), before, "the shelf moved on a refusal")

    def test_the_owner_adding_the_same_batch_goes_through_and_leaves_the_review_line(self):
        before = self._shelf()
        payload = BatchCreate(medicine_id=self.med.id, branch_id=self.branch.id, batch_number="OWNER-5000",
                              expiry_date=EXPIRY, quantity=5000, purchase_price=50.0)
        medicines_service.add_medicine_batch(self.db, self.owner, payload)
        self.assertEqual(self._shelf(), before + 5000)
        line = (self.db.query(AuditLog)
                .filter(AuditLog.action == "STOCK_INCREASE_OVER_LIMIT")
                .order_by(AuditLog.id.desc()).first())
        self.assertIsNotNone(line, "an over-limit increase by the owner left no review line")
        self.assertIn("batch_create", line.details)

    def test_a_csv_row_of_4000_units_goes_through_the_same_door(self):
        """The issue's second number: 4,000 units at 50.00 is 200,000.00, and it answered 200."""
        before = self._shelf()
        with self.assertRaises(ApiError) as caught:
            stock_increase.increase_stock(self.db, user=self.pharmacist, medicine=self.med, branch_id=self.branch.id,
                                          quantity=4000, source="csv_import", batch_number="CSV-4000",
                                          expiry_date=EXPIRY)
        self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(self._shelf(), before)

    def test_the_limit_does_not_fire_when_the_owner_never_set_one(self):
        """A shop that never asked for a limit keeps behaving exactly as before: the mechanism ships switched off."""
        _settings_with_limit(self.db, "")
        before = self._shelf()
        stock_increase.increase_stock(self.db, user=self.pharmacist, medicine=self.med, branch_id=self.branch.id,
                                      quantity=4000, source="csv_import", batch_number="NOLIMIT", expiry_date=EXPIRY)
        self.assertEqual(self._shelf(), before + 4000)

    def test_an_increase_inside_the_limit_still_goes_through(self):
        before = self._shelf()
        stock_increase.increase_stock(self.db, user=self.pharmacist, medicine=self.med, branch_id=self.branch.id,
                                      quantity=20, source="csv_import", batch_number="OK-20", expiry_date=EXPIRY)
        self.assertEqual(self._shelf(), before + 20)

    # --- the door itself ---------------------------------------------------------------------------------

    def test_every_increase_goes_through_one_function(self):
        """A new route that raises a quantity without asking fails here, by function, instead of opening the hole."""
        sites = _raise_sites()
        unexplained = {k: n for k, n in sites.items() if k not in DOCUMENTED_INCREASES}
        self.assertEqual(unexplained, {}, "these functions raise a batch quantity and are neither the door nor a "
                                          "documented movement: route them through stock_increase, or add them here "
                                          "with the reason they book their own way")
        gone = [k for k in DOCUMENTED_INCREASES if k not in sites]
        self.assertEqual(gone, [], "these are listed as raising a quantity but no longer do, so the list is stale")

    def test_the_new_batch_screen_asks_the_door_before_it_writes(self):
        """The file that owns the 5,000-unit hole is allowlisted only because it calls the door first."""
        source = (APP / "modules/catalog/medicines_service.py").read_text(encoding="utf-8")
        guard = source.index("stock_increase.refuse_over_shelf")
        write = source.index("batch = MedicineBatch(", guard)
        self.assertLess(guard, write, "the new-batch screen writes the row before it asks the door")

    def test_the_guard_is_the_same_rule_as_the_manual_screen(self):
        """One rule, not two: the shelf baseline and the two refusals come from increase_approval."""
        import inspect
        source = inspect.getsource(stock_increase)
        self.assertIn("increase_approval.refuse_if_needed_for_shelf", source)
        tree = ast.parse(source)
        names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        self.assertIn("refuse_if_needed_for_shelf", names)


class TheEndpointItselfAsks(unittest.TestCase):
    """The guard is in the service the endpoint calls, not in a screen: a raw HTTP caller gets the same answer.

    A guard that lives in the form is a guard any script with a token walks around. This drives
    `POST /api/medicines/batches` with a request and no UI at all.
    """

    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from app.main import app
        cls.c = TestClient(app)
        cls.h = {}
        for role, password in (("admin", "admin123"), ("pharmacist", "pharma123")):
            r = cls.c.post("/api/auth/login", json={"username": role, "password": password})
            assert r.status_code == 200, r.text
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h["admin"], json={"branch_id": 1, "opening_cash": 0})
        assert r.status_code == 200, r.text

    def setUp(self):
        self.db = SessionLocal()
        _settings_with_limit(self.db, "50")
        self.med = self.db.query(Medicine).order_by(Medicine.id).first()
        self.before = stock_increase.units_on_hand(self.db, self.med.id, 1)

    def tearDown(self):
        self.db.rollback()
        self.db.close()

    def _post_batch(self, role, number, quantity):
        return self.c.post("/api/medicines/batches", headers=self.h[role], json={
            "medicine_id": self.med.id, "branch_id": 1, "batch_number": number,
            "expiry_date": EXPIRY.isoformat(), "quantity": quantity, "purchase_price": 50.0,
        })

    def test_a_pharmacists_5000_unit_batch_over_http_is_refused_and_the_shelf_does_not_move(self):
        r = self._post_batch("pharmacist", "HTTP-5000", 5000)
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json().get("code"), "stock_increase_needs_approval", r.text)
        self.db.expire_all()
        self.assertEqual(stock_increase.units_on_hand(self.db, self.med.id, 1), self.before)

    def test_the_owner_over_http_goes_through_and_leaves_the_review_line(self):
        r = self._post_batch("admin", "HTTP-OWNER-5000", 5000)
        self.assertEqual(r.status_code, 200, r.text)
        self.db.expire_all()
        self.assertEqual(stock_increase.units_on_hand(self.db, self.med.id, 1), self.before + 5000)
        line = (self.db.query(AuditLog).filter(AuditLog.action == "STOCK_INCREASE_OVER_LIMIT")
                .order_by(AuditLog.id.desc()).first())
        self.assertIsNotNone(line)
        self.assertIn("batch_create", line.details)


if __name__ == "__main__":
    unittest.main()

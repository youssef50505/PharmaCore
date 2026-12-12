"""Expirations page matrix: the /api/expirations surface the Expirations screen calls.

One case per behaviour the page depends on, grouped as the page itself is:

  list         payload shape, bucket boundaries (0 / 30 / 31 / 90 / 91 days), `days` filter, paging, branch filter
  actions      dispose and return-to-supplier: status, quantity, movement, expense, supplier balance, audit row
  idempotency  a second or racing action never books a second loss
  errors       404 batch_not_found, 400 batch_empty, 422 bad action, 401 / 403 role and page gates
  permissions  admin / pharmacist / assistant / delivery / other-branch staff on each endpoint
  ledger       what the stock ledger and the expense list show after an action

Isolated temporary SQLite database; demo data seeded once per module. Counts and buckets are read by batch id,
because the seeded demo data shares the same branch.
"""
import os
import sys
import tempfile
import threading
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_exppage_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'exppage.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Expense, MedicineBatch, StockMovement, Supplier, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

ROLES = {
    "admin": ("admin", "admin123"),
    "pharmacist": ("pharmacist", "pharma123"),
    "assistant": ("assistant", "assist123"),
    "delivery": ("delivery", "deliver123"),
    "other_branch": ("inventory", "inv123"),  # a pharmacist of the second branch
}
ACTION_ROLES = ("admin", "pharmacist")
BUCKETS = ("expired", "critical_30", "warning_90", "safe", "disposed_or_returned")


def day(offset):
    return (clock.today() + timedelta(days=offset)).isoformat()


class Api:
    def __init__(self, client):
        self.client = client
        self.headers = {}
        for role, (username, password) in ROLES.items():
            sec.clear_failed_logins(f"login:{username}")
            r = client.post("/api/auth/login", json={"username": username, "password": password})
            assert r.status_code == 200, r.text
            self.headers[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        db = SessionLocal()
        try:
            self.main = db.query(User).filter(User.username == "admin").first().branch_id
            self.other = db.query(User).filter(User.username == "inventory").first().branch_id
        finally:
            db.close()
        assert self.main != self.other
        self._n = 0

    def call(self, role, method, path, **params):
        return self.client.request(method, path, headers=self.headers.get(role, {}), params=params)

    def listing(self, role="admin", **params):
        r = self.call(role, "GET", "/api/expirations", **params)
        assert r.status_code == 200, r.text
        return r

    def find(self, batch_id, role="admin", **params):
        """(bucket name, row) of a batch in the list, or (None, None) when it is not listed."""
        data = self.listing(role, **params).json()
        for name in BUCKETS:
            for row in data["buckets"][name]:
                if row["id"] == batch_id:
                    return name, row
        return None, None

    def act(self, batch_id, action="dispose", role="admin", **params):
        return self.call(role, "POST", f"/api/expirations/{batch_id}/action", action=action, **params)

    def medicine(self, purchase_price=10.0):
        self._n += 1
        r = self.call_json("admin", "POST", "/api/medicines", {
            "name_en": f"Exp Matrix {self._n}", "name_ar": f"دواء انتهاء {self._n}",
            "barcode": f"EXPMX-{self._n}", "purchase_price": purchase_price, "selling_price": purchase_price * 2, "min_stock": 1,
        })
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def call_json(self, role, method, path, body):
        return self.client.request(method, path, json=body, headers=self.headers[role])

    def batch(self, expiry_offset=-1, quantity=10, price=10.0, branch_id=None, supplier_id=None):
        """A batch on the shelf. One that is already expired cannot be created through the API any more (POST refuses
        it with 400 batch_expired, the same rule the purchase path applies), so the fixture creates it live and dates
        it back in the table: the state a shelf check reaches through PATCH /api/medicines/batches/{id}."""
        self._n += 1
        mid = self.medicine(price)
        live = expiry_offset > 0
        r = self.call_json("admin", "POST", "/api/medicines/batches", {
            "medicine_id": mid, "branch_id": branch_id or self.main, "batch_number": f"EXB{self._n}",
            "expiry_date": day(expiry_offset) if live else day(365), "quantity": quantity, "purchase_price": price,
        })
        assert r.status_code == 200, r.text
        bid = r.json()["id"]
        if not live or supplier_id is not None:
            changes = {}
            if not live:
                changes.update({"expiry_date": date.fromisoformat(day(expiry_offset)), "status": "expired"})
            if supplier_id is not None:
                changes["supplier_id"] = supplier_id
            db = SessionLocal()
            try:
                db.query(MedicineBatch).filter(MedicineBatch.id == bid).update(changes)
                db.commit()
            finally:
                db.close()
        return bid

    def supplier(self, balance):
        db = SessionLocal()
        try:
            s = Supplier(name_en=f"Exp Supplier {self._n}", name_ar="مورد", balance_due=balance)
            db.add(s)
            db.commit()
            return s.id
        finally:
            db.close()

    def supplier_balance(self, supplier_id):
        db = SessionLocal()
        try:
            return float(db.query(Supplier).filter(Supplier.id == supplier_id).first().balance_due)
        finally:
            db.close()

    def row(self, batch_id):
        db = SessionLocal()
        try:
            b = db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).first()
            return b.quantity, b.status
        finally:
            db.close()

    def movements(self, batch_id):
        db = SessionLocal()
        try:
            return [(m.movement_type, m.quantity_change, float(m.unit_cost), m.reason) for m in
                    db.query(StockMovement).filter(StockMovement.batch_id == batch_id).order_by(StockMovement.id).all()]
        finally:
            db.close()

    def losses(self, branch_id=None):
        db = SessionLocal()
        try:
            q = db.query(Expense).filter(Expense.category == "damage_loss")
            if branch_id:
                q = q.filter(Expense.branch_id == branch_id)
            return [(e.description, float(e.amount), e.branch_id) for e in q.order_by(Expense.id).all()]
        finally:
            db.close()

    def audit(self, action, batch_id):
        db = SessionLocal()
        try:
            return db.query(AuditLog).filter(AuditLog.action == action, AuditLog.entity_id == str(batch_id)).count()
        finally:
            db.close()


@pytest.fixture(scope="module")
def api():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_database(db)
    finally:
        db.close()
    with TestClient(app) as client:
        yield Api(client)
    engine.dispose()


# ---------------------------------------------------------------------------
# List: the payload the page renders
# ---------------------------------------------------------------------------
def test_list_returns_every_field_the_page_reads(api):
    """A silent rename on any of these breaks a tile or a column without any test failing."""
    batch = api.batch(expiry_offset=-3, quantity=4, price=12.5)
    r = api.listing("admin", branch_id=api.main)
    data = r.json()
    assert set(data) == {"counts", "buckets"}
    assert {"expired", "critical_30", "warning_90", "safe", "expired_value", "near_expiry_value"} <= set(data["counts"])
    assert set(data["buckets"]) == set(BUCKETS)
    assert r.headers["X-Total-Count"].isdigit()

    _, row = api.find(batch, branch_id=api.main)
    assert {"id", "medicine_id", "medicine_name_en", "medicine_name_ar", "barcode", "branch_name_en", "branch_name_ar",
            "supplier_name", "batch_number", "expiry_date", "days_left", "quantity", "cost_value", "status"} <= set(row)
    assert (row["quantity"], row["days_left"], row["status"], row["cost_value"]) == (4, -3, "expired", 50.0)
    assert row["expiry_date"] == day(-3)


@pytest.mark.parametrize("offset,bucket,status", [
    (-30, "expired", "expired"),
    (-1, "expired", "expired"),
    (0, "expired", "expired"),          # expires today: not sellable any more, listed as expired
    (1, "critical_30", "active"),
    (30, "critical_30", "active"),      # last day of the critical window
    (31, "warning_90", "active"),
    (90, "warning_90", "active"),       # last day of the warning window
    (91, "safe", "active"),
    (1000, "safe", "active"),
])
def test_bucket_boundaries(api, offset, bucket, status):
    batch = api.batch(expiry_offset=offset)
    name, row = api.find(batch, branch_id=api.main)
    assert name == bucket, f"{offset} days left landed in {name}"
    assert row["days_left"] == offset and row["status"] == status


def test_counts_and_values_follow_the_buckets(api):
    before = api.listing("admin", branch_id=api.main).json()["counts"]
    api.batch(expiry_offset=-2, quantity=3, price=10.0)    # expired value +30
    api.batch(expiry_offset=10, quantity=2, price=5.0)     # critical, near-expiry value +10
    api.batch(expiry_offset=60, quantity=4, price=2.5)     # warning, near-expiry value +10
    api.batch(expiry_offset=200, quantity=9, price=100.0)  # safe: in no value tile
    after = api.listing("admin", branch_id=api.main).json()["counts"]
    assert after["expired"] - before["expired"] == 1
    assert after["critical_30"] - before["critical_30"] == 1
    assert after["warning_90"] - before["warning_90"] == 1
    assert after["safe"] - before["safe"] == 1
    assert after["expired_value"] - before["expired_value"] == pytest.approx(30.0, abs=0.02)
    assert after["near_expiry_value"] - before["near_expiry_value"] == pytest.approx(20.0, abs=0.02)


def test_list_is_ordered_soonest_expiry_first_per_bucket(api):
    ids = [api.batch(expiry_offset=o) for o in (-1, -20, -7)]
    rows = api.listing("admin", branch_id=api.main).json()["buckets"]["expired"]
    mine = [r for r in rows if r["id"] in ids]
    assert [r["days_left"] for r in mine] == [-20, -7, -1]


def test_a_batch_with_no_stock_is_not_listed(api):
    batch = api.batch(expiry_offset=-4, quantity=1)
    assert api.act(batch).status_code == 200
    assert api.find(batch, branch_id=api.main) == (None, None)


@pytest.mark.parametrize("days,listed", [(0, {-5, 0}), (30, {-5, 0, 30}), (31, {-5, 0, 30, 31})])
def test_days_filter_boundaries(api, days, listed):
    ids = {o: api.batch(expiry_offset=o) for o in (-5, 0, 30, 31, 120)}
    data = api.listing("admin", branch_id=api.main, days=days).json()["buckets"]
    seen = {r["id"] for name in BUCKETS for r in data[name]}
    assert {o for o, bid in ids.items() if bid in seen} == listed


def test_days_filter_rejects_out_of_range_values(api):
    assert api.call("admin", "GET", "/api/expirations", days=-1).status_code == 422
    assert api.call("admin", "GET", "/api/expirations", days=3651).status_code == 422
    assert api.call("admin", "GET", "/api/expirations", days=3650).status_code == 200


def test_paging_headers_and_validation(api):
    for o in (-3, -2, -1):
        api.batch(expiry_offset=o)
    full = api.listing("admin", branch_id=api.main)
    total = int(full.headers["X-Total-Count"])
    first = api.listing("admin", branch_id=api.main, limit=2)
    second = api.listing("admin", branch_id=api.main, limit=2, offset=2)
    assert int(first.headers["X-Total-Count"]) == total > 2

    def ids(resp):
        return [r["id"] for name in BUCKETS for r in resp.json()["buckets"][name]]

    assert len(ids(first)) == 2 and len(ids(second)) == 2
    assert set(ids(first)).isdisjoint(ids(second))
    assert api.call("admin", "GET", "/api/expirations", limit=0).status_code == 422
    assert api.call("admin", "GET", "/api/expirations", offset=-1).status_code == 422


def test_branch_filter_separates_branches(api):
    mine = api.batch(expiry_offset=-1, branch_id=api.main)
    theirs = api.batch(expiry_offset=-1, branch_id=api.other)
    assert api.find(mine, branch_id=api.main)[0] == "expired"
    assert api.find(theirs, branch_id=api.main) == (None, None)
    assert api.find(theirs, branch_id=api.other)[0] == "expired"
    assert api.find(theirs)[0] == "expired"  # the owner without a filter sees every branch


# ---------------------------------------------------------------------------
# Actions: dispose and return to supplier
# ---------------------------------------------------------------------------
def test_dispose_clears_stock_and_books_the_loss_once(api):
    batch = api.batch(expiry_offset=-1, quantity=10, price=12.5)
    losses_before = len(api.losses(api.main))
    r = api.act(batch, "dispose", reason="expired on shelf")
    assert r.status_code == 200, r.text
    # the answer names its units since #1631: ten boxes, no loose tablets, and the tablets the ledger moved
    assert r.json() == {"status": "disposed", "cleared_quantity": 10, "cleared_boxes": 10,
                        "cleared_loose_tablets": 0, "cleared_tablets": 10}
    assert api.row(batch) == (0, "disposed")

    moves = api.movements(batch)
    assert moves[-1] == ("disposal", -10, 12.5, "expired on shelf")
    losses = api.losses(api.main)
    assert len(losses) == losses_before + 1
    description, amount, branch = losses[-1]
    assert amount == 125.0 and branch == api.main and "EXB" in description and "10 units" in description
    assert api.audit("BATCH_DISPOSE", batch) == 1


def test_dispose_without_reason_uses_the_default_reason(api):
    batch = api.batch(expiry_offset=-1, quantity=2)
    assert api.act(batch, "dispose").status_code == 200
    assert api.movements(batch)[-1][3] == "Expired batch dispose"


def test_return_to_supplier_books_no_loss_and_lowers_the_balance(api):
    supplier = api.supplier(balance=500.0)
    batch = api.batch(expiry_offset=-1, quantity=10, price=12.5, supplier_id=supplier)
    losses_before = len(api.losses())
    r = api.act(batch, "return_supplier", reason="credit note")
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "returned", "cleared_quantity": 10, "cleared_boxes": 10,
                        "cleared_loose_tablets": 0, "cleared_tablets": 10}
    assert api.row(batch) == (0, "returned")
    assert api.movements(batch)[-1] == ("return_supplier", -10, 12.5, "credit note")
    assert len(api.losses()) == losses_before  # sent back, not written off
    assert api.supplier_balance(supplier) == 375.0  # 500 - 10 x 12.5
    assert api.audit("BATCH_RETURN_SUPPLIER", batch) == 1


def test_return_to_supplier_never_pushes_the_balance_below_zero(api):
    supplier = api.supplier(balance=20.0)
    batch = api.batch(expiry_offset=-1, quantity=10, price=12.5, supplier_id=supplier)  # worth 125
    assert api.act(batch, "return_supplier").status_code == 200
    assert api.supplier_balance(supplier) == 0.0


def test_return_without_a_supplier_is_refused_and_leaves_the_shelf_alone(api):
    """Was: the return cleared the stock and marked the lot returned with no supplier behind it, so the shelf went down
    and nothing in the books said where it went. Now the action is refused before anything is written (#1787)."""
    batch = api.batch(expiry_offset=-1, quantity=3)
    before = api.row(batch)
    losses = api.losses(api.main)
    r = api.act(batch, "return_supplier")
    assert r.status_code == 400 and r.json()["code"] == "batch_has_no_supplier"
    assert api.row(batch) == before == (3, "expired"), "the shelf and the lot's status are untouched"
    assert api.losses(api.main) == losses, "a refusal books nothing"


def test_action_is_not_limited_to_expired_batches(api):
    """Documents today's behaviour: the endpoint does not check the expiry date, so a live batch can be written off."""
    batch = api.batch(expiry_offset=200, quantity=2)
    assert api.act(batch, "dispose", reason="damaged").status_code == 200
    assert api.row(batch) == (0, "disposed")


def test_disposed_bucket_stays_empty_because_zero_stock_rows_are_filtered_out(api):
    """Zero-stock rows are filtered out of the list, so the disposed/returned bucket stays empty."""
    batch = api.batch(expiry_offset=-1)
    assert api.act(batch).status_code == 200
    assert api.find(batch, branch_id=api.main) == (None, None)
    assert api.listing("admin", branch_id=api.main).json()["buckets"]["disposed_or_returned"] == []


def test_money_is_exact_on_fractional_prices(api):
    batch = api.batch(expiry_offset=-1, quantity=3, price=0.1)
    assert api.act(batch).status_code == 200
    assert api.losses(api.main)[-1][1] == pytest.approx(0.3, abs=0.001)


# ---------------------------------------------------------------------------
# Idempotency and concurrency
# ---------------------------------------------------------------------------
def test_second_dispose_is_refused_and_books_nothing(api):
    batch = api.batch(expiry_offset=-1, quantity=5, price=4.0)
    assert api.act(batch).status_code == 200
    losses = api.losses(api.main)
    moves = api.movements(batch)
    again = api.act(batch)
    assert again.status_code == 400 and again.json()["code"] == "batch_empty"
    assert api.losses(api.main) == losses
    assert api.movements(batch) == moves
    assert api.audit("BATCH_DISPOSE", batch) == 1


def test_dispose_then_return_is_refused_and_keeps_the_first_outcome(api):
    batch = api.batch(expiry_offset=-1, quantity=5)
    assert api.act(batch, "dispose").status_code == 200
    r = api.act(batch, "return_supplier")
    # the supplier check comes before the empty check: a lot with no supplier is refused whatever is left in it
    assert r.status_code == 400 and r.json()["code"] == "batch_has_no_supplier"
    assert api.row(batch) == (0, "disposed"), "the first outcome stands"


def test_the_way_out_the_refusal_names_works(api):
    """The refusal tells the pharmacist to dispose of the lot instead, so the loss is recorded. That path has to work:
    a refused return leaves the lot on the shelf, and disposing of it books exactly one loss."""
    batch = api.batch(expiry_offset=-1, quantity=5, price=2.0)
    losses = api.losses(api.main)
    assert api.act(batch, "return_supplier").status_code == 400
    assert api.losses(api.main) == losses
    assert api.act(batch, "dispose", reason="no supplier to return to").status_code == 200
    assert api.row(batch) == (0, "disposed")
    assert len(api.losses(api.main)) == len(losses) + 1, "disposing books the loss the return could not"


def test_two_parallel_disposals_book_one_loss(api):
    batch = api.batch(expiry_offset=-1, quantity=8, price=3.0)
    before = len(api.losses(api.main))
    gate = threading.Barrier(2)
    codes = []

    def go():
        gate.wait()
        codes.append(api.act(batch).status_code)

    threads = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [200, 400], codes
    assert len(api.losses(api.main)) == before + 1
    assert len([m for m in api.movements(batch) if m[0] == "disposal"]) == 1


# ---------------------------------------------------------------------------
# Every error code
# ---------------------------------------------------------------------------
def test_unknown_batch_is_404_batch_not_found(api):
    r = api.act(99_999_999)
    assert r.status_code == 404 and r.json()["code"] == "batch_not_found"


def test_zero_stock_batch_is_400_batch_empty(api):
    batch = api.batch(expiry_offset=-1, quantity=1)
    assert api.act(batch).status_code == 200
    r = api.act(batch)
    assert r.status_code == 400 and r.json()["code"] == "batch_empty"


@pytest.mark.parametrize("bad", ["burn", "", "DISPOSE", "dispose;", "return"])
def test_unknown_action_is_422_and_changes_nothing(api, bad):
    batch = api.batch(expiry_offset=-1, quantity=4)
    r = api.call("admin", "POST", f"/api/expirations/{batch}/action", action=bad)
    assert r.status_code == 422
    assert api.row(batch) == (4, "expired")


def test_missing_action_is_422(api):
    batch = api.batch(expiry_offset=-1, quantity=4)
    assert api.call("admin", "POST", f"/api/expirations/{batch}/action").status_code == 422
    assert api.row(batch) == (4, "expired")


def test_non_numeric_batch_id_is_422(api):
    assert api.call("admin", "POST", "/api/expirations/abc/action", action="dispose").status_code == 422


def test_unauthenticated_calls_are_401(api):
    batch = api.batch(expiry_offset=-1, quantity=4)
    assert api.call("nobody", "GET", "/api/expirations").status_code == 401
    assert api.call("nobody", "POST", f"/api/expirations/{batch}/action", action="dispose").status_code == 401
    assert api.row(batch) == (4, "expired")


def test_garbage_token_is_401(api):
    r = api.client.get("/api/expirations", headers={"Authorization": "Bearer not-a-token"})
    assert r.status_code == 401


# ---------------------------------------------------------------------------
# Every role
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("role,status", [("admin", 200), ("pharmacist", 200), ("assistant", 403), ("delivery", 403)])
def test_who_can_open_the_page(api, role, status):
    r = api.call(role, "GET", "/api/expirations")
    assert r.status_code == status, r.text
    if status == 403:
        assert r.json()["code"] == "page_forbidden"


@pytest.mark.parametrize("role,allowed", [("admin", True), ("pharmacist", True), ("assistant", False), ("delivery", False)])
def test_who_can_dispose(api, role, allowed):
    batch = api.batch(expiry_offset=-1, quantity=6, price=2.0)
    losses = len(api.losses(api.main))
    r = api.act(batch, "dispose", role=role)
    if allowed:
        assert r.status_code == 200, r.text
        assert api.row(batch) == (0, "disposed") and len(api.losses(api.main)) == losses + 1
    else:
        assert r.status_code == 403, r.text
        assert api.row(batch) == (6, "expired")  # a refusal writes nothing
        assert len(api.losses(api.main)) == losses
        assert api.movements(batch)[-1][0] != "disposal"


@pytest.mark.parametrize("role,allowed", [("admin", True), ("pharmacist", True), ("assistant", False), ("delivery", False)])
def test_who_can_return_to_supplier(api, role, allowed):
    # a supplier, so this measures the role and not the "no supplier" refusal (#1787)
    batch = api.batch(expiry_offset=-1, quantity=6, supplier_id=api.supplier(0))
    r = api.act(batch, "return_supplier", role=role)
    assert r.status_code == (200 if allowed else 403), r.text
    assert api.row(batch) == ((0, "returned") if allowed else (6, "expired"))


def test_other_branch_staff_see_only_their_own_branch(api):
    mine = api.batch(expiry_offset=-1, branch_id=api.main)
    theirs = api.batch(expiry_offset=-1, branch_id=api.other)
    assert api.find(theirs, role="other_branch")[0] == "expired"
    assert api.find(mine, role="other_branch") == (None, None)
    asked = api.call("other_branch", "GET", "/api/expirations", branch_id=api.main)
    assert asked.status_code == 403


def test_other_branch_staff_cannot_act_on_a_foreign_batch(api):
    batch = api.batch(expiry_offset=-1, quantity=7, branch_id=api.main)
    losses = len(api.losses())
    r = api.act(batch, "dispose", role="other_branch")
    assert r.status_code == 404 and r.json()["code"] == "batch_not_found"  # the batch is not even visible
    assert api.row(batch) == (7, "expired") and len(api.losses()) == losses


def test_other_branch_staff_can_act_on_their_own_batch_and_the_loss_lands_in_that_branch(api):
    batch = api.batch(expiry_offset=-1, quantity=2, price=5.0, branch_id=api.other)
    assert api.act(batch, "dispose", role="other_branch").status_code == 200
    assert api.losses(api.other)[-1][1:] == (10.0, api.other)


def test_owner_can_act_on_any_branch(api):
    batch = api.batch(expiry_offset=-1, quantity=2, branch_id=api.other)
    assert api.act(batch, "dispose", role="admin").status_code == 200


def test_owner_page_deny_closes_both_endpoints(api):
    users = api.call("admin", "GET", "/api/users").json()
    pid = next(u["id"] for u in users if u["username"] == "pharmacist")
    batch = api.batch(expiry_offset=-1, quantity=3)

    def deny(rules):
        r = api.client.put(f"/api/users/{pid}/permissions", headers=api.headers["admin"], json={"allow": [], "deny": rules})
        assert r.status_code == 200, r.text

    try:
        deny(["page:expirations"])
        for r in (api.call("pharmacist", "GET", "/api/expirations"), api.act(batch, "dispose", role="pharmacist")):
            assert r.status_code == 403 and r.json()["code"] == "page_forbidden"
        assert api.row(batch) == (3, "expired")
    finally:
        deny([])
    assert api.act(batch, "dispose", role="pharmacist").status_code == 200


# ---------------------------------------------------------------------------
# Ledger effects
# ---------------------------------------------------------------------------
def test_stock_movement_records_who_what_and_how_much(api):
    batch = api.batch(expiry_offset=-1, quantity=9, price=7.0)
    assert api.act(batch, "dispose", role="pharmacist", reason="ledger check").status_code == 200
    db = SessionLocal()
    try:
        move = db.query(StockMovement).filter(StockMovement.batch_id == batch, StockMovement.movement_type == "disposal").one()
        pharmacist = db.query(User).filter(User.username == "pharmacist").first()
        assert (move.quantity_change, float(move.unit_cost), move.user_id, move.branch_id) == (-9, 7.0, pharmacist.id, api.main)
    finally:
        db.close()


def test_expense_is_recorded_as_an_internal_loss_dated_today(api):
    batch = api.batch(expiry_offset=-1, quantity=1, price=3.0)
    assert api.act(batch, "dispose").status_code == 200
    db = SessionLocal()
    try:
        e = db.query(Expense).filter(Expense.category == "damage_loss").order_by(Expense.id.desc()).first()
        assert e.payment_method == "internal" and e.expense_date == clock.today() and float(e.amount) == 3.0
    finally:
        db.close()


def test_disposal_shows_in_the_inventory_page_and_stock_ledger(api):
    batch = api.batch(expiry_offset=-1, quantity=4, price=6.0)
    assert api.act(batch).status_code == 200
    rows = api.call("admin", "GET", "/api/inventory/overview", branch_id=api.main, batch_status="disposed", batch_limit=1000).json()["batches"]
    assert any(b["id"] == batch and b["status"] == "disposed" and b["quantity"] == 0 for b in rows)
    ledger = api.call("admin", "GET", "/api/inventory/stock-ledger", branch_id=api.main)
    assert ledger.status_code == 200, ledger.text


def test_disposal_lowers_valuation_by_cost_of_the_cleared_units(api):
    """Expired stock is not valued; a live batch written off is."""
    batch = api.batch(expiry_offset=120, quantity=5, price=4.0)
    before = api.call("admin", "GET", "/api/inventory/overview", branch_id=api.main).json()["valuation"]
    assert api.act(batch, "dispose").status_code == 200
    after = api.call("admin", "GET", "/api/inventory/overview", branch_id=api.main).json()["valuation"]
    assert before["cost_value"] - after["cost_value"] == pytest.approx(20.0, abs=0.02)
    assert before["total_active_units"] - after["total_active_units"] == 5

"""Inventory page matrix: the /api/inventory/* surface the Inventory screen calls.

One case per behaviour the page depends on, grouped as the page itself is:

  overview    valuation, batch list (server-side search / status / branch / paging), reorder rows, movements
  adjust      stock in, stock out, damage (expense), return to supplier, and every refusal
  stocktake   variance application, sales-while-counting reconciliation, duplicates, owner-approval limit
  permissions admin / pharmacist / assistant / delivery on each endpoint, and cost visibility
  concurrency two writers on one batch: no oversell, no lost update

Isolated temporary SQLite database; demo data seeded once per module.
"""
import os
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_invpage_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'invpage.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Expense, Medicine, MedicineBatch, StockMovement, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

ROLES = {
    "admin": ("admin", "admin123"),
    "pharmacist": ("pharmacist", "pharma123"),
    "assistant": ("assistant", "assist123"),
    "delivery": ("delivery", "deliver123"),
}
INVENTORY_PAGE_ROLES = ("admin", "pharmacist")
LATER = lambda days=365: (clock.today() + timedelta(days=days)).isoformat()  # noqa: E731
MAX_UNITS = 100_000_000


class Api:
    """A logged-in TestClient plus the handful of fixtures the matrix needs."""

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
            self.branch_main = db.query(User).filter(User.username == "admin").first().branch_id
            self.branch_other = db.query(User).filter(User.username == "inventory").first().branch_id
        finally:
            db.close()
        self._n = 0

    # -- raw calls -----------------------------------------------------------
    def call(self, role, method, path, body=None, **params):
        return self.client.request(method, path, json=body, headers=self.headers[role], params=params)

    def overview(self, role="admin", **params):
        r = self.call(role, "GET", "/api/inventory/overview", **params)
        assert r.status_code == 200, r.text
        return r.json()

    # -- fixtures ------------------------------------------------------------
    def medicine(self, name_en="Matrix Med", name_ar="دواء مصفوفة", purchase_price=10.0, selling_price=20.0, min_stock=5):
        self._n += 1
        r = self.call("admin", "POST", "/api/medicines", {
            "name_en": f"{name_en} {self._n}", "name_ar": f"{name_ar} {self._n}",
            "barcode": f"MATRIX-{self._n}", "purchase_price": purchase_price,
            "selling_price": selling_price, "min_stock": min_stock,
        })
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def batch(self, medicine_id, quantity=10, expiry=None, branch_id=None, batch_number=None, purchase_price=10.0):
        self._n += 1
        r = self.call("admin", "POST", "/api/medicines/batches", {
            "medicine_id": medicine_id, "branch_id": branch_id or self.branch_main,
            "batch_number": batch_number or f"MX{self._n}", "expiry_date": expiry or LATER(),
            "quantity": quantity, "purchase_price": purchase_price,
        })
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def expired_batch(self, medicine_id, quantity=5, days_ago=1, purchase_price=10.0, branch_id=None):
        """A lot that is already expired. POST refuses an expired expiry now, so it is created live and dated back
        in the table - what PATCH /api/medicines/batches/{id} does when a shelf check finds the date has passed."""
        batch = self.batch(medicine_id, quantity=quantity, expiry=LATER(30), purchase_price=purchase_price,
                           branch_id=branch_id)
        db = SessionLocal()
        try:
            db.query(MedicineBatch).filter(MedicineBatch.id == batch).update(
                {"expiry_date": clock.today() - timedelta(days=days_ago), "status": "expired"})
            db.commit()
        finally:
            db.close()
        return batch

    def quantity(self, batch_id):
        db = SessionLocal()
        try:
            return db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).first().quantity
        finally:
            db.close()

    def movements(self, batch_id):
        db = SessionLocal()
        try:
            return db.query(StockMovement).filter(StockMovement.batch_id == batch_id).all()
        finally:
            db.close()

    def adjust(self, batch, role="admin", movement_type="adjustment_in", quantity=1, reason=None, **override):
        medicine_id = override.pop("medicine_id", None)
        body = {
            "medicine_id": medicine_id if medicine_id is not None else self.medicine_of(batch),
            "batch_id": batch, "branch_id": override.pop("branch_id", self.branch_main),
            "movement_type": movement_type, "quantity": quantity,
            "reason": reason if reason is not None else f"{movement_type} by matrix test",
        }
        body.update(override)
        return self.call(role, "POST", "/api/inventory/adjust", body)

    def barcode_of(self, medicine_id):
        db = SessionLocal()
        try:
            return db.query(Medicine).filter(Medicine.id == medicine_id).first().barcode
        finally:
            db.close()

    def medicine_of(self, batch_id):
        db = SessionLocal()
        try:
            return db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).first().medicine_id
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
# Overview: the payload the page renders
# ---------------------------------------------------------------------------
def test_overview_returns_every_field_the_page_reads(api):
    """A silent rename on any of these breaks a tile or a column without any test failing."""
    med = api.medicine()
    batch = api.batch(med, quantity=7)
    data = api.overview("admin", branch_id=api.branch_main)

    assert {"total_active_units", "total_batches", "retail_value", "cost_value", "potential_profit"} <= set(data["valuation"])
    assert isinstance(data["batches"], list) and isinstance(data["batches_total"], int)
    assert isinstance(data["reorder_suggestions"], list) and isinstance(data["movements"], list)

    row = next(b for b in data["batches"] if b["id"] == batch)
    assert {"id", "medicine_id", "branch_id", "batch_number", "expiry_date", "days_left",
            "quantity", "purchase_price", "selling_price", "status",
            "medicine_name_en", "medicine_name_ar", "branch_name_en", "branch_name_ar"} <= set(row)
    assert row["quantity"] == 7 and row["days_left"] > 0 and row["status"] == "active"

    if data["movements"]:  # the page prints these columns straight from the payload
        assert {"id", "medicine_name_en", "batch_number", "movement_type", "quantity_change",
                "reason", "user_name", "created_at"} <= set(data["movements"][0])


def test_valuation_counts_only_live_stock(api):
    before = api.overview("admin", branch_id=api.branch_main)["valuation"]
    med = api.medicine(purchase_price=10.0, selling_price=25.0)
    api.batch(med, quantity=4, purchase_price=10.0)
    api.expired_batch(med, quantity=3, days_ago=5, purchase_price=10.0)  # already expired: not live stock
    after = api.overview("admin", branch_id=api.branch_main)["valuation"]

    assert after["total_active_units"] - before["total_active_units"] == 4  # only the live batch
    assert after["total_batches"] - before["total_batches"] == 1
    assert after["retail_value"] - before["retail_value"] == pytest.approx(4 * 25.0, abs=0.02)
    assert after["cost_value"] - before["cost_value"] == pytest.approx(4 * 10.0, abs=0.02)
    # the expired batch is still listed on the page, just not valued
    listed = api.overview("admin", branch_id=api.branch_main, batch_status="expired")["batches"]
    assert any(b["medicine_id"] == med and b["status"] == "expired" for b in listed)


def test_batch_list_pages_without_touching_valuation(api):
    for _ in range(3):
        api.batch(api.medicine(), quantity=2)
    full = api.overview("admin", branch_id=api.branch_main, batch_limit=1000)
    first = api.overview("admin", branch_id=api.branch_main, batch_limit=2)
    second = api.overview("admin", branch_id=api.branch_main, batch_limit=2, batch_offset=2)

    assert len(first["batches"]) == 2
    assert first["batches_total"] == full["batches_total"] > 2
    assert first["valuation"] == full["valuation"]  # valuation always covers every batch
    assert {b["id"] for b in first["batches"]}.isdisjoint({b["id"] for b in second["batches"]})
    assert len(second["batches"]) == 2


def test_search_runs_on_the_server_for_name_batch_and_barcode(api):
    med = api.medicine(name_en="Zorixamol")
    batch = api.batch(med, batch_number="ZZ-9001")

    by_name = api.overview("admin", batch_search="Zorixamol")["batches"]
    by_batch = api.overview("admin", batch_search="ZZ-9001")["batches"]
    by_barcode = api.overview("admin", batch_search=api.barcode_of(med))["batches"]

    assert [b["id"] for b in by_name] == [batch]
    assert [b["id"] for b in by_batch] == [batch]
    assert batch in [b["id"] for b in by_barcode]
    assert api.overview("admin", batch_search="no-such-medicine-anywhere")["batches"] == []


def test_search_treats_wildcards_as_text_not_patterns(api):
    """A `%` typed in the search box must not turn into "show every batch"."""
    api.batch(api.medicine(), quantity=1)
    assert api.overview("admin", batch_search="%")["batches"] == []
    assert api.overview("admin", batch_search="_")["batches"] == []


def test_search_folds_arabic_spelling_variants(api):
    med = api.medicine(name_en="Asprin Fold", name_ar="أسبرين")
    batch = api.batch(med)
    found = api.overview("admin", batch_search="اسبرين")["batches"]
    assert batch in [b["id"] for b in found]


def test_status_filter_matches_the_status_the_row_shows(api):
    med = api.medicine()
    live = api.batch(med, quantity=5)
    gone = api.expired_batch(med, quantity=5)

    active = api.overview("admin", batch_status="active")["batches"]
    expired = api.overview("admin", batch_status="expired")["batches"]

    assert all(b["status"] == "active" and b["days_left"] > 0 for b in active)
    assert live in [b["id"] for b in active]
    assert gone in [b["id"] for b in expired]
    assert gone not in [b["id"] for b in active]


def test_overview_rejects_out_of_range_parameters(api):
    assert api.call("admin", "GET", "/api/inventory/overview", batch_limit=0).status_code == 422
    assert api.call("admin", "GET", "/api/inventory/overview", batch_limit=1001).status_code == 422
    assert api.call("admin", "GET", "/api/inventory/overview", batch_offset=-1).status_code == 422
    assert api.call("admin", "GET", "/api/inventory/overview", batch_search="x" * 101).status_code == 422
    assert api.call("admin", "GET", "/api/inventory/overview", batch_status="everything").status_code == 422


def test_branch_filter_never_leaks_another_branchs_batches(api):
    mine = api.batch(api.medicine(), branch_id=api.branch_main)
    theirs = api.batch(api.medicine(), branch_id=api.branch_other)
    rows = api.overview("admin", branch_id=api.branch_other, batch_limit=1000)["batches"]
    ids = [b["id"] for b in rows]
    assert theirs in ids and mine not in ids
    assert all(b["branch_id"] == api.branch_other for b in rows)


def test_reorder_row_carries_the_numbers_the_suggestion_table_prints(api):
    med = api.medicine(min_stock=20)
    api.batch(med, quantity=1)
    row = next(r for r in api.overview("admin", branch_id=api.branch_main)["reorder_suggestions"] if r["medicine_id"] == med)
    assert {"medicine_id", "name_en", "name_ar", "available_quantity", "min_stock", "avg_daily_sales",
            "days_of_cover", "suggested_order_qty", "estimated_cost", "best_supplier_id"} <= set(row)
    assert row["available_quantity"] == 1 and row["min_stock"] == 20
    assert row["suggested_order_qty"] >= 20 * 2 - 1
    assert row["estimated_cost"] == pytest.approx(row["suggested_order_qty"] * 10.0)


# ---------------------------------------------------------------------------
# Permissions
# ---------------------------------------------------------------------------
def test_admin_sees_cost_and_profit(api):
    val = api.overview("admin")["valuation"]
    assert val["cost_value"] >= 0 and val["potential_profit"] == pytest.approx(val["retail_value"] - val["cost_value"], abs=0.02)


def test_pharmacist_sees_stock_but_not_cost_or_profit(api):
    val = api.overview("pharmacist")["valuation"]
    assert "total_active_units" in val and "retail_value" in val
    assert "cost_value" not in val and "potential_profit" not in val


@pytest.mark.parametrize("role", ["assistant", "delivery"])
def test_roles_without_the_inventory_page_are_refused(api, role):
    r = api.call(role, "GET", "/api/inventory/overview")
    assert r.status_code == 403 and "page_forbidden" in r.text


@pytest.mark.parametrize("role", ["assistant", "delivery"])
def test_writes_are_refused_for_roles_without_the_page(api, role):
    batch = api.batch(api.medicine(), quantity=5)
    assert api.adjust(batch, role=role, quantity=1).status_code == 403
    assert api.call(role, "POST", "/api/inventory/stocktake",
                    [{"batch_id": batch, "physical_quantity": 1}]).status_code == 403


def test_staff_cannot_adjust_stock_in_another_branch(api):
    batch = api.batch(api.medicine(), quantity=5, branch_id=api.branch_other)
    r = api.adjust(batch, role="pharmacist", quantity=1, branch_id=api.branch_other)
    assert r.status_code == 403 and "branch_forbidden" in r.text
    assert api.quantity(batch) == 5


def test_staff_cannot_count_stock_in_another_branch(api):
    batch = api.batch(api.medicine(), quantity=5, branch_id=api.branch_other)
    r = api.call("pharmacist", "POST", "/api/inventory/stocktake", [{"batch_id": batch, "physical_quantity": 1}])
    assert r.status_code == 403 and "branch_forbidden" in r.text
    assert api.quantity(batch) == 5


def test_a_large_count_waits_for_the_owner(api):
    """The pharmacist is stopped by the approval limit; the owner applies the same count."""
    med = api.medicine(purchase_price=100.0)
    batch = api.batch(med, quantity=100, purchase_price=100.0)
    items = [{"batch_id": batch, "physical_quantity": 90, "reason": "approval limit test"}]
    r = api.call("pharmacist", "POST", "/api/inventory/stocktake", items)
    assert r.status_code == 400 and "stocktake_needs_approval" in r.text
    assert api.quantity(batch) == 100
    ok = api.call("admin", "POST", "/api/inventory/stocktake", items)
    assert ok.status_code == 200 and ok.json()["adjusted_count"] == 1
    assert api.quantity(batch) == 90


# ---------------------------------------------------------------------------
# Adjust
# ---------------------------------------------------------------------------
def test_adjust_in_and_out_move_the_batch_and_log_movements(api):
    batch = api.batch(api.medicine(), quantity=10)
    up = api.adjust(batch, movement_type="adjustment_in", quantity=5, reason="matrix-in")
    assert up.status_code == 200 and up.json()["new_quantity"] == 15
    down = api.adjust(batch, movement_type="adjustment_out", quantity=4, reason="matrix-out")
    assert down.status_code == 200 and down.json()["new_quantity"] == 11
    assert api.quantity(batch) == 11
    changes = {m.reason: m.quantity_change for m in api.movements(batch)}
    assert changes["matrix-in"] == 5 and changes["matrix-out"] == -4


def test_adjust_refuses_a_batch_that_belongs_to_another_medicine(api):
    batch = api.batch(api.medicine(), quantity=5)
    other_med = api.medicine()
    r = api.adjust(batch, quantity=1, medicine_id=other_med)
    assert r.status_code == 400 and "batch_mismatch" in r.text
    assert api.quantity(batch) == 5


def test_adjust_refuses_an_unknown_batch(api):
    med = api.medicine()
    r = api.call("admin", "POST", "/api/inventory/adjust",
                 {"medicine_id": med, "batch_id": 999_999, "branch_id": api.branch_main,
                  "movement_type": "adjustment_in", "quantity": 1, "reason": "ghost"})
    assert r.status_code == 404 and "batch_not_found" in r.text


def test_adjust_refuses_stock_in_on_an_expired_batch(api):
    batch = api.expired_batch(api.medicine(), quantity=5)
    r = api.adjust(batch, movement_type="adjustment_in", quantity=3)
    assert r.status_code == 400 and "batch_not_active" in r.text
    assert api.quantity(batch) == 5


def test_adjust_refuses_to_deduct_more_than_the_batch_holds(api):
    batch = api.batch(api.medicine(), quantity=4)
    r = api.adjust(batch, movement_type="adjustment_out", quantity=5)
    assert r.status_code == 400 and "stock_insufficient" in r.text
    assert api.quantity(batch) == 4
    assert not [m for m in api.movements(batch) if m.quantity_change == -5]


def test_damage_write_off_books_a_loss_expense(api):
    batch = api.batch(api.medicine(purchase_price=12.5), quantity=6, purchase_price=12.5)
    r = api.adjust(batch, movement_type="damage", quantity=2, reason="crushed box")
    assert r.status_code == 200 and r.json()["new_quantity"] == 4
    db = SessionLocal()
    try:
        loss = (db.query(Expense).filter(Expense.category == "damage_loss")
                .order_by(Expense.id.desc()).first())
    finally:
        db.close()
    assert loss is not None and float(loss.amount) == pytest.approx(25.0)
    assert "2 units" in (loss.description or "")


def test_adjust_validates_its_inputs(api):
    batch = api.batch(api.medicine(), quantity=10)
    assert api.adjust(batch, quantity=0).status_code == 422
    assert api.adjust(batch, quantity=MAX_UNITS + 1).status_code == 422
    assert api.adjust(batch, quantity=1, reason="r" * 400).status_code == 422
    assert api.adjust(batch, movement_type="teleport", quantity=1).status_code == 400


# ---------------------------------------------------------------------------
# Stocktake
# ---------------------------------------------------------------------------
def test_stocktake_applies_variances_and_lists_the_session(api):
    a = api.batch(api.medicine(), quantity=10)
    b = api.batch(api.medicine(), quantity=10)
    r = api.call("admin", "POST", "/api/inventory/stocktake", [
        {"batch_id": a, "physical_quantity": 8, "reason": "count A"},
        {"batch_id": b, "physical_quantity": 10, "reason": "count B"},  # matches: no movement
    ])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["adjusted_count"] == 1
    assert api.quantity(a) == 8 and api.quantity(b) == 10
    assert [m.quantity_change for m in api.movements(a) if m.movement_type == "stocktake"] == [-2]

    sessions = api.call("admin", "GET", "/api/inventory/stocktakes").json()
    session = next(s for s in sessions if s["id"] == body["session_id"])
    assert session["lines_counted"] == 2 and session["lines_with_variance"] == 1
    assert session["variance_units"] == -2
    detail = api.call("admin", "GET", f"/api/inventory/stocktakes/{body['session_id']}").json()
    assert {ln["batch_id"] for ln in detail["lines"]} == {a, b}
    assert detail["lines"][0]["variance"] != 0  # variances sort first


def test_stocktake_edges(api):
    batch = api.batch(api.medicine(), quantity=10)
    assert api.call("admin", "POST", "/api/inventory/stocktake", []).status_code == 400
    same_twice = api.call("admin", "POST", "/api/inventory/stocktake",
                          [{"batch_id": batch, "physical_quantity": 9}, {"batch_id": batch, "physical_quantity": 9}])
    assert same_twice.status_code == 200 and same_twice.json()["adjusted_count"] == 1
    assert api.quantity(batch) == 9
    conflicting = api.call("admin", "POST", "/api/inventory/stocktake",
                           [{"batch_id": batch, "physical_quantity": 3}, {"batch_id": batch, "physical_quantity": 4}])
    assert conflicting.status_code == 400 and "stocktake_duplicate_batch" in conflicting.text
    assert api.quantity(batch) == 9
    assert api.call("admin", "POST", "/api/inventory/stocktake", [{"batch_id": batch, "physical_quantity": -1}]).status_code == 422
    assert api.call("admin", "POST", "/api/inventory/stocktake", [{"batch_id": batch, "physical_quantity": MAX_UNITS + 1}]).status_code == 422


def test_unknown_batch_in_a_count_applies_nothing(api):
    good = api.batch(api.medicine(), quantity=10)
    r = api.call("admin", "POST", "/api/inventory/stocktake", [
        {"batch_id": good, "physical_quantity": 1},
        {"batch_id": 999_999, "physical_quantity": 1},
    ])
    assert r.status_code == 404 and "batch_not_found" in r.text
    assert api.quantity(good) == 10  # checked before anything is written


def test_stocktake_keeps_sales_made_while_people_were_counting(api):
    """The screen sends the system quantity it showed; a sale in between must not be undone."""
    batch = api.batch(api.medicine(), quantity=10)
    sold = api.adjust(batch, movement_type="adjustment_out", quantity=2, reason="sold during count")
    assert sold.status_code == 200 and api.quantity(batch) == 8
    # counted 7 on a shelf the screen showed as 10 -> 7 + 8 - 10 = 5
    r = api.call("admin", "POST", "/api/inventory/stocktake",
                 [{"batch_id": batch, "physical_quantity": 7, "expected_quantity": 10}])
    assert r.status_code == 200, r.text
    assert api.quantity(batch) == 5


def test_stocktake_refuses_to_restock_a_disposed_batch(api):
    batch = api.batch(api.medicine(), quantity=5)
    disposed = api.call("admin", "POST", f"/api/expirations/{batch}/action", action="dispose", reason="expired")
    assert disposed.status_code == 200, disposed.text
    r = api.call("admin", "POST", "/api/inventory/stocktake", [{"batch_id": batch, "physical_quantity": 4}])
    assert r.status_code == 400 and "batch_not_active" in r.text


# ---------------------------------------------------------------------------
# Concurrency
# ---------------------------------------------------------------------------
def _burst(fn, n=2):
    gate = threading.Barrier(n)
    out = []

    def go(i):
        gate.wait()
        out.append((i, fn(i)))

    threads = [threading.Thread(target=go, args=(i,)) for i in range(n)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return out


def test_two_parallel_deductions_never_oversell(api):
    batch = api.batch(api.medicine(), quantity=10)
    results = _burst(lambda i: api.adjust(batch, movement_type="adjustment_out", quantity=6, reason=f"race-out-{i}"))
    codes = sorted(r.status_code for _, r in results)
    assert codes == [200, 400], [r.text for _, r in results]
    assert api.quantity(batch) == 4
    deductions = [m for m in api.movements(batch) if m.quantity_change < 0]
    assert len(deductions) == 1


def test_two_parallel_additions_are_not_lost(api):
    batch = api.batch(api.medicine(), quantity=10)
    results = _burst(lambda i: api.adjust(batch, movement_type="adjustment_in", quantity=5, reason=f"race-in-{i}"))
    assert [r.status_code for _, r in results] == [200, 200], [r.text for _, r in results]
    assert api.quantity(batch) == 20
    additions = [m for m in api.movements(batch) if m.quantity_change == 5]
    assert len(additions) == 2


def test_a_count_racing_a_sale_still_lands_on_a_sane_quantity(api):
    """A stocktake and a deduction on the same batch: the row must never go negative and the count must be recorded."""
    batch = api.batch(api.medicine(), quantity=10)
    jobs = [
        lambda: api.call("admin", "POST", "/api/inventory/stocktake",
                         [{"batch_id": batch, "physical_quantity": 6, "expected_quantity": 10}]),
        lambda: api.adjust(batch, movement_type="adjustment_out", quantity=3, reason="race-sale"),
    ]
    results = _burst(lambda i: jobs[i](), n=2)
    assert all(r.status_code == 200 for _, r in results), [r.text for _, r in results]
    final = api.quantity(batch)
    assert final >= 0
    assert final in (3, 6), f"expected 3 (sale after count) or 6 (sale before count), got {final}"

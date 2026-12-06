"""Expirations page money math: disposal books the loss exactly once, expired value drops, no double count."""
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

import pytest

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expmoney_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'expmoney.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Expense, StockMovement  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from test_inventory_page_matrix import Api  # noqa: E402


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

# an expired lot cannot be created through POST /api/medicines/batches any more (issue #1448), so the
# shared Api.expired_batch helper creates it live and dates the row back


def _exp(api, **kw):
    return api.call("admin", "GET", "/api/expirations", **kw).json()


def test_dispose_books_exact_loss_once_and_zeroes_stock(api):
    b = api.expired_batch(api.medicine(purchase_price=12.5), quantity=7, days_ago=5, purchase_price=12.5)
    r = api.call("admin", "POST", f"/api/expirations/{b}/action", action="dispose")
    assert r.status_code == 200 and r.json()["cleared_quantity"] == 7
    assert api.quantity(b) == 0
    db = SessionLocal()
    try:
        mv = db.query(StockMovement).filter(StockMovement.batch_id == b, StockMovement.movement_type == "disposal").all()
        loss = [e for e in db.query(Expense).filter(Expense.category == "damage_loss").all() if "7 units" in (e.description or "")]
    finally:
        db.close()
    assert [m.quantity_change for m in mv] == [-7]
    assert len(loss) == 1 and float(loss[0].amount) == pytest.approx(87.5)
    assert api.call("admin", "POST", f"/api/expirations/{b}/action", action="dispose").status_code == 400  # no second loss


def test_expired_value_equals_sum_qty_times_cost_and_drops_after_disposal(api):
    b = api.expired_batch(api.medicine(purchase_price=3.33), quantity=3, days_ago=5, purchase_price=3.33)
    before = _exp(api)["counts"]["expired_value"]
    api.call("admin", "POST", f"/api/expirations/{b}/action", action="dispose")
    after = _exp(api)["counts"]["expired_value"]
    assert before - after == pytest.approx(9.99)  # 3 x 3.33 exactly, no float drift


def test_disposal_does_not_change_live_valuation(api):
    """Expired stock is already outside valuation; disposing it must not subtract it a second time."""
    api.batch(api.medicine(), quantity=4, purchase_price=10.0)
    v0 = api.overview()["valuation"]
    b = api.expired_batch(api.medicine(), quantity=9, days_ago=5, purchase_price=10.0)
    assert api.overview()["valuation"]["cost_value"] == v0["cost_value"]
    api.call("admin", "POST", f"/api/expirations/{b}/action", action="dispose")
    assert api.overview()["valuation"] == v0


def test_disposal_shows_in_stock_ledger_as_disposed(api):
    m = api.medicine()
    b = api.expired_batch(m, quantity=6, days_ago=5)
    api.call("admin", "POST", f"/api/expirations/{b}/action", action="dispose")
    rows = api.call("admin", "GET", "/api/inventory/stock-ledger", medicine_id=m).json()["rows"]
    row = [r for r in rows if r["medicine_id"] == m][0]
    assert row["disposed"] == -6 and row["on_hand_now"] == 0 and row["difference"] == 0


def test_no_negative_quantity_after_sale_then_dispose(api):
    b = api.expired_batch(api.medicine(), quantity=2, days_ago=5)
    api.call("admin", "POST", f"/api/expirations/{b}/action", action="dispose")
    assert api.quantity(b) == 0
    r = api.adjust(b, movement_type="adjustment_out", quantity=1)
    assert r.status_code == 400 and api.quantity(b) == 0


def test_counts_cover_all_rows_not_just_the_page(api):
    full = _exp(api)["counts"]
    paged = _exp(api, limit=1)["counts"]
    assert paged["expired_value"] == full["expired_value"]


def test_branch_isolation_of_expiration_counts(api):
    m = api.medicine()
    api.expired_batch(m, quantity=5, days_ago=5, branch_id=api.branch_other, purchase_price=10.0)
    mine = _exp(api, branch_id=api.branch_main)
    other = _exp(api, branch_id=api.branch_other)
    assert all(b["branch_name_en"] != other["buckets"]["expired"][0]["branch_name_en"] for b in mine["buckets"]["expired"])
    assert api.call("pharmacist", "GET", "/api/expirations", branch_id=api.branch_other).status_code == 403

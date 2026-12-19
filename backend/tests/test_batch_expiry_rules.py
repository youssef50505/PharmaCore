"""Batch expiry rules: a batch cannot be born expired, and a wrong expiry can be corrected afterwards.

The CRUD matrix (issue #1448) found the pair of holes this file pins down:

  * POST /api/medicines/batches accepted an already-expired lot with 200, while the same expiry arriving through a
    purchase order was refused with 400 batch_expired - the same mistake, two answers.
  * a batch could not be edited at all, so a typo in the expiry (the field that decides whether the box may be sold)
    was permanent: the operator had to either sell expired stock or write off good stock.

Isolated temporary SQLite database; demo data seeded once per module.
"""
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_batchexp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'batchexp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import MedicineBatch, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

ROLES = {
    "admin": ("admin", "admin123"),
    "pharmacist": ("pharmacist", "pharma123"),
    "assistant": ("assistant", "assist123"),
}
DAY = lambda days: (clock.today() + timedelta(days=days)).isoformat()  # noqa: E731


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
            self.branch = db.query(User).filter(User.username == "admin").first().branch_id
        finally:
            db.close()
        self._n = 0

    def call(self, role, method, path, body=None, **params):
        return self.client.request(method, path, json=body, headers=self.headers[role], params=params)

    def medicine(self):
        self._n += 1
        r = self.call("admin", "POST", "/api/medicines", {
            "name_en": f"Expiry Med {self._n}", "name_ar": f"دواء صلاحية {self._n}",
            "barcode": f"EXP-{self._n}", "purchase_price": 10.0, "selling_price": 20.0, "min_stock": 5,
        })
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def post_batch(self, medicine_id, expiry, batch_number=None, quantity=5, manufacture_date=None):
        self._n += 1
        body = {
            "medicine_id": medicine_id, "branch_id": self.branch,
            "batch_number": batch_number or f"EX{self._n}", "expiry_date": expiry,
            "quantity": quantity, "purchase_price": 5.0,
        }
        if manufacture_date is not None:
            body["manufacture_date"] = manufacture_date
        return self.call("admin", "POST", "/api/medicines/batches", body)

    def batch(self, medicine_id, expiry=None, **kw):
        r = self.post_batch(medicine_id, expiry or DAY(300), **kw)
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def row(self, batch_id):
        db = SessionLocal()
        try:
            b = db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).first()
            return {"expiry_date": b.expiry_date.isoformat(), "status": b.status, "quantity": b.quantity}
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


# -- creating a batch -------------------------------------------------------
def test_creating_an_already_expired_batch_is_refused_like_the_purchase_path(api):
    """POST returned 200 and stored the lot as expired; the purchase path refuses the same expiry with 400."""
    med = api.medicine()
    r = api.post_batch(med, DAY(-1))
    assert (r.status_code, r.json().get("code")) == (400, "batch_expired"), r.text
    assert r.json()["detail"] == "Cannot add an already-expired medicine batch."

    r = api.post_batch(med, clock.today().isoformat())  # expiring today is already unsellable
    assert (r.status_code, r.json().get("code")) == (400, "batch_expired"), r.text


def test_creating_a_live_batch_still_works_and_starts_active(api):
    med = api.medicine()
    r = api.post_batch(med, DAY(1))
    assert r.status_code == 200, r.text
    assert api.row(r.json()["id"])["status"] == "active"


# -- correcting an expiry ---------------------------------------------------
def test_correcting_an_active_batch_to_a_later_date_keeps_it_active(api):
    med = api.medicine()
    batch = api.batch(med, DAY(30))
    r = api.call("admin", "PATCH", f"/api/medicines/batches/{batch}", {"expiry_date": DAY(400)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["changed"] is True
    assert body["expiry_date"] == DAY(400) and body["previous_expiry_date"] == DAY(30)
    assert body["status"] == "active"
    assert api.row(batch)["expiry_date"] == DAY(400)


def test_correcting_an_active_batch_into_the_past_marks_it_expired(api):
    """The discovery, not the typo: a box found on the shelf whose date has passed must stop being sellable."""
    med = api.medicine()
    batch = api.batch(med, DAY(60))
    r = api.call("admin", "PATCH", f"/api/medicines/batches/{batch}", {"expiry_date": DAY(-3)})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "expired"
    assert api.row(batch)["status"] == "expired"
    assert api.row(batch)["quantity"] == 5  # correcting a date never moves stock


def test_correcting_an_expired_batch_back_to_the_future_makes_it_active_again(api):
    med = api.medicine()
    batch = api.batch(med, DAY(60))
    assert api.call("admin", "PATCH", f"/api/medicines/batches/{batch}", {"expiry_date": DAY(-3)}).status_code == 200
    r = api.call("admin", "PATCH", f"/api/medicines/batches/{batch}", {"expiry_date": DAY(90)})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "active"


def test_resending_the_same_expiry_changes_nothing(api):
    med = api.medicine()
    batch = api.batch(med, DAY(30))
    r = api.call("admin", "PATCH", f"/api/medicines/batches/{batch}", {"expiry_date": DAY(30)})
    assert r.status_code == 200, r.text
    assert r.json()["changed"] is False


def test_a_batch_off_the_shelf_cannot_have_its_expiry_rewritten(api):
    """Disposed / returned / recalled stock is history: a correction there would let it be sold again."""
    med = api.medicine()
    for status in ("disposed", "returned", "recalled"):
        batch = api.batch(med, DAY(30))
        db = SessionLocal()
        try:
            db.query(MedicineBatch).filter(MedicineBatch.id == batch).first().status = status
            db.commit()
        finally:
            db.close()
        r = api.call("admin", "PATCH", f"/api/medicines/batches/{batch}", {"expiry_date": DAY(400)})
        assert (r.status_code, r.json().get("code")) == (400, "batch_not_editable"), (status, r.text)
        assert api.row(batch)["expiry_date"] == DAY(30)


def test_expiry_before_manufacture_date_is_refused(api):
    med = api.medicine()
    batch = api.batch(med, DAY(300), manufacture_date=DAY(10))
    r = api.call("admin", "PATCH", f"/api/medicines/batches/{batch}", {"expiry_date": DAY(5)})
    assert (r.status_code, r.json().get("code")) == (400, "batch_dates_invalid"), r.text
    r = api.call("admin", "PATCH", f"/api/medicines/batches/{batch}", {"expiry_date": DAY(400), "manufacture_date": DAY(500)})
    assert (r.status_code, r.json().get("code")) == (400, "batch_dates_invalid"), r.text


def test_correcting_onto_another_active_batch_of_the_same_lot_is_refused(api):
    """(medicine, branch, number, expiry) is unique among active batches; a correction cannot create a twin.

    The API's own create guard is check-then-insert on the number alone, so the twin is inserted straight into the
    table here: that is exactly the row a transfer or a concurrent terminal can leave behind.
    """
    med = api.medicine()
    first = api.batch(med, DAY(400), batch_number="LOT-TWIN")
    db = SessionLocal()
    try:
        db.add(MedicineBatch(medicine_id=med, branch_id=api.branch, batch_number="LOT-TWIN",
                             expiry_date=clock.today() + timedelta(days=30), quantity=0,
                             purchase_price=0, status="active"))
        db.commit()
    finally:
        db.close()
    r = api.call("admin", "PATCH", f"/api/medicines/batches/{first}", {"expiry_date": DAY(30)})
    assert (r.status_code, r.json().get("code")) == (400, "batch_duplicate"), r.text
    assert api.row(first)["expiry_date"] == DAY(400)  # rolled back, not half-written


def test_unknown_batch_is_a_404(api):
    r = api.call("admin", "PATCH", "/api/medicines/batches/999999", {"expiry_date": DAY(30)})
    assert (r.status_code, r.json().get("code")) == (404, "batch_not_found"), r.text


def test_only_roles_that_manage_the_catalogue_may_correct_an_expiry(api):
    med = api.medicine()
    batch = api.batch(med, DAY(30))
    r = api.call("assistant", "PATCH", f"/api/medicines/batches/{batch}", {"expiry_date": DAY(400)})
    assert r.status_code == 403, r.text
    assert api.row(batch)["expiry_date"] == DAY(30)
    ok = api.call("pharmacist", "PATCH", f"/api/medicines/batches/{batch}", {"expiry_date": DAY(400)})
    assert ok.status_code == 200, ok.text


def test_the_correction_is_audited_with_both_dates(api):
    from app.models import AuditLog

    med = api.medicine()
    batch = api.batch(med, DAY(30))
    assert api.call("admin", "PATCH", f"/api/medicines/batches/{batch}", {"expiry_date": DAY(-2)}).status_code == 200
    db = SessionLocal()
    try:
        rows = db.query(AuditLog).filter(AuditLog.action == "BATCH_EXPIRY_CORRECTED").all()
        mine = [a for a in rows if a.entity_id == str(batch)]
        assert mine, [a.action for a in rows][-5:]
        assert DAY(30) in mine[-1].details and DAY(-2) in mine[-1].details
        assert mine[-1].severity == "warning"
    finally:
        db.close()

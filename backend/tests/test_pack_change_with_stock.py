"""A pack size is not a label: it is how every box on the shelf is counted (issue #1477).

A batch's tablet total is `quantity x tablets_per_box(medicine) + loose_units`, read from the medicine as it is
today, while each ledger row keeps the pack it was written with. Changing the pack while stock is held therefore
re-packs the shelf in the app but not in the ledger, and the owner's shrinkage line invents a loss that never
happened: 3 strips of 10, two boxes on hand, change to 2 strips and the same report reads 60 against 40.

The rule: refuse the change while the medicine holds stock, and say what to do instead. The importer skips the same
two fields on a stocked medicine rather than overwriting them, because an overwrite run re-packs every stocked
medicine in one file.

Isolated temporary SQLite database; demo data seeded once per module.
"""
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_packstock_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'packstock.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

DAY = lambda days: (clock.today() + timedelta(days=days)).isoformat()  # noqa: E731
AR = {"X-UI-Lang": "ar"}


class Api:
    def __init__(self, client):
        self.client = client
        self.headers = {}
        for role, (username, password) in {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")}.items():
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

    def call(self, method, path, body=None, role="admin", **kw):
        return self.client.request(method, path, json=body, headers={**self.headers[role], **kw.pop("extra", {})}, **kw)

    def medicine(self, strips=3, tablets=10, with_stock=None, **over):
        """A medicine packed strips x tablets, optionally with `with_stock` boxes on the shelf."""
        self._n += 1
        body = {"name_en": f"Pack Med {self._n}", "name_ar": f"دواء تعبئة {self._n}", "barcode": f"PACK-{self._n}",
                "purchase_price": 10.0, "selling_price": 20.0, "min_stock": 5,
                "strips_per_box": strips, "tablets_per_strip": tablets, **over}
        r = self.call("POST", "/api/medicines", body)
        assert r.status_code == 200, r.text
        mid = r.json()["id"]
        if with_stock is not None:
            r = self.call("POST", "/api/medicines/batches", {
                "medicine_id": mid, "branch_id": self.branch, "batch_number": f"PB{self._n}",
                "expiry_date": DAY(300), "quantity": with_stock, "purchase_price": 5.0})
            assert r.status_code == 200, r.text
        return mid

    def row(self, medicine_id):
        db = SessionLocal()
        try:
            m = db.query(Medicine).filter(Medicine.id == medicine_id).first()
            return {"strips_per_box": m.strips_per_box, "tablets_per_strip": m.tablets_per_strip, "name_en": m.name_en,
                    "min_stock": m.min_stock}
        finally:
            db.close()

    def ledger(self, medicine_id):
        r = self.client.request("GET", "/api/inventory/stock-ledger", headers=self.headers["admin"],
                                params={"medicine_id": medicine_id})
        assert r.status_code == 200, r.text
        return r.json()["rows"]

    def import_csv(self, data, step="preview", **form):
        r = self.client.post("/api/catalog/import/catalog/" + step,
                             files={"file": ("f.csv", data.encode("utf-8-sig"), "text/csv")},
                             data=form, headers=self.headers["admin"])
        return r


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


# -- the edit form ----------------------------------------------------------
def test_changing_the_pack_on_a_stocked_medicine_is_refused(api):
    """The exact case in the issue: 3 strips of 10, two boxes, the ledger reads 60 against 40 after the change."""
    med = api.medicine(strips=3, tablets=10, with_stock=2)
    before = api.ledger(med)
    assert before and all(row["difference"] == 0 for row in before)

    r = api.call("PUT", f"/api/medicines/{med}", {"strips_per_box": 2})
    assert (r.status_code, r.json().get("code")) == (400, "pack_change_with_stock"), r.text
    assert api.row(med)["strips_per_box"] == 3
    assert all(row["difference"] == 0 for row in api.ledger(med))


def test_tablets_per_strip_is_refused_the_same_way(api):
    med = api.medicine(strips=3, tablets=10, with_stock=1)
    r = api.call("PUT", f"/api/medicines/{med}", {"tablets_per_strip": 5})
    assert (r.status_code, r.json().get("code")) == (400, "pack_change_with_stock"), r.text
    assert api.row(med)["tablets_per_strip"] == 10


def test_the_refusal_tells_the_operator_what_to_do_instead(api):
    med = api.medicine(with_stock=1)
    r = api.call("PUT", f"/api/medicines/{med}", {"strips_per_box": 1})
    detail = r.json()["detail"]
    assert "stock" in detail.lower() and ("count" in detail.lower() or "sell" in detail.lower()), detail
    ar = api.call("PUT", f"/api/medicines/{med}", {"strips_per_box": 1}, extra=AR)
    assert ar.json()["detail"] != detail, "the refusal must reach the counter in Arabic"
    assert any("\u0600" <= ch <= "\u06ff" for ch in ar.json()["detail"]), ar.json()["detail"]


def test_the_pack_can_change_when_nothing_is_on_the_shelf(api):
    med = api.medicine(strips=3, tablets=10)
    r = api.call("PUT", f"/api/medicines/{med}", {"strips_per_box": 2})
    assert r.status_code == 200, r.text
    assert api.row(med)["strips_per_box"] == 2


def test_a_sold_out_batch_does_not_block_the_change(api):
    """A batch row with nothing left in it counts nothing, so it cannot be re-packed either."""
    med = api.medicine(with_stock=1)
    db = SessionLocal()
    try:
        db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med).update({"quantity": 0, "loose_units": 0})
        db.commit()
    finally:
        db.close()
    r = api.call("PUT", f"/api/medicines/{med}", {"strips_per_box": 2})
    assert r.status_code == 200, r.text


def test_everything_else_still_saves_on_a_stocked_medicine(api):
    """The rule bites the two pack fields only: a name or a price is corrected all day long."""
    med = api.medicine(with_stock=1)
    r = api.call("PUT", f"/api/medicines/{med}", {"name_en": "Renamed Pack Med", "min_stock": 9, "selling_price": 25.0})
    assert r.status_code == 200, r.text
    row = api.row(med)
    assert (row["name_en"], row["min_stock"], row["strips_per_box"]) == ("Renamed Pack Med", 9, 3)


def test_the_pharmacist_hits_the_same_wall(api):
    med = api.medicine(with_stock=1)
    r = api.call("PUT", f"/api/medicines/{med}", {"strips_per_box": 2}, role="pharmacist")
    assert (r.status_code, r.json().get("code")) == (400, "pack_change_with_stock"), r.text


# -- the importer -----------------------------------------------------------
HEAD = "barcode,name_en,strips_per_box,tablets_per_strip,min_stock\n"


def test_the_importer_keeps_the_pack_of_a_stocked_medicine_and_says_so(api):
    """An overwrite run must not re-pack every stocked medicine in the file: it skips the two fields and reports it."""
    med = api.medicine(strips=3, tablets=10, with_stock=2, barcode="IMP-PACK-1")
    rep = api.import_csv(HEAD + "IMP-PACK-1,Pack Med,2,10,40\n", overwrite="true").json()
    item = next(i for i in rep["items"] if i.get("medicine_id") == med)
    assert "strips_per_box" not in (item.get("changes") or {}), item
    assert any(i["code"] == "pack_kept_with_stock" for i in item.get("issues", [])), item.get("issues")

    sha = rep["file_sha256"]
    applied = api.import_csv(HEAD + "IMP-PACK-1,Pack Med,2,10,40\n", step="apply", overwrite="true", expected_sha256=sha)
    assert applied.status_code == 200, applied.text
    row = api.row(med)
    assert (row["strips_per_box"], row["tablets_per_strip"]) == (3, 10)  # the pack is untouched
    assert row["min_stock"] == 40  # the rest of the row still lands


def test_the_importer_still_sets_the_pack_of_an_empty_medicine(api):
    med = api.medicine(strips=3, tablets=10, barcode="IMP-PACK-2")
    rep = api.import_csv(HEAD + "IMP-PACK-2,Pack Med,2,10,40\n", overwrite="true").json()
    item = next(i for i in rep["items"] if i.get("medicine_id") == med)
    assert (item.get("changes") or {}).get("strips_per_box") == [3, 2], item
    sha = rep["file_sha256"]
    assert api.import_csv(HEAD + "IMP-PACK-2,Pack Med,2,10,40\n", step="apply", overwrite="true", expected_sha256=sha).status_code == 200
    assert api.row(med)["strips_per_box"] == 2

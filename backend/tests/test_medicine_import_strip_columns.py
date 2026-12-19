"""The medicine CSV import must keep strips per box and tablets per strip (P1, catalogue).

`_import_medicines_csv_locked` read barcode, names, ingredient, prices, min_stock and the stock-lot columns, and never
touched strips_per_box or tablets_per_strip: the repo's own egypt_catalog_sample.csv, whose Panadol row says 2 strips
of 12, imported it as 1 and 1 and answered 200. Every medicine from that file then had the شريط and قرص buttons dead
in the POS - a silent data loss dressed as a successful import.

The richer catalogue importer already knows every spelling of those two columns (`importing/schema.py`), so the simple
import uses that table instead of a second private one, and a file that cannot carry a pack says so in its answer.
"""
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_importstrips_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'strips.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import _sale_receipt_rows  # noqa: E402

SAMPLE = Path(__file__).resolve().parent.parent / "scripts" / "sample_data" / "egypt_catalog_sample.csv"
PANADOL = "6222928318676"  # the sample row: 2 strips of 12
HEAD = "barcode,name_en,strips_per_box,tablets_per_strip\n"


class Api:
    def __init__(self, client):
        self.client = client
        sec.clear_failed_logins("login:admin")
        r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        self.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        db = SessionLocal()
        try:
            self.branch = db.query(User).filter(User.username == "admin").first().branch_id
        finally:
            db.close()
        assert self.call("POST", "/api/shifts/open", {"branch_id": self.branch, "opening_cash": 0}).status_code == 200

    def call(self, method, path, body=None, **kw):
        return self.client.request(method, path, json=body, headers=self.h, **kw)

    def upload(self, data: bytes, filename="f.csv"):
        return self.client.post("/api/medicines/import/csv", headers=self.h,
                                files={"file": (filename, data, "text/csv")})

    def med(self, barcode):
        db = SessionLocal()
        try:
            m = db.query(Medicine).filter(Medicine.barcode == barcode).first()
            return None if m is None else {"id": m.id, "strips_per_box": m.strips_per_box, "tablets_per_strip": m.tablets_per_strip}
        finally:
            db.close()

    def batch(self, medicine_id, quantity=2, days=300):
        r = self.call("POST", "/api/medicines/batches", {
            "medicine_id": medicine_id, "branch_id": self.branch, "batch_number": f"ST-{medicine_id}",
            "expiry_date": (clock.today().replace(year=clock.today().year + 1)).isoformat(),
            "quantity": quantity, "purchase_price": 10})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def detail(self, barcode):
        r = self.call("GET", f"/api/medicines/barcode/{barcode}")
        assert r.status_code == 200, r.text
        return r.json()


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


# -- the file that exposed it -------------------------------------------------
def test_the_sample_catalogue_keeps_panadol_at_two_strips_of_twelve(api):
    r = api.upload(SAMPLE.read_bytes(), "egypt_catalog_sample.csv")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] > 0
    panadol = api.med(PANADOL)
    assert panadol is not None, "the sample row was not imported at all"
    assert (panadol["strips_per_box"], panadol["tablets_per_strip"]) == (2, 12), panadol


def test_no_imported_medicine_is_left_at_one_and_one_when_the_file_says_otherwise(api):
    """The measurement that started this: the whole catalogue ended 1/1 while the file carried real counts."""
    api.upload(SAMPLE.read_bytes(), "egypt_catalog_sample.csv")
    db = SessionLocal()
    try:
        rows = [(m.barcode, m.strips_per_box, m.tablets_per_strip) for m in db.query(Medicine).all()]
    finally:
        db.close()
    known = {b: (s, t) for b, s, t in rows}
    assert known[PANADOL] == (2, 12)
    wrong = [b for b, (s, t) in known.items() if s == 1 and t == 1 and b in
             {"6221889242402", "6221045900011", "6223005000014"}]  # other sample rows, all 2 strips of 12
    assert wrong == [], f"these sample rows imported as 1/1: {wrong}"


# -- what a file without the columns is told ----------------------------------
def test_a_file_without_strip_columns_is_reported_instead_of_silently_defaulted(api):
    r = api.upload(b"barcode,name_en\nNOSTRIP-1,No Strip Med\n")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] == 1
    codes = [w["code"] for w in body.get("warnings", [])]
    assert "strips_columns_missing" in codes, body
    message = next(w["message"] for w in body["warnings"] if w["code"] == "strips_columns_missing")
    assert "strips_per_box" in message and "box" in message
    assert any("\u0600" <= ch <= "\u06ff" for ch in message), "the answer must also say it in Arabic"
    assert (api.med("NOSTRIP-1")["strips_per_box"], api.med("NOSTRIP-1")["tablets_per_strip"]) == (1, 1)


def test_a_wrong_strip_value_is_refused_and_names_the_row_and_column(api):
    before = api.med("BADSTRIP-1")
    r = api.upload(HEAD.replace("\n", "\n") .encode() + b"BADSTRIP-1,Bad Strip,0,12\n")
    assert (r.status_code, r.json().get("code")) == (400, "csv_numeric_invalid"), r.text
    assert "strips_per_box" in r.json()["detail"] and "2" in r.json()["detail"]  # row 2, the first data row
    assert api.med("BADSTRIP-1") is None and before is None, "nothing may be imported by a refused file"


def test_the_arabic_headers_are_read_as_the_same_columns(api):
    data = "barcode,name_en,عدد الشرائط,اقراص في الشريط\nARSTRIP-1,Arabic Header Med,2,12\n".encode()
    r = api.upload(data)
    assert r.status_code == 200, r.text
    row = api.med("ARSTRIP-1")
    assert (row["strips_per_box"], row["tablets_per_strip"]) == (2, 12), row


# -- the rule the form already applies ---------------------------------------
def test_a_stocked_medicine_keeps_its_pack_and_the_answer_says_so(api):
    data = "barcode,name_en,strips_per_box,tablets_per_strip,quantity,expiry_date,batch_number\n" \
           "STOCKED-1,Stocked Pack Med,3,10,5,2027-06-30,STOCK-LOT-1\n"
    assert api.upload(data.encode()).status_code == 200
    assert (api.med("STOCKED-1")["strips_per_box"], api.med("STOCKED-1")["tablets_per_strip"]) == (3, 10)

    again = api.upload("barcode,name_en,strips_per_box,tablets_per_strip\nSTOCKED-1,Stocked Pack Med,2,10\n".encode())
    assert again.status_code == 200, again.text
    body = again.json()
    assert any(w["code"] == "pack_kept_with_stock" and w.get("row") == 2 for w in body.get("warnings", [])), body
    row = api.med("STOCKED-1")
    assert (row["strips_per_box"], row["tablets_per_strip"]) == (3, 10), "a stocked medicine must keep its pack"


# -- the lot rule, on the same file -------------------------------------------
def test_a_stocked_row_without_a_batch_number_is_refused_and_names_the_row_and_column(api):
    """A quantity is stock under a lot, and the lot number is what a recall looks up (#1462). A row with stock and
    no batch number is refused instead of being given a made-up number, and the answer says where."""
    r = api.upload(b"barcode,name_en,quantity,expiry_date\nNOBATCH-1,No Batch Med,5,2027-06-30\n")
    assert (r.status_code, r.json().get("code")) == (400, "csv_batch_missing"), r.text
    detail = r.json()["detail"]
    assert "batch_number" in detail and "Row 2" in detail, detail
    assert any("\u0600" <= ch <= "\u06ff" for ch in detail), "the answer must also say it in Arabic"
    assert api.med("NOBATCH-1") is None, "nothing may be imported by a refused file"


# -- and the point of all of it: the strip can be sold -----------------------
def test_an_imported_strip_sells_and_the_receipt_names_the_unit(api):
    api.upload(SAMPLE.read_bytes(), "egypt_catalog_sample.csv")
    med = api.med(PANADOL)
    api.batch(med["id"], quantity=2)  # two boxes of 2 strips of 12
    before = api.detail(PANADOL)
    assert before["available_tablets"] == 48, before  # 2 boxes x 24 tablets

    sale = api.call("POST", "/api/sales", {
        "branch_id": api.branch, "payment_method": "cash", "amount_paid": 1000,
        "items": [{"medicine_id": med["id"], "quantity": 1, "unit": "strip"}]})
    assert sale.status_code == 200, sale.text
    body = sale.json()

    after = api.detail(PANADOL)
    assert after["available_tablets"] == before["available_tablets"] - 12, "a strip is twelve tablets off the shelf"

    db = SessionLocal()
    try:
        rows = _sale_receipt_rows(db.query(Sale).filter(Sale.id == body["id"]).first())
    finally:
        db.close()
    # The receipt names the unit the cashier rang, with the tablet count beside it (#1497, merged as #1560), and
    # prices the row per unit rung so the row multiplies out: one strip at 18.25 is 18.25. This test used to pin the
    # older paper - "12 tablets" at "1.52" a tablet - and said in this comment that naming the unit was reported
    # separately rather than pinned; #1560 is that report, so the two expectations follow it.
    line = rows[0]
    assert line[0] == "Panadol" and line[2] == "1 strip (12 tablets)", rows
    assert line[3] == "18.25", f"one strip of a 2-strip box is half the 36.50 box, got {line[3]}"
    assert line[4] == "18.25", f"one strip of a 2-strip box is half the box price, got {line[4]}"

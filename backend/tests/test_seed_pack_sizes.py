"""The seeded catalogue carries real pack sizes (strip/tablet P1, seed half).

The seed built every medicine from a positional tuple with no strip fields, so a fresh install had every medicine at
strips_per_box 1, tablets_per_strip 1: the شريط and قرص buttons were dead on every line and the cart could only sell a
box. That is why the product looked broken on the latest build even though the sale path was fine.

The counts are the ones the repo's own sample catalogue (scripts/sample_data/egypt_catalog_sample.csv) gives for the
same drug in the same package, so the two files cannot disagree; anything not sold by strip (syrup, inhaler,
injection, gel, solution) stays 1/1.
"""
import csv
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_seedpack_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'seedpack.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

SAMPLE = Path(__file__).resolve().parent.parent / "scripts" / "sample_data" / "egypt_catalog_sample.csv"
NON_STRIP_FORMS = ("syrup", "inhaler", "injection", "gel", "solution", "drops", "cream")


@pytest.fixture(scope="module")
def seeded():
    """(name_en, dosage_form, package_size, strips_per_box, tablets_per_strip) for every seeded medicine."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_database(db)
        rows = [(m.name_en, m.dosage_form, m.package_size, m.strips_per_box, m.tablets_per_strip)
                for m in db.query(Medicine).all()]
    finally:
        db.close()
    yield rows
    engine.dispose()


def _sample_packs() -> dict:
    """(brand, package) -> (strips, tablets), from the repo's own sample catalogue."""
    out = {}
    for r in csv.DictReader(SAMPLE.read_text(encoding="utf-8-sig").splitlines()):
        key = (r["name_en"].strip().lower().split()[0], " ".join(r["package_size"].strip().lower().split()))
        out.setdefault(key, (int(r["strips_per_box"]), int(r["tablets_per_strip"])))
    return out


def test_the_seeded_catalogue_is_not_all_one_and_one(seeded):
    pairs = {(s, t) for _n, _f, _p, s, t in seeded}
    assert len(pairs) > 3, f"the seeded pack sizes are nearly uniform: {sorted(pairs)}"
    with_strips = [n for n, _f, _p, s, t in seeded if (s or 1) > 1 and (t or 1) > 1]
    assert len(with_strips) >= 10, f"only {len(with_strips)} seeded medicines can be sold by strip: {with_strips}"


def test_a_non_solid_form_is_not_sold_by_strip(seeded):
    for name, form, _package, strips, tablets in seeded:
        if form.lower() in NON_STRIP_FORMS:
            assert (strips, tablets) == (1, 1), f"{name} ({form}) cannot be sold by strip, got {strips}x{tablets}"


def test_the_seed_agrees_with_the_sample_catalogue(seeded):
    """Same drug in the same box, same pack: two files in one repo disagreeing about a box is how the field went dead."""
    sample = _sample_packs()
    checked = 0
    for name, _form, package, strips, tablets in seeded:
        want = sample.get((name.strip().lower().split()[0], " ".join(package.strip().lower().split())))
        if want is None:
            continue
        checked += 1
        assert (strips, tablets) == want, f"{name} ({package}): seed says {strips}x{tablets}, the sample catalogue says {want[0]}x{want[1]}"
    assert checked >= 8, f"only {checked} seeded medicines match a sample row, so this check proves little"


def test_a_seeded_strip_sells_on_a_fresh_install(seeded):
    """The point of the counts: a pharmacist can ring a strip the moment the product is installed."""
    db = SessionLocal()
    try:
        med = db.query(Medicine).filter(Medicine.name_en == "Panadol Extra").first()
        assert med is not None and med.strips_per_box == 2 and med.tablets_per_strip == 12, "Panadol Extra must be 2 strips of 12"
        med_id = med.id
        branch = db.query(User).filter(User.username == "admin").first().branch_id
    finally:
        db.close()
    with TestClient(app) as client:
        sec.clear_failed_logins("login:admin")
        r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert client.post("/api/shifts/open", headers=h, json={"branch_id": branch, "opening_cash": 0}).status_code == 200
        assert client.post("/api/medicines/batches", headers=h, json={
            "medicine_id": med_id, "branch_id": branch, "batch_number": "SEED-STRIP",
            "expiry_date": clock.today().replace(year=clock.today().year + 1).isoformat(),
            "quantity": 3, "purchase_price": 20}).status_code == 200
        sale = client.post("/api/sales", headers=h, json={
            "branch_id": branch, "payment_method": "cash", "amount_paid": 500,
            "items": [{"medicine_id": med_id, "quantity": 1, "unit": "strip"}]})
        assert sale.status_code == 200, sale.text

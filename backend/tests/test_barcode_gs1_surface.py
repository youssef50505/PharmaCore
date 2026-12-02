"""Barcode / GS1 surface: parser edge cases, the parse-gs1 and barcode-lookup routes (roles, error shapes,
inactive medicines, Arabic-Indic digits) and barcode uniqueness on write. Test-only coverage, no production change."""
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

import pytest

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_barcode_surface_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'barcode_surface.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.catalog.gs1 import parse_gs1_barcode  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

GTIN14 = "06221001000014"
EAN13 = "6221001000014"
GS = "\x1d"
AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def _fields(raw):
    p = parse_gs1_barcode(raw)
    return p["is_gs1"], p["gtin"], p["ean13"], p["expiry_date"], p["batch_number"], p["serial_number"]


# ---------------------------------------------------------------- parser (pure)

@pytest.mark.parametrize("raw", ["", "   ", GS + GS, "\n"])
def test_blank_input_is_not_gs1_and_empty_everywhere(raw):
    p = parse_gs1_barcode(raw)
    assert p["is_gs1"] is False
    assert (p["gtin"], p["ean13"], p["batch_number"], p["serial_number"]) == ("", "", "", "")
    assert p["expiry_date"] is None and p["days_to_expiry"] is None and p["is_expired"] is False


def test_plain_ean13_and_unknown_symbology_pass_through_as_ean13_candidate():
    assert _fields(EAN13) == (False, "", EAN13, None, "", "")
    assert parse_gs1_barcode("]e0" + EAN13)["is_gs1"] is False  # EAN symbology id is not a GS1 2D prefix
    assert parse_gs1_barcode(f"  {EAN13}  ")["raw"] == EAN13  # surrounding whitespace is stripped


@pytest.mark.parametrize("prefix", ["]d2", "]C1", "]c1", "]d1"])
def test_aim_symbology_prefixes_are_stripped(prefix):
    assert _fields(f"{prefix}01{GTIN14}17271231") == (True, GTIN14, EAN13, "2027-12-31", "", "")


def test_parenthesized_form_with_prefix_and_without_fnc1():
    assert _fields(f"]d2(01){GTIN14}(17)271231(10)LOT1(21)SN9") == (True, GTIN14, EAN13, "2027-12-31", "LOT1", "SN9")


def test_gtin_must_be_exactly_14_digits_and_ean13_needs_a_leading_zero():
    assert _fields(f"(01){EAN13}")[1:3] == ("", "")  # 13 digits in AI(01): no gtin, never guessed
    assert _fields("(01)16221001000014")[1:3] == ("16221001000014", "")  # indicator digit 1: no EAN-13 form
    assert _fields(f"(01){GTIN14}")[1:3] == (GTIN14, EAN13)


@pytest.mark.parametrize("yymmdd,expected", [
    ("271301", None),   # month 13
    ("270001", None),   # month 00
    ("270431", None),   # April has 30 days
    ("270230", None),
    ("270200", "2027-02-28"),  # DD 00 -> last day, non-leap
    ("280200", "2028-02-29"),  # DD 00 -> last day, leap
    ("280229", "2028-02-29"),
    ("270229", None),   # not a leap year
    ("271200", "2027-12-31"),
    ("99AB12", None),
    ("27123", None),    # too short
])
def test_expiry_yymmdd_validation_and_day_zero(yymmdd, expected):
    assert parse_gs1_barcode(f"(01){GTIN14}(17){yymmdd}")["expiry_date"] == expected


def test_invalid_expiry_is_never_reported_expired():
    p = parse_gs1_barcode(f"(01){GTIN14}(17)271301")
    assert (p["expiry_date"], p["is_expired"], p["days_to_expiry"]) == (None, False, None)


def test_expiry_is_judged_against_the_business_day_from_clock():
    today = clock.today()
    for delta, expired in ((-1, True), (0, True), (1, False)):
        d = today + timedelta(days=delta)
        p = parse_gs1_barcode(f"(01){GTIN14}(17){d:%y%m%d}")
        assert p["days_to_expiry"] == delta
        assert p["is_expired"] is expired, delta


def test_variable_fields_are_cut_at_20_chars():
    p = parse_gs1_barcode(f"(01){GTIN14}(10){'B' * 30}(21){'S' * 30}")
    assert p["batch_number"] == "B" * 20 and p["serial_number"] == "S" * 20


def test_first_occurrence_of_a_repeated_ai_wins():
    assert parse_gs1_barcode(f"(01){GTIN14}(01)06221001000021")["gtin"] == GTIN14
    assert parse_gs1_barcode(f"(01){GTIN14}(10)FIRST(10)SECOND")["batch_number"] == "FIRST"


def test_raw_stream_variable_field_ends_at_fnc1_and_next_field_continues():
    assert _fields(f"01{GTIN14}10LOT{GS}2127123456{GS}17271231") == (True, GTIN14, EAN13, "2027-12-31", "LOT", "27123456")


def test_raw_stream_leading_and_trailing_fnc1_are_ignored():
    assert _fields(f"{GS}01{GTIN14}10LOT{GS}")[:5] == (True, GTIN14, EAN13, None, "LOT")


def test_raw_stream_gtin_only_and_truncated_gtin():
    assert _fields(f"01{GTIN14}") == (True, GTIN14, EAN13, None, "", "")
    assert parse_gs1_barcode("01" + GTIN14[:-1])["is_gs1"] is False  # 15 chars: a plain code, not GS1


def test_raw_stream_unknown_ai_does_not_crash_or_swallow_known_fields():
    p = parse_gs1_barcode(f"01{GTIN14}99SOMETHING{GS}10LOT")
    assert (p["gtin"], p["batch_number"]) == (GTIN14, "LOT")


def test_parenthesized_ai_only_input_is_gs1_without_gtin():
    assert _fields("(10)ONLY")[:5] == (True, "", "", None, "ONLY")
    assert _fields("(21)SER")[5] == "SER"


def test_unparsable_parenthesized_garbage_is_not_gs1():
    assert parse_gs1_barcode("(99)abc")["is_gs1"] is False
    assert parse_gs1_barcode("(xx)abc")["is_gs1"] is False


def test_spaces_inside_a_numeric_barcode_do_not_make_it_gs1():
    assert parse_gs1_barcode(f"{EAN13} 123")["is_gs1"] is False


def test_result_shape_is_stable():
    keys = {"is_gs1", "raw", "gtin", "ean13", "expiry_date", "batch_number", "serial_number", "is_expired", "days_to_expiry"}
    for raw in ("", EAN13, f"(01){GTIN14}(17)271231"):
        assert set(parse_gs1_barcode(raw)) == keys


# ---------------------------------------------------------------- routes

@pytest.fixture(scope="module")
def ctx():
    os.environ.setdefault("PHARMACORE_DEMO_DATA", "1")
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_database(db)
        med = db.query(Medicine).filter(Medicine.barcode == EAN13).first()
        assert med is not None, "seed no longer provides the Panadol Extra barcode this suite relies on"
        other = db.query(Medicine).filter(Medicine.id != med.id).first()
        ids = {"med": med.id, "other": other.id, "other_barcode": other.barcode}
    finally:
        db.close()
    client = TestClient(app)
    heads = {}
    for key, (u, p) in {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"),
                        "cashier": ("cashier", "cash123"), "inventory": ("inventory", "inv123")}.items():
        r = client.post("/api/auth/login", json={"username": u, "password": p})
        assert r.status_code == 200, r.text
        heads[key] = {"Authorization": f"Bearer {r.json()['access_token']}"}
    return client, heads, ids


def _new_med(barcode, **kw):
    body = {"name_en": f"Probe {barcode}", "name_ar": "دواء تجريبي", "barcode": barcode, "category": "x",
            "dosage_form": "Tablet", "purchase_price": 1, "selling_price": 2}
    body.update(kw)
    return body


@pytest.mark.parametrize("who", ["admin", "pharmacist", "cashier", "inventory"])
def test_parse_gs1_open_to_clinical_roles(ctx, who):
    client, heads, ids = ctx
    r = client.get("/api/clinical/parse-gs1", params={"code": EAN13}, headers=heads[who])
    assert r.status_code == 200, r.text
    assert r.json()["medicine"]["id"] == ids["med"]


def test_parse_gs1_requires_login(ctx):
    client, _, _ = ctx
    assert client.get("/api/clinical/parse-gs1", params={"code": EAN13}).status_code == 401


def test_parse_gs1_hides_cost_from_non_cost_roles(ctx):
    client, heads, _ = ctx
    r = client.get("/api/clinical/parse-gs1", params={"code": EAN13}, headers=heads["cashier"])
    assert r.status_code == 200 and "purchase_price" not in r.json()["medicine"]


def test_parse_gs1_empty_code_is_a_clean_validation_error(ctx):
    client, heads, _ = ctx
    r = client.get("/api/clinical/parse-gs1", params={"code": ""}, headers=heads["admin"])
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "validation_error" and body["errors"][0]["field"] == "code"
    assert client.get("/api/clinical/parse-gs1", headers=heads["admin"]).status_code == 422  # missing param


def test_parse_gs1_blank_or_unknown_code_returns_no_medicine_not_500(ctx):
    client, heads, _ = ctx
    for code in ("   ", "0000000000000", "x" * 3000):
        r = client.get("/api/clinical/parse-gs1", params={"code": code}, headers=heads["admin"])
        assert r.status_code == 200, (code[:10], r.text[:200])
        assert r.json()["medicine"] is None


def test_parse_gs1_matches_by_gtin14_ean13_and_padded_plain_code(ctx):
    client, heads, ids = ctx
    for code in (f"(01){GTIN14}(10)L1", f"01{GTIN14}10L1", f"  {EAN13}  ", f"]d201{GTIN14}"):
        r = client.get("/api/clinical/parse-gs1", params={"code": code}, headers=heads["admin"])
        assert r.status_code == 200 and r.json()["medicine"]["id"] == ids["med"], code


def test_parse_gs1_ignores_inactive_medicines(ctx):
    client, heads, ids = ctx
    db = SessionLocal()
    try:
        db.get(Medicine, ids["other"]).is_active = False
        db.commit()
        r = client.get("/api/clinical/parse-gs1", params={"code": ids["other_barcode"]}, headers=heads["admin"])
        assert r.status_code == 200 and r.json()["medicine"] is None
    finally:
        db.get(Medicine, ids["other"]).is_active = True
        db.commit()
        db.close()


def test_parse_gs1_reports_expiry_state_from_the_business_day(ctx):
    client, heads, _ = ctx
    d = clock.today()
    r = client.get("/api/clinical/parse-gs1", params={"code": f"(01){GTIN14}(17){d:%y%m%d}(10)L"}, headers=heads["admin"])
    body = r.json()
    assert (body["expiry_date"], body["days_to_expiry"], body["is_expired"]) == (d.isoformat(), 0, True)
    assert body["batch_number"] == "L" and body["medicine"]["id"]


def test_barcode_lookup_error_shape_and_auth(ctx):
    client, heads, _ = ctx
    r = client.get("/api/medicines/barcode/does-not-exist", headers=heads["admin"])
    assert r.status_code == 404 and r.json()["code"] == "medicine_barcode_not_found"
    assert client.get(f"/api/medicines/barcode/{EAN13}").status_code == 401


def test_barcode_lookup_accepts_arabic_indic_digits_and_padding(ctx):
    client, heads, ids = ctx
    for code in (EAN13.translate(AR_DIGITS), f" {EAN13} "):
        r = client.get(f"/api/medicines/barcode/{code}", headers=heads["admin"])
        assert r.status_code == 200 and r.json()["id"] == ids["med"], code


def test_barcode_lookup_finds_the_same_gtin_in_padded_forms(ctx):
    client, heads, ids = ctx
    for code in (GTIN14, f" {GTIN14} "):  # the carton GTIN-14 of the stored EAN-13
        r = client.get(f"/api/medicines/barcode/{code}", headers=heads["admin"])
        assert r.status_code == 200 and r.json()["id"] == ids["med"], code
    # a different number with the same trailing digits is still not found
    assert client.get("/api/medicines/barcode/16221001000014", headers=heads["admin"]).status_code == 404


# ---------------------------------------------------------------- uniqueness on write

def test_create_with_taken_barcode_is_a_clean_400_not_a_500(ctx):
    client, heads, _ = ctx
    r = client.post("/api/medicines", headers=heads["admin"], json=_new_med(EAN13))
    assert (r.status_code, r.json()["code"]) == (400, "medicine_barcode_taken"), r.text


def test_create_with_arabic_indic_duplicate_is_caught_after_normalization(ctx):
    client, heads, _ = ctx
    r = client.post("/api/medicines", headers=heads["admin"], json=_new_med(EAN13.translate(AR_DIGITS)))
    assert (r.status_code, r.json()["code"]) == (400, "medicine_barcode_taken"), r.text


def test_create_with_arabic_indic_barcode_is_stored_as_ascii_and_scannable(ctx):
    client, heads, _ = ctx
    r = client.post("/api/medicines", headers=heads["admin"], json=_new_med("9990003333333".translate(AR_DIGITS)))
    assert r.status_code in (200, 201), r.text
    assert r.json()["barcode"] == "9990003333333"
    assert client.get("/api/medicines/barcode/9990003333333", headers=heads["admin"]).status_code == 200


def test_update_to_another_medicines_barcode_is_refused_with_stable_code(ctx):
    client, heads, ids = ctx
    r = client.put(f"/api/medicines/{ids['other']}", headers=heads["admin"], json={"barcode": EAN13})
    assert (r.status_code, r.json()["code"]) == (400, "medicine_barcode_taken"), r.text
    # the loser keeps its own barcode
    assert client.get(f"/api/medicines/barcode/{ids['other_barcode']}", headers=heads["admin"]).json()["id"] == ids["other"]

"""Offline license core: signatures, machine binding, expiry, grace, clock rollback, file handling."""
import copy
from datetime import date, timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.modules.platform import licensing as L

TODAY = date(2027, 3, 10)
MACHINE = "1A2B-3C4D-5E6F-7A8B"


@pytest.fixture(scope="module")
def key():
    return Ed25519PrivateKey.generate()


def _doc(key, *, expires=TODAY + timedelta(days=200), machine=MACHINE):
    payload = L.build_payload(license_id="LIC-1", customer="Test Pharmacy", machine_id=machine,
                              expires_at=expires, issued_at=TODAY)
    return L.sign_license(payload, key)


def _eval(doc, key, today=TODAY, machine=MACHINE, grace=14):
    return L.evaluate(doc, key.public_key(), today, machine, grace)


def test_valid_license():
    k = Ed25519PrivateKey.generate()
    st = _eval(_doc(k), k)
    assert st.state == L.STATE_VALID and st.writable and st.days_left == 200 and st.customer == "Test Pharmacy"


def test_no_file_is_unlicensed_and_read_only(key):
    st = _eval(None, key)
    assert st.state == L.STATE_UNLICENSED and not st.writable


def test_tampered_expiry_is_rejected(key):
    doc = _doc(key, expires=TODAY + timedelta(days=5))
    forged = copy.deepcopy(doc)
    forged["payload"]["expires_at"] = "2099-01-01"
    st = _eval(forged, key)
    assert st.state == L.STATE_INVALID and not st.writable


def test_signature_from_another_key_is_rejected(key):
    other = Ed25519PrivateKey.generate()
    assert _eval(_doc(other), key).state == L.STATE_INVALID


def test_wrong_machine(key):
    st = _eval(_doc(key, machine="FFFF-FFFF-FFFF-FFFF"), key)
    assert st.state == L.STATE_WRONG_MACHINE and not st.writable


def test_any_machine_license(key):
    assert _eval(_doc(key, machine=None), key, machine="0000-1111-2222-3333").state == L.STATE_VALID


def test_perpetual_license(key):
    st = _eval(_doc(key, expires=None), key, today=date(2099, 1, 1))
    assert st.state == L.STATE_VALID and st.days_left is None


def test_expiring_warning_window(key):
    doc = _doc(key, expires=TODAY + timedelta(days=30))
    assert _eval(doc, key).state == L.STATE_EXPIRING
    assert _eval(_doc(key, expires=TODAY + timedelta(days=31)), key).state == L.STATE_VALID
    assert _eval(doc, key, today=TODAY + timedelta(days=30)).state == L.STATE_EXPIRING  # last valid day


def test_grace_then_read_only(key):
    exp = TODAY
    doc = _doc(key, expires=exp)
    first_grace = _eval(doc, key, today=exp + timedelta(days=1))
    assert first_grace.state == L.STATE_GRACE and first_grace.writable and first_grace.days_left == -1
    last_grace = _eval(doc, key, today=exp + timedelta(days=14))
    assert last_grace.state == L.STATE_GRACE and last_grace.writable
    after = _eval(doc, key, today=exp + timedelta(days=15))
    assert after.state == L.STATE_EXPIRED and not after.writable
    assert after.grace_ends_at == (exp + timedelta(days=14)).isoformat()


def test_zero_grace_goes_read_only_the_day_after(key):
    doc = _doc(key, expires=TODAY)
    assert _eval(doc, key, today=TODAY + timedelta(days=1), grace=0).state == L.STATE_EXPIRED


def test_malformed_documents(key):
    for bad in ({}, {"payload": 1, "signature": "x"}, {"payload": {}, "signature": 5}, [], "x"):
        assert _eval(bad, key).state == L.STATE_INVALID
    bad_b64 = _doc(key)
    bad_b64["signature"] = "***"
    assert _eval(bad_b64, key).state == L.STATE_INVALID


def test_wrong_product_is_rejected(key):
    payload = L.build_payload(license_id="X", customer="C", machine_id=MACHINE, expires_at=None, issued_at=TODAY)
    payload["product"] = "other"
    assert _eval(L.sign_license(payload, key), key).state == L.STATE_INVALID


def test_no_public_key_never_validates(key):
    assert L.evaluate(_doc(key), None, TODAY, MACHINE).state == L.STATE_INVALID


def test_machine_id_normalizing():
    assert L.normalize_machine_id("1a2b 3c4d5e6f7a8b") == MACHINE
    for bad in ("", "xyz", "1A2B-3C4D-5E6F", "1A2B-3C4D-5E6F-7A8BB"):
        with pytest.raises(L.LicenseError):
            L.normalize_machine_id(bad)


def test_fingerprint_is_stable_and_one_way():
    a = L.machine_fingerprint("raw-id-123")
    assert a == L.machine_fingerprint("  RAW-ID-123 ")
    assert a != L.machine_fingerprint("raw-id-124")
    assert "raw" not in a.lower() and L.normalize_machine_id(a) == a
    assert L.machine_fingerprint() == L.machine_fingerprint()  # real machine: deterministic


def test_public_key_b64_round_trip():
    from cryptography.hazmat.primitives import serialization
    k = Ed25519PrivateKey.generate()
    raw = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    pk = L.public_key_from_b64(L._b64e(raw))
    assert L.verify_document(L.sign_license({"product": "pharmacore", "v": 1, "license_id": "a", "customer": "b",
                                             "machine_id": "*", "issued_at": "2027-01-01", "expires_at": None}, k), pk)
    with pytest.raises(L.LicenseError):
        L.public_key_from_b64("AAAA")


def test_clock_rollback_guard(tmp_path):
    marker = tmp_path / "clock"
    assert L.effective_today(date(2027, 3, 10), marker) == date(2027, 3, 10)
    assert L.effective_today(date(2027, 3, 12), marker) == date(2027, 3, 12)
    # the PC clock is set back: the latest date seen wins
    assert L.effective_today(date(2027, 1, 1), marker) == date(2027, 3, 12)
    # unreadable marker never breaks the check
    marker.write_text("garbage")
    assert L.effective_today(date(2027, 1, 1), marker) == date(2027, 1, 1)
    assert L.effective_today(date(2027, 1, 1), tmp_path / "missing_dir" / "clock") == date(2027, 1, 1)


def test_file_round_trip_and_damaged_file(tmp_path, key):
    path = tmp_path / "pharmacore.license"
    assert L.read_license_file(path) is None
    doc = _doc(key)
    L.write_license_file(path, doc)
    assert L.read_license_file(path) == doc
    assert not list(tmp_path.glob("*.tmp"))
    path.write_text("{not json")
    with pytest.raises(L.LicenseError):
        L.read_license_file(path)
    with pytest.raises(L.LicenseError):
        L.parse_license_text("[1]")

"""License enforcement: off by default, read-only after expiry plus grace, activation, and the always-open routes."""
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_license_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'license.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import json  # noqa: E402

import pytest  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog  # noqa: E402
from app.modules.platform import license_service as svc  # noqa: E402
from app.modules.platform import licensing as L  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

KEY = Ed25519PrivateKey.generate()
PUB = L._b64e(KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))
MACHINE = L.machine_fingerprint()


@pytest.fixture(scope="module")
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_database(db)
    finally:
        db.close()
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture()
def lic(monkeypatch, tmp_path):
    monkeypatch.setenv("PHARMACORE_LICENSE_FILE", str(tmp_path / "pharmacore.license"))
    monkeypatch.setenv("PHARMACORE_LICENSE_PUBLIC_KEY", PUB)
    monkeypatch.delenv("PHARMACORE_LICENSE_GRACE_DAYS", raising=False)
    svc.reset_cache()
    yield tmp_path / "pharmacore.license"
    svc.reset_cache()


def _license_text(expires, machine=MACHINE, key=KEY):
    payload = L.build_payload(license_id="LIC-T", customer="Test Pharmacy", machine_id=machine,
                              expires_at=expires, issued_at=clock.today())
    return json.dumps(L.sign_license(payload, key))


def _admin(client):
    sec.clear_failed_logins("login:admin")
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _write_probe(client, h):
    """Any mutating call that is not exempt. The status code only matters when it is the license 403."""
    return client.post("/api/branches", json={"name": "probe"}, headers=h)


def test_default_is_off_and_nothing_is_blocked(client, monkeypatch):
    monkeypatch.delenv("PHARMACORE_LICENSE_MODE", raising=False)
    svc.reset_cache()
    h = _admin(client)
    assert client.get("/api/license/status").status_code == 401  # not public
    st = client.get("/api/license/status", headers=h).json()
    assert st["state"] == "off" and st["writable"] is True
    assert _write_probe(client, h).json().get("code") != "license_read_only"


def test_enforce_without_public_key_stays_off(client, monkeypatch):
    monkeypatch.setenv("PHARMACORE_LICENSE_MODE", "enforce")
    monkeypatch.delenv("PHARMACORE_LICENSE_PUBLIC_KEY", raising=False)
    monkeypatch.setattr(svc, "LICENSE_PUBLIC_KEY", "")
    svc.reset_cache()
    h = _admin(client)
    assert client.get("/api/license/status", headers=h).json()["state"] == "off"
    assert _write_probe(client, h).json().get("code") != "license_read_only"


def test_unlicensed_is_read_only_but_sign_in_status_and_reads_work(client, lic, monkeypatch):
    monkeypatch.setenv("PHARMACORE_LICENSE_MODE", "enforce")
    h = _admin(client)  # sign-in is exempt
    st = client.get("/api/license/status", headers=h).json()
    assert st["state"] == "unlicensed" and st["writable"] is False and st["machine_id"] == MACHINE
    r = _write_probe(client, h)
    assert r.status_code == 403 and r.json()["code"] == "license_read_only" and r.json()["license_state"] == "unlicensed"
    assert client.get("/api/auth/me", headers=h).status_code == 200  # reads stay open
    assert client.post("/api/security/backup", headers=h).json().get("code") != "license_read_only"  # backups stay open


def test_activate_rules(client, lic, monkeypatch):
    monkeypatch.setenv("PHARMACORE_LICENSE_MODE", "enforce")
    h = _admin(client)
    assert client.post("/api/license/activate", json={"license": "x"}).status_code in (401, 403)  # needs sign-in
    # wrong machine, wrong key, expired past grace, garbage: all refused, nothing stored
    today = clock.today()
    for text in (_license_text(today + timedelta(days=30), machine="FFFF-FFFF-FFFF-FFFF"),
                 _license_text(today + timedelta(days=30), key=Ed25519PrivateKey.generate()),
                 _license_text(today - timedelta(days=60)), "not json"):
        r = client.post("/api/license/activate", json={"license": text}, headers=h)
        assert r.status_code == 422 and r.json()["code"] == "license_rejected", r.text
    assert not lic.exists()
    r = client.post("/api/license/activate", json={"license": _license_text(today + timedelta(days=90))}, headers=h)
    assert r.status_code == 200 and r.json()["state"] == "valid" and r.json()["writable"] is True
    assert lic.exists()
    assert _write_probe(client, h).json().get("code") != "license_read_only"
    db = SessionLocal()
    try:
        assert db.query(AuditLog).filter(AuditLog.action == "LICENSE_ACTIVATED").count() == 1
    finally:
        db.close()


def test_bad_replacement_never_overwrites_a_working_license(client, lic, monkeypatch):
    monkeypatch.setenv("PHARMACORE_LICENSE_MODE", "enforce")
    h = _admin(client)
    good = _license_text(clock.today() + timedelta(days=90))
    assert client.post("/api/license/activate", json={"license": good}, headers=h).status_code == 200
    before = lic.read_text()
    assert client.post("/api/license/activate", json={"license": "{}"}, headers=h).status_code == 422
    assert lic.read_text() == before


def test_grace_then_read_only_follow_the_calendar(client, lic, monkeypatch):
    monkeypatch.setenv("PHARMACORE_LICENSE_MODE", "enforce")
    h = _admin(client)
    expiry = clock.today() + timedelta(days=5)
    lic.write_text(_license_text(expiry))
    svc.reset_cache()
    real_today = clock.today

    def at(days_after_expiry):
        monkeypatch.setattr(clock, "today", lambda: expiry + timedelta(days=days_after_expiry))
        monkeypatch.setattr(svc, "_clock_marker", lambda: lic.with_name(f".clock{days_after_expiry}"))
        svc.reset_cache()

    at(0)
    assert client.get("/api/license/status", headers=h).json()["state"] == "expiring"
    at(1)
    st = client.get("/api/license/status", headers=h).json()
    assert st["state"] == "grace" and st["writable"] is True
    assert _write_probe(client, h).json().get("code") != "license_read_only"
    at(15)
    assert client.get("/api/license/status", headers=h).json()["state"] == "expired"
    r = _write_probe(client, h)
    assert r.status_code == 403 and r.json()["code"] == "license_read_only"
    monkeypatch.setattr(clock, "today", real_today)


def test_guard_decision_table():
    from app.modules.platform.license_guard import blocks_write
    ro = L.LicenseStatus(L.STATE_EXPIRED)
    rw = L.LicenseStatus(L.STATE_GRACE)
    assert blocks_write("POST", "/api/sales", ro) and not blocks_write("POST", "/api/sales", rw)
    assert not blocks_write("GET", "/api/sales", ro)
    for exempt in ("/api/auth/login", "/api/setup/bootstrap", "/api/license/activate", "/api/security/backup",
                   "/api/sessions/heartbeat"):
        assert not blocks_write("POST", exempt, ro)
    assert not blocks_write("POST", "/not-api/x", ro)
    # a session correction rewrites attendance and payroll hours: blocked while the license is read-only
    assert blocks_write("POST", "/api/sessions/7/correct", ro) and not blocks_write("POST", "/api/sessions/7/correct", rw)
    for exempt in ("/api/sessions/lock", "/api/sessions/unlock"):
        assert not blocks_write("POST", exempt, ro)

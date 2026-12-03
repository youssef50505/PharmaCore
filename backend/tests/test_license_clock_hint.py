"""A clock set far ahead once must not leave the owner with a bare 'expired' message and no way to find the cause."""
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_licclock_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'x.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import json  # noqa: E402

import pytest  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from app.core import clock  # noqa: E402
from app.modules.platform import license_service as svc  # noqa: E402
from app.modules.platform import licensing as L  # noqa: E402

KEY = Ed25519PrivateKey.generate()
PUB = L._b64e(KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


@pytest.fixture()
def lic(monkeypatch, tmp_path):
    monkeypatch.setenv("PHARMACORE_LICENSE_MODE", "enforce")
    monkeypatch.setenv("PHARMACORE_LICENSE_FILE", str(tmp_path / "pharmacore.license"))
    monkeypatch.setenv("PHARMACORE_LICENSE_PUBLIC_KEY", PUB)
    svc.reset_cache()
    yield tmp_path
    svc.reset_cache()


def _text(expires):
    payload = L.build_payload(license_id="LIC-T", customer="T", machine_id=L.machine_fingerprint(),
                              expires_at=expires, issued_at=clock.today())
    return json.dumps(L.sign_license(payload, KEY))


def test_status_and_install_name_the_clock_cause(lic):
    (lic / ".license_clock").write_text((clock.today() + timedelta(days=900)).isoformat(), encoding="ascii")
    (lic / "pharmacore.license").write_text(_text(clock.today() + timedelta(days=200)), encoding="utf-8")
    st = svc.get_status(refresh=True)
    assert st.state == "expired"
    assert ".license_clock" in st.message and clock.today().isoformat() in st.message
    with pytest.raises(L.LicenseError) as e:
        svc.install_license(_text(clock.today() + timedelta(days=365)))
    assert ".license_clock" in str(e.value)
    # the documented remedy works
    (lic / ".license_clock").unlink()
    svc.reset_cache()
    assert svc.get_status(refresh=True).state == "valid"


def test_normal_clock_has_no_hint(lic):
    (lic / "pharmacore.license").write_text(_text(clock.today() - timedelta(days=100)), encoding="utf-8")
    assert ".license_clock" not in svc.get_status(refresh=True).message

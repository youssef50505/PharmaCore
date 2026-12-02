"""The owner's license tool: keygen, issue, inspect, verify, and that its output satisfies the app's checker."""
import importlib.util
import json
import stat
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.modules.platform import licensing as L

_spec = importlib.util.spec_from_file_location("license_tool", Path(__file__).resolve().parent.parent / "scripts" / "license_tool.py")
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)

MACHINE = "1A2B-3C4D-5E6F-7A8B"


@pytest.fixture()
def keys(tmp_path, capsys):
    assert tool.main(["keygen", "--out-dir", str(tmp_path / "k")]) == 0
    capsys.readouterr()
    pub = (tmp_path / "k" / "license_public.txt").read_text().strip()
    return tmp_path / "k" / "license_private.pem", pub


def test_keygen_writes_private_key_owner_only_and_refuses_overwrite(tmp_path):
    assert tool.main(["keygen", "--out-dir", str(tmp_path)]) == 0
    priv = tmp_path / "license_private.pem"
    if sys.platform != "win32":
        assert stat.S_IMODE(priv.stat().st_mode) == 0o600
    with pytest.raises(SystemExit):
        tool.main(["keygen", "--out-dir", str(tmp_path)])


def test_issue_then_app_accepts(keys, tmp_path):
    priv, pub = keys
    out = tmp_path / "a.license"
    assert tool.main(["issue", "--key", str(priv), "--customer", "Ahmed Pharmacy", "--machine", MACHINE,
                      "--days", "365", "--out", str(out)]) == 0
    doc = json.loads(out.read_text())
    st = L.evaluate(doc, L.public_key_from_b64(pub), date.today(), MACHINE)
    assert st.state == L.STATE_VALID and st.customer == "Ahmed Pharmacy"
    assert doc["payload"]["expires_at"] == (date.today() + timedelta(days=365)).isoformat()
    assert L.evaluate(doc, L.public_key_from_b64(pub), date.today(), "FFFF-FFFF-FFFF-FFFF").state == L.STATE_WRONG_MACHINE


def test_issue_requires_machine_or_any_and_an_expiry(keys, tmp_path):
    priv, _ = keys
    base = ["issue", "--key", str(priv), "--customer", "X", "--out", str(tmp_path / "x.license")]
    for extra in (["--days", "10"], ["--machine", MACHINE], ["--machine", MACHINE, "--any-machine", "--days", "5"],
                  ["--machine", MACHINE, "--perpetual", "--days", "5"]):
        with pytest.raises(SystemExit):
            tool.main(base + extra)
    assert not (tmp_path / "x.license").exists()
    with pytest.raises(L.LicenseError):
        tool.main(base + ["--machine", "not-a-code", "--days", "5"])


def test_perpetual_and_any_machine(keys, tmp_path):
    priv, pub = keys
    out = tmp_path / "p.license"
    assert tool.main(["issue", "--key", str(priv), "--customer", "X", "--any-machine", "--perpetual", "--out", str(out)]) == 0
    assert tool.main(["verify", str(out), f"--pubkey={pub}"]) == 0


def test_verify_and_inspect_reject_other_key(keys, tmp_path, capsys):
    priv, pub = keys
    out = tmp_path / "v.license"
    tool.main(["issue", "--key", str(priv), "--customer", "X", "--machine", MACHINE, "--days", "30", "--out", str(out)])
    other = tmp_path / "other"
    tool.main(["keygen", "--out-dir", str(other)])
    other_pub = (other / "license_public.txt").read_text().strip()
    assert tool.main(["inspect", str(out), f"--pubkey={other_pub}"]) == 1
    assert tool.main(["verify", str(out), f"--pubkey={other_pub}", "--machine", MACHINE]) == 1
    assert tool.main(["inspect", str(out), f"--pubkey={pub}"]) == 0
    assert tool.main(["verify", str(out), f"--pubkey={pub}", "--machine", MACHINE]) == 0


def test_passphrase_protected_key(tmp_path, monkeypatch):
    monkeypatch.setenv("LIC_PW", "s3cret")
    assert tool.main(["keygen", "--out-dir", str(tmp_path), "--passphrase-env", "LIC_PW"]) == 0
    assert b"ENCRYPTED" in (tmp_path / "license_private.pem").read_bytes()
    out = tmp_path / "e.license"
    assert tool.main(["issue", "--key", str(tmp_path / "license_private.pem"), "--passphrase-env", "LIC_PW",
                      "--customer", "X", "--any-machine", "--days", "5", "--out", str(out)]) == 0


def test_machine_id_command_prints_code(capsys):
    assert tool.main(["machine-id"]) == 0
    assert L.normalize_machine_id(capsys.readouterr().out.strip())


def test_public_key_starting_with_dash_is_accepted(tmp_path):
    """base64url keys can start with '-': that used to be read as a flag and failed CI at random.
    Search for a key that does (about 1 in 64), then check both ways of passing it."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    while True:
        key = Ed25519PrivateKey.generate()
        pub = tool.public_b64(key)
        if pub.startswith("-"):
            break
    priv = tmp_path / "dash.pem"
    tool.save_private_key(key, priv, None)
    out = tmp_path / "d.license"
    assert tool.main(["issue", "--key", str(priv), "--customer", "X", "--machine", MACHINE, "--days", "30", "--out", str(out)]) == 0
    assert tool.main(["inspect", str(out), f"--pubkey={pub}"]) == 0
    assert tool.main(["verify", str(out), f"--pubkey={pub}", "--machine", MACHINE]) == 0
    keyfile = tmp_path / "pub.txt"
    keyfile.write_text(pub + "\n")
    assert tool.main(["inspect", str(out), "--pubkey-file", str(keyfile)]) == 0


def test_pubkey_needs_exactly_one_source(keys, tmp_path):
    priv, pub = keys
    out = tmp_path / "o.license"
    tool.main(["issue", "--key", str(priv), "--customer", "X", "--any-machine", "--days", "5", "--out", str(out)])
    with pytest.raises(SystemExit):
        tool.main(["inspect", str(out)])
    keyfile = tmp_path / "k.txt"
    keyfile.write_text(pub)
    with pytest.raises(SystemExit):
        tool.main(["inspect", str(out), f"--pubkey={pub}", "--pubkey-file", str(keyfile)])
    assert tool.main(["inspect", str(out), "--pubkey-file", str(keyfile)]) == 0

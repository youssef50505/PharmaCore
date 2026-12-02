"""Owner tool for PharmaCore licenses. Runs offline on the owner's own computer.

    python scripts/license_tool.py keygen   --out-dir ~/pharmacore-keys
    python scripts/license_tool.py machine-id
    python scripts/license_tool.py issue    --key ~/pharmacore-keys/license_private.pem --customer "Pharmacy X" \
                                            --machine 1A2B-3C4D-5E6F-7A8B --days 365 --out pharmacy-x.license
    python scripts/license_tool.py inspect  pharmacy-x.license --pubkey-file ~/pharmacore-keys/license_public.txt
    python scripts/license_tool.py verify   pharmacy-x.license --pubkey=<public key> [--machine CODE]

Keep the private key off the pharmacy computers and off GitHub. Back it up: without it nobody can issue
renewals. See docs/licensing.md.
"""
from __future__ import annotations

import argparse
import getpass
import os
import secrets
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from app.modules.platform import licensing as L  # noqa: E402


def public_b64(private_key: Ed25519PrivateKey) -> str:
    raw = private_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return L._b64e(raw)


def _passphrase(env_name: str | None, confirm: bool) -> bytes | None:
    if env_name:
        value = os.environ.get(env_name, "")
        if not value:
            raise SystemExit(f"Environment variable {env_name} is empty.")
        return value.encode("utf-8")
    return None


def save_private_key(key: Ed25519PrivateKey, path: Path, passphrase: bytes | None) -> None:
    enc = serialization.BestAvailableEncryption(passphrase) if passphrase else serialization.NoEncryption()
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, enc)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # never overwrite an existing key
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)


def load_private_key(path: Path, passphrase: bytes | None) -> Ed25519PrivateKey:
    data = path.read_bytes()
    try:
        key = serialization.load_pem_private_key(data, password=passphrase)
    except TypeError:
        key = serialization.load_pem_private_key(data, password=getpass.getpass("Key passphrase: ").encode("utf-8"))
    if not isinstance(key, Ed25519PrivateKey):
        raise SystemExit("That file is not an Ed25519 private key.")
    return key


def cmd_keygen(args) -> int:
    out = Path(args.out_dir).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    priv = out / "license_private.pem"
    if priv.exists():
        raise SystemExit(f"{priv} already exists. Refusing to overwrite a signing key.")
    key = Ed25519PrivateKey.generate()
    save_private_key(key, priv, _passphrase(args.passphrase_env, True))
    pub = public_b64(key)
    (out / "license_public.txt").write_text(pub + "\n", encoding="ascii")
    print(f"Private key (keep secret, back it up): {priv}")
    print(f"Public key  (goes into the app build): {pub}")
    return 0


def cmd_machine_id(args) -> int:
    print(L.machine_fingerprint())
    return 0


def cmd_issue(args) -> int:
    key = load_private_key(Path(args.key).expanduser(), _passphrase(args.passphrase_env, False))
    if args.perpetual and (args.days or args.expires):
        raise SystemExit("Use --perpetual alone, or --days / --expires.")
    if args.perpetual:
        expires = None
    elif args.expires:
        expires = date.fromisoformat(args.expires)
    elif args.days:
        expires = date.today() + timedelta(days=args.days)
    else:
        raise SystemExit("Give --days N, --expires YYYY-MM-DD or --perpetual.")
    if args.any_machine == bool(args.machine):
        raise SystemExit("Give exactly one of --machine CODE or --any-machine.")
    payload = L.build_payload(
        license_id=args.license_id or "LIC-" + secrets.token_hex(4).upper(),
        customer=args.customer, machine_id=None if args.any_machine else args.machine,
        expires_at=expires, issued_at=date.today(), notes=args.notes or "")
    doc = L.sign_license(payload, key)
    out = Path(args.out)
    L.write_license_file(out, doc)
    print(f"Wrote {out}")
    print(f"  customer {payload['customer']}, id {payload['license_id']}, machine {payload['machine_id']}, expires {payload['expires_at'] or 'never'}")
    return 0


def _load_doc(path: str) -> dict:
    try:
        doc = L.read_license_file(Path(path))
    except L.LicenseError as exc:
        raise SystemExit(str(exc))
    if doc is None:
        raise SystemExit(f"{path} does not exist.")
    return doc


def _public_key(args):
    if bool(args.pubkey) == bool(args.pubkey_file):
        raise SystemExit("Give exactly one of --pubkey=KEY or --pubkey-file PATH.")
    text = args.pubkey or Path(args.pubkey_file).expanduser().read_text(encoding="ascii")
    return L.public_key_from_b64(text)


def cmd_inspect(args) -> int:
    doc = _load_doc(args.file)
    pk = _public_key(args)
    try:
        payload = L.verify_document(doc, pk)
    except L.LicenseError as exc:
        print(f"NOT VALID: {exc}")
        return 1
    for k in ("license_id", "customer", "machine_id", "issued_at", "expires_at", "notes"):
        print(f"{k}: {payload.get(k)}")
    return 0


def cmd_verify(args) -> int:
    doc = _load_doc(args.file)
    machine = L.normalize_machine_id(args.machine) if args.machine else L.machine_fingerprint()
    st = L.evaluate(doc, _public_key(args), date.today(), machine)
    print(f"{st.state}: {st.message}")
    return 0 if st.writable else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="PharmaCore license tool (offline)")
    sub = p.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keygen", help="create the signing key pair (once)")
    k.add_argument("--out-dir", required=True)
    k.add_argument("--passphrase-env", help="name of an environment variable holding a passphrase for the private key")
    k.set_defaults(fn=cmd_keygen)
    sub.add_parser("machine-id", help="print this computer's machine code").set_defaults(fn=cmd_machine_id)
    i = sub.add_parser("issue", help="sign a license file for a customer")
    i.add_argument("--key", required=True)
    i.add_argument("--passphrase-env")
    i.add_argument("--customer", required=True)
    i.add_argument("--machine", help="machine code shown on the customer's activation screen")
    i.add_argument("--any-machine", action="store_true", help="not bound to one computer (use sparingly)")
    i.add_argument("--days", type=int)
    i.add_argument("--expires", help="YYYY-MM-DD")
    i.add_argument("--perpetual", action="store_true")
    i.add_argument("--license-id")
    i.add_argument("--notes")
    i.add_argument("--out", required=True)
    i.set_defaults(fn=cmd_issue)
    for name, fn, helptext in (("inspect", cmd_inspect, "show what a license file contains"),
                               ("verify", cmd_verify, "check a license as the app would")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("file")
        # a base64url key can start with "-", which argparse reads as a flag: use --pubkey=KEY or --pubkey-file
        s.add_argument("--pubkey", help="public key text; write it as --pubkey=KEY because a key may start with '-'")
        s.add_argument("--pubkey-file", help="file holding the public key (license_public.txt from keygen)")
        if name == "verify":
            s.add_argument("--machine", help="check against this machine code instead of this computer")
        s.set_defaults(fn=fn)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())

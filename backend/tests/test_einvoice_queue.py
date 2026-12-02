"""ETA outbox: chain, ingest, retry, bisect, verdict, reissue, signer, HTTP client, migration."""
import json
import os
import stat
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_eta_q_"))
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(TMP / 'q.db').as_posix()}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, inspect  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, EtaOutbox, EtaPosChain, Medicine, Sale, SaleItem, SaleReturn, SaleReturnItem, SystemSetting, User  # noqa: E402
from app.modules.finance import einvoice_queue as q  # noqa: E402
from app.modules.finance.einvoice_client import (  # noqa: E402
    EtaAuthError, EtaClient, EtaRejectedError, EtaRetryableError, ReceiptStatus, SubmitResult,
)
from app.modules.finance.einvoice_config import load_config  # noqa: E402
from app.modules.finance.einvoice_signing import ExternalCommandSigner, SigningError, signer_from_command  # noqa: E402

SETTINGS = {
    "eta_enabled": "true", "eta_start_at": "2026-01-01T00:00:00", "tax_number": "774552901",
    "pharmacy_name_ar": "صيدلية", "eta_pos_serial": "POS-1", "eta_branch_code": "0",
    "eta_branch_governorate": "Ismailia", "eta_branch_region_city": "Ismailia",
    "eta_branch_street": "Main", "eta_branch_building": "1",
}
NOW = datetime(2026, 3, 1, 12, 0, 0)


@pytest.fixture()
def db(monkeypatch):
    monkeypatch.setenv("PHARMACORE_ETA_CLIENT_ID", "id")
    monkeypatch.setenv("PHARMACORE_ETA_CLIENT_SECRET", "secret")
    monkeypatch.setenv("PHARMACORE_ETA_PRESHARED_KEY", "key")
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    s = SessionLocal()
    s.add(Branch(id=1, code="MAIN", name_en="Main", name_ar="الرئيسي"))
    s.add(User(id=1, username="u", full_name_en="U", full_name_ar="U", password_hash="x", role="admin", branch_id=1))
    s.add(Medicine(id=1, name_en="Panadol", name_ar="بنادول", egs_tax_code="EG-100001-0001", barcode="6221234567890"))
    for k, v in SETTINGS.items():
        s.add(SystemSetting(key=k, value=v))
    s.commit()
    yield s
    s.close()


def make_sale(db, n, status="completed", when=None):
    sale = Sale(invoice_number=f"INV-{n}", branch_id=1, cashier_id=1, subtotal=100.0, discount_amount=0.0,
                tax_amount=0.0, total_amount=100.0, amount_paid=100.0, payment_method="cash", status=status,
                created_at=when or datetime(2026, 2, 1, 10, n % 60, 0), eta_status="pending_config")
    db.add(sale)
    db.flush()
    db.add(SaleItem(sale_id=sale.id, medicine_id=1, medicine_name_en="Panadol", medicine_name_ar="بنادول",
                    quantity=2, unit="box", unit_price=50.0, line_total=100.0))
    db.commit()
    return sale


class FakeClient:
    def __init__(self, behaviours=None):
        self.calls = []
        self.behaviours = list(behaviours or [])
        self.statuses = {}

    def submit(self, body):
        docs = json.loads(body)["receipts"]
        self.calls.append(docs)
        if self.behaviours:
            b = self.behaviours.pop(0)
            if isinstance(b, Exception):
                raise b
            if callable(b):
                return b(docs)
        return SubmitResult("sub-1", accepted=[{"uuid": d["header"]["uuid"], "longId": "L"} for d in docs])

    def get_submission(self, sub):
        return list(self.statuses.get(sub, []))


def run(db, client, signer=None, now=NOW):
    return q.process_due(db, lambda cfg: client, lambda cfg: signer, now)


def test_ingest_chain_and_status(db):
    a, b = make_sale(db, 1), make_sale(db, 2)
    assert q.ingest(db, NOW)["sales"] == 2
    rows = db.query(EtaOutbox).order_by(EtaOutbox.id).all()
    assert [r.status for r in rows] == ["queued", "queued"]
    assert rows[0].previous_uuid == "" and rows[1].previous_uuid == rows[0].uuid
    assert db.get(EtaPosChain, "POS-1").last_uuid == rows[1].uuid
    db.refresh(a)
    assert a.eta_status == "queued" and a.eta_uuid == rows[0].uuid
    assert q.ingest(db, NOW)["sales"] == 0  # idempotent


def test_disabled_or_before_start_does_nothing(db):
    make_sale(db, 1, when=datetime(2025, 12, 31, 10, 0, 0))
    assert q.ingest(db, NOW)["sales"] == 0
    db.query(SystemSetting).filter_by(key="eta_enabled").update({"value": "false"})
    db.commit()
    make_sale(db, 2)
    assert q.ingest(db, NOW) == {"sales": 0, "returns": 0, "skipped": 0}


def test_blocked_without_item_code_then_unblocked(db):
    db.get(Medicine, 1).egs_tax_code = ""
    db.get(Medicine, 1).barcode = ""
    db.commit()
    s = make_sale(db, 1)
    q.ingest(db, NOW)
    row = db.query(EtaOutbox).one()
    assert row.status == "blocked" and row.last_error
    assert db.get(EtaPosChain, "POS-1").last_uuid == ""
    db.refresh(s)
    assert s.eta_status == "failed"
    db.get(Medicine, 1).egs_tax_code = "EG-100001-0001"
    db.commit()
    assert q.retry_blocked(db, NOW) == 1
    row = db.query(EtaOutbox).one()
    assert row.status == "queued"


def test_send_marks_submitted_then_valid(db):
    s = make_sale(db, 1)
    q.ingest(db, NOW)
    c = FakeClient()
    assert run(db, c)["sent"] == 1
    row = db.query(EtaOutbox).one()
    assert row.status == "submitted" and row.submission_uuid == "sub-1" and row.long_id == "L"
    c.statuses["sub-1"] = [ReceiptStatus(row.uuid, "InProgress")]
    assert q.poll_submitted(db, lambda cfg: c, NOW)["pending"] == 1
    c.statuses["sub-1"] = [ReceiptStatus(row.uuid, "Valid", "LONG")]
    assert q.poll_submitted(db, lambda cfg: c, NOW)["valid"] == 1
    db.refresh(row)
    db.refresh(s)
    assert row.status == "valid" and s.eta_status == "valid"


def test_retryable_error_backs_off_and_keeps_row(db):
    make_sale(db, 1)
    q.ingest(db, NOW)
    run(db, FakeClient([EtaRetryableError("busy", 120)]))
    row = db.query(EtaOutbox).one()
    assert row.status == "queued" and row.attempts == 1
    assert row.next_attempt_at == NOW + timedelta(seconds=120)
    assert run(db, FakeClient())["sent"] == 0  # not due yet
    assert run(db, FakeClient(), now=NOW + timedelta(seconds=121))["sent"] == 1


def test_auth_error_keeps_rows_queued(db):
    make_sale(db, 1)
    q.ingest(db, NOW)
    run(db, FakeClient([EtaAuthError("no")]))
    row = db.query(EtaOutbox).one()
    assert row.status == "queued" and row.next_attempt_at > NOW + timedelta(minutes=20)


def test_rejected_batch_is_bisected_to_the_bad_receipt(db):
    for n in range(1, 4):
        make_sale(db, n)
    q.ingest(db, NOW)
    bad = db.query(EtaOutbox).order_by(EtaOutbox.id).all()[1].uuid

    def fail_if_bad(docs):
        if any(d["header"]["uuid"] == bad for d in docs):
            raise EtaRejectedError("bad receipt", 400, "BadRequest")
        return SubmitResult("s", accepted=[{"uuid": d["header"]["uuid"]} for d in docs])

    c = FakeClient([fail_if_bad] * 10)
    c.behaviours = [fail_if_bad] * 10
    out = run(db, c)
    assert out["sent"] == 2 and out["rejected"] == 1
    rows = {r.uuid: r.status for r in db.query(EtaOutbox).all()}
    assert rows[bad] == "invalid" and list(rows.values()).count("submitted") == 2


def test_per_receipt_rejection_in_response(db):
    make_sale(db, 1)
    q.ingest(db, NOW)
    row = db.query(EtaOutbox).one()
    c = FakeClient([lambda d: SubmitResult("s", rejected=[{"uuid": row.uuid, "error": {"message": "nope", "details": [{"message": "x"}]}}])])
    assert run(db, c)["rejected"] == 1
    db.refresh(row)
    assert row.status == "invalid" and "nope" in row.last_error


def test_reply_that_omits_a_receipt_keeps_it_queued(db):
    # ETA (or a proxy) answered 200 but mentioned only one of the two receipts: the unmentioned one
    # was not submitted and must stay queued with a backoff, not poll for a verdict forever.
    make_sale(db, 1)
    make_sale(db, 2)
    q.ingest(db, NOW)
    rows = db.query(EtaOutbox).order_by(EtaOutbox.id).all()
    mentioned = rows[0].uuid
    c = FakeClient([lambda d: SubmitResult("s", accepted=[{"uuid": mentioned, "longId": "L"}])])
    stats = run(db, c)
    assert stats == {"sent": 1, "rejected": 0, "retry": 1}
    db.expire_all()
    done, pending = db.query(EtaOutbox).order_by(EtaOutbox.id).all()
    assert done.status == "submitted" and done.submission_uuid == "s"
    assert pending.status == "queued" and pending.submission_uuid in (None, "")
    assert pending.next_attempt_at is not None and "did not mention" in pending.last_error


def test_reissue_links_old_uuid_and_keeps_chain(db):
    make_sale(db, 1)
    make_sale(db, 2)
    q.ingest(db, NOW)
    first = db.query(EtaOutbox).order_by(EtaOutbox.id).first()
    first.status = "invalid"
    db.commit()
    new = q.reissue(db, first.id, NOW)
    db.refresh(first)
    assert first.status == "superseded"
    assert new.reference_old_uuid == first.uuid and new.previous_uuid == first.previous_uuid
    assert new.uuid != first.uuid and new.status == "queued"
    with pytest.raises(ValueError):
        q.reissue(db, new.id, NOW)


def test_reissue_of_a_return_receipt_is_a_clean_error(db):
    make_sale(db, 1)
    q.ingest(db, NOW)
    row = db.query(EtaOutbox).one()
    row.status, row.doc_kind = "invalid", "return"
    db.commit()
    with pytest.raises(ValueError, match="return receipts"):
        q.reissue(db, row.id, NOW)


def test_return_references_sale_receipt_and_full_refund_is_synthetic(db):
    s = make_sale(db, 1)
    q.ingest(db, NOW)
    sale_uuid = db.query(EtaOutbox).one().uuid
    s.status = "refunded"
    db.commit()
    assert q.ingest(db, NOW)["returns"] == 1
    ret = db.query(EtaOutbox).filter_by(doc_kind="return").one()
    assert ret.receipt_number == f"REF-{s.id}" and ret.status == "queued"
    assert json.loads(ret.payload)["header"]["referenceUUID"] == sale_uuid
    assert q.ingest(db, NOW)["returns"] == 0


def test_queue_summary_flags_at_risk(db):
    make_sale(db, 1)
    q.ingest(db, NOW)
    assert q.queue_summary(db, now=NOW)["at_risk"] == 0
    assert q.queue_summary(db, now=NOW + timedelta(hours=21))["at_risk"] == 1


def test_batches_respect_receipt_limit():
    rows = [EtaOutbox(payload="{}") for _ in range(1200)]
    assert len(q._take_batch(rows)) == 500


def test_signer_command_roundtrip(tmp_path):
    script = tmp_path / "sign.py"
    script.write_text(
        "import base64, sys\n"
        "sys.stdin.readline()\n"
        "sys.stdout.write(base64.b64encode(b'\\x00' * 80).decode())\n",
        encoding="utf-8",
    )
    assert ExternalCommandSigner(f'"{sys.executable}" "{script}"').sign(b"\x01" * 32)
    assert signer_from_command("") is None
    bad = tmp_path / "bad.py"
    bad.write_text("import sys\nsys.exit(3)\n", encoding="utf-8")
    with pytest.raises(SigningError):
        ExternalCommandSigner(f'"{sys.executable}" "{bad}"').sign(b"\x00" * 32)


def test_signed_batch_carries_signature(db):
    make_sale(db, 1)
    q.ingest(db, NOW)

    class S:
        def sign(self, digest):
            assert len(digest) == 32
            return "QUJD"

    seen = {}
    c = FakeClient()
    orig = c.submit
    c.submit = lambda body: (seen.update(json.loads(body)), orig(body))[1]
    run(db, c, S())
    assert seen["signatures"] == [{"signatureType": "I", "value": "QUJD"}]


def test_http_client_login_submit_and_errors():
    cfg = load_config(
        SETTINGS,
        env={"PHARMACORE_ETA_CLIENT_ID": "id", "PHARMACORE_ETA_CLIENT_SECRET": "sec", "PHARMACORE_ETA_PRESHARED_KEY": "k"},
    )
    seen = {"auth": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/connect/token"):
            seen["auth"] += 1
            assert req.headers["posserial"] == "POS-1"
            return httpx.Response(200, json={"access_token": "T", "expires_in": 3600})
        assert req.headers["Authorization"] == "Bearer T"
        if req.method == "POST":
            if seen.get("mode") == "busy":
                return httpx.Response(429, headers={"Retry-After": "7"}, json={})
            if seen.get("mode") == "bad":
                return httpx.Response(400, json={"error": {"code": "BadRequest", "message": "x"}})
            return httpx.Response(202, json={"submissionUUID": "S1", "acceptedDocuments": [{"uuid": "u"}], "rejectedDocuments": []})
        return httpx.Response(200, json={"status": "Valid", "receipts": [{"uuid": "u", "status": "Valid", "longId": "L"}]})

    c = EtaClient(cfg, httpx.Client(transport=httpx.MockTransport(handler)))
    assert c.submit(b"{}").submission_uuid == "S1"
    assert seen["auth"] == 1
    seen["mode"] = "busy"
    with pytest.raises(EtaRetryableError) as e:
        c.submit(b"{}")
    assert e.value.retry_after == 7
    seen["mode"] = "bad"
    with pytest.raises(EtaRejectedError):
        c.submit(b"{}")
    st = c.get_submission("S1")
    assert st[0].status == "Valid" and st[0].long_id == "L"


def test_client_refuses_without_credentials():
    c = EtaClient(load_config(SETTINGS, env={}), httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    with pytest.raises(EtaAuthError):
        c.submit(b"{}")


def test_migration_0018_upgrades_and_downgrades(tmp_path):
    root = Path(__file__).resolve().parent.parent
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    eng = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    with eng.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    assert {"eta_outbox", "eta_pos_chain"} <= set(inspect(eng).get_table_names())
    with eng.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "0017_close_manual_alters")
    assert "eta_outbox" not in inspect(eng).get_table_names()
    with eng.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    assert "eta_outbox" in inspect(eng).get_table_names()


def test_reissue_conflict_messages_have_an_arabic_translation():
    from app.core.i18n import translate_detail
    for msg in ("Only the owner can do this.", "only an invalid receipt can be re-issued", "re-issue of return receipts is not supported yet"):
        assert translate_detail(msg) != msg

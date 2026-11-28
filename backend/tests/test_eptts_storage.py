"""EPTTS storage: local pack check, serial per sold pack, event outbox, sync age, migration 0019."""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_eptts_"))
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(TMP / 'e.db').as_posix()}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, inspect  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, EpttsEvent, Medicine, Sale, SaleItem, User  # noqa: E402
from app.modules.eptts import service  # noqa: E402
from app.modules.eptts.gs1 import Gs1Error, parse  # noqa: E402

GTIN = "06212345678903"
SCAN = f"(01){GTIN}(21)SER1(17)301231(10)B1"
NOW = datetime(2026, 11, 28, 12, 0, 0)


@pytest.fixture()
def db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    s = SessionLocal()
    s.add(Branch(id=1, code="MAIN", name_en="Main", name_ar="الرئيسي"))
    s.add(User(id=1, username="u", full_name_en="U", full_name_ar="U", password_hash="x", role="admin", branch_id=1))
    s.add(Medicine(id=1, name_en="Panadol", name_ar="بنادول", barcode="6212345678903"))
    sale = Sale(id=1, invoice_number="INV-1", branch_id=1, cashier_id=1, subtotal=10, discount_amount=0, tax_amount=0,
                total_amount=10, amount_paid=10, payment_method="cash", status="completed")
    s.add(sale)
    s.flush()
    s.add(SaleItem(id=1, sale_id=1, medicine_id=1, medicine_name_en="Panadol", quantity=1, unit="box", unit_price=10, line_total=10))
    s.commit()
    yield s
    s.close()


def test_check_unknown_then_ok_then_already_dispensed(db):
    r = service.check_scan(db, SCAN, today=date(2026, 11, 28))
    assert r["ok"] and r["verified_by"] == "local" and r["medicine_id"] == 1
    service.record_packs(db, 1, [{"scan": SCAN, "sale_item_id": 1}], NOW)
    r = service.check_scan(db, SCAN, today=date(2026, 11, 28))
    assert not r["ok"] and r["reason"] == "already_dispensed"


def test_check_reasons(db):
    assert service.check_scan(db, "garbage")["reason"] == "unreadable"
    assert service.check_scan(db, SCAN, today=date(2031, 1, 1))["reason"] == "expired"
    other = f"(01)06212345678910(21)S(17)301231(10)B"
    r = service.check_scan(db, other, today=date(2026, 11, 28))
    assert r["reason"] in ("unknown_gtin", "unreadable")


def test_strips_can_be_sold_from_one_pack_until_whole_sale(db):
    service.record_packs(db, 1, [{"scan": SCAN, "sale_item_id": 1, "units": 3}], NOW)
    st = service.check_scan(db, SCAN, today=date(2026, 11, 28))
    assert st["ok"] and st["state"]["units_sold"] == 3
    service.record_packs(db, 1, [{"scan": SCAN, "units": 3}], NOW)
    assert service.pack_state(db, parse(SCAN))["units_sold"] == 6


def test_double_sale_of_whole_pack_rejected_and_rolled_back(db):
    service.record_packs(db, 1, [{"scan": SCAN}], NOW)
    with pytest.raises(ValueError):
        service.record_packs(db, 1, [{"scan": f"(01){GTIN}(21)SER2(17)301231(10)B1"}, {"scan": SCAN}], NOW)
    db.rollback()
    assert db.query(EpttsEvent).count() == 1


def test_bad_scan_raises(db):
    with pytest.raises(Gs1Error):
        service.record_packs(db, 1, [{"scan": "nope"}], NOW)


def test_return_queues_event_and_frees_pack(db):
    service.record_packs(db, 1, [{"scan": SCAN}], NOW)
    assert service.record_return(db, 1, NOW) == 1
    assert [e.event_type for e in db.query(EpttsEvent).order_by(EpttsEvent.id)] == ["dispense", "return"]
    assert service.check_scan(db, SCAN, today=date(2026, 11, 28))["ok"]


def test_sync_age_levels_and_export(db):
    assert service.sync_status(db, now=NOW)["level"] == "ok"
    service.record_packs(db, 1, [{"scan": SCAN}], NOW)
    assert service.sync_status(db, now=NOW + timedelta(hours=23))["level"] == "ok"
    assert service.sync_status(db, now=NOW + timedelta(hours=25))["level"] == "warning"
    assert service.sync_status(db, now=NOW + timedelta(hours=41))["level"] == "critical"
    ids = [e.id for e in db.query(EpttsEvent).all()]
    assert service.mark_exported(db, ids) == 1
    assert service.sync_status(db, now=NOW + timedelta(hours=41))["pending"] == 0


def test_migration_0019(tmp_path):
    root = Path(__file__).resolve().parent.parent
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    eng = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    with eng.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    assert {"sale_item_serials", "eptts_events"} <= set(inspect(eng).get_table_names())
    with eng.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "0018_eta_outbox")
    assert "eptts_events" not in inspect(eng).get_table_names()


def test_api_check_record_status(db):
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    from app.core.database import get_db
    from app.core.errors import register_error_handlers
    from app.core.security import branch_scope, hash_password
    from app.modules.auth.api import auth_api
    from app.modules.eptts.api import eptts_api

    u = db.get(User, 1)
    u.username, u.password_hash, u.is_active = "admin", hash_password("admin123"), True
    db.commit()
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(auth_api.router)
    app.include_router(eptts_api.router, dependencies=[Depends(branch_scope)])
    c = TestClient(app)
    tok = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()
    h = {"Authorization": f"Bearer {tok['access_token']}"}
    assert c.post("/api/eptts/check", json={"scan": "zzz"}, headers=h).json()["reason"] == "unreadable"
    assert c.post("/api/eptts/sales/1/packs", json={"packs": [{"scan": SCAN, "sale_item_id": 1}]}, headers=h).json() == {"recorded": 1}
    assert c.post("/api/eptts/sales/1/packs", json={"packs": [{"scan": SCAN}]}, headers=h).status_code == 422
    assert c.get("/api/eptts/status", headers=h).json()["pending"] == 1
    ev = c.get("/api/eptts/events", headers=h).json()["items"]
    assert len(ev) == 1 and ev[0]["type"] == "dispense"
    assert c.post("/api/eptts/events/exported", json={"event_ids": [ev[0]["id"]]}, headers=h).json() == {"marked": 1}
    assert c.get("/api/eptts/status", headers=h).json()["pending"] == 0
    assert c.post("/api/eptts/check", json={"scan": SCAN}).status_code in (401, 403)

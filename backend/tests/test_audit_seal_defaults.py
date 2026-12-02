import os
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="pharmacore_seal_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(_TMP / 'seal.db').as_posix()}"

import app.models  # noqa: E402,F401
from app.core.audit_integrity import verify_audit_chain  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import AuditChainState, AuditLog  # noqa: E402

Base.metadata.create_all(bind=engine)


def test_bare_audit_row_verifies_and_chain_continues():
    db = SessionLocal()
    try:
        db.query(AuditLog).delete()
        db.query(AuditChainState).delete()  # a shared test database may carry a tip from other modules
        db.commit()
        db.add(AuditLog(username="admin", action="SYSTEM_INITIALIZED", entity_type="system", details="seed"))
        db.commit()
        db.add(AuditLog(username="admin", action="LOGIN", entity_type="auth", details="x", ip_address="10.0.0.5"))
        db.commit()
        res = verify_audit_chain(db)
        assert res["ok"] is True, res
        assert res["checked_rows"] == 2
    finally:
        db.close()

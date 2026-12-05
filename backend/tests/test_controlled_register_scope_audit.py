"""Register scope for an account without a branch, and the audit row when the controlled flag changes."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_controlled_register import ControlledRegisterTests as _Base  # noqa: E402
from test_purchases_hunt import SessionLocal  # noqa: E402
from app.models import AuditLog, User  # noqa: E402
from app.modules.catalog import controlled_service  # noqa: E402

_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class ControlledScopeAuditTests(_Base):
    locals().update(_INHERITED)

    def test_account_without_a_branch_sees_an_empty_register(self):
        self.controlled_med("CTL-NOBR")
        db = SessionLocal()
        try:
            nobody = User(username="nobranch-ctl", role="pharmacist", branch_id=None)
            self.assertEqual(controlled_service.register(db, nobody, None, None, None, None, 50, 0), {"total": 0, "entries": [], "unknown_unit_rows": 0, "unknown_unit_row_ids": []})
        finally:
            db.close()

    def test_changing_the_controlled_flag_is_audited_as_a_warning(self):
        med, _ = self.controlled_med("CTL-FLAG")
        r = self.call("admin", "PUT", f"/api/medicines/{med}", {"controlled_class": ""})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            row = db.query(AuditLog).filter(AuditLog.action == "CONTROLLED_CLASS_CHANGED", AuditLog.entity_id == str(med)).first()
            self.assertIsNotNone(row)
            self.assertEqual(row.severity, "warning")
            self.assertIn("narcotic -> none", row.details)
        finally:
            db.close()

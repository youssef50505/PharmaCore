"""The register hides the patient's full national ID from the inventory manager; owner and pharmacist see it."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_controlled_register import ControlledRegisterTests as _Base  # noqa: E402
from test_purchases_hunt import SessionLocal  # noqa: E402
from app.models import User  # noqa: E402
from app.modules.catalog import controlled_service  # noqa: E402

_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class ControlledRegisterIdMaskTests(_Base):
    locals().update(_INHERITED)

    def test_inventory_manager_sees_a_masked_national_id(self):
        med, sale = self.controlled_med("CTL-MASK")
        self.assertEqual(self.call("pharmacist", "POST", "/api/controlled/dispensing", self.body(sale, med)).status_code, 200)
        db = SessionLocal()
        try:
            def sale_entry(user):
                out = controlled_service.register(db, user, med, None, None, None, 50, 0)
                return [e for e in out["entries"] if e["kind"] == "sale"][0]
            manager = User(username="inv-mgr-ctl", role="inventory_manager", branch_id=self.branch_id)
            self.assertEqual(sale_entry(manager)["patient_national_id"], "**********4567")
            self.assertEqual(sale_entry(manager)["prescription_no"], "RX-1")
            pharmacist = User(username="ph-ctl", role="pharmacist", branch_id=self.branch_id)
            self.assertEqual(sale_entry(pharmacist)["patient_national_id"], "29001011234567")
        finally:
            db.close()
        api = self.call("admin", "GET", f"/api/controlled/register?medicine_id={med}").json()["entries"]
        self.assertEqual([e for e in api if e["kind"] == "sale"][0]["patient_national_id"], "29001011234567")

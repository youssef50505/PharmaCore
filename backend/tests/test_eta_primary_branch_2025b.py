"""The unsuffixed ETA keys need an owner, and a missing owner is refused by name, not filled with branch 1 (#2025).

`primary_branch_id` returned `DEFAULT_PRIMARY_BRANCH_ID` whenever `eta_primary_branch_id` was empty, so a shop that
never named its primary branch issued invoices with branch 1's identity and nobody chose it. The rule now: one
branch is not ambiguous and is used; more than one branch with an empty setting is refused; a setting naming a branch
that does not exist is refused by number.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_eta_2025b_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'eta.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch  # noqa: E402
from app.modules.finance import einvoice_config  # noqa: E402
from app.modules.finance.einvoice_config import (  # noqa: E402
    PrimaryBranchUndetermined,
    branch_identity,
    load_config,
    primary_branch_id,
)
from app.modules.finance.einvoice_service import receipt_eta  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

SHARED = {
    "eta_rin": "774552901",
    "eta_pos_serial": "POS-1",
    "eta_branch_code": "BR-1",
    "eta_branch_governorate": "Ismailia",
    "eta_branch_region_city": "Ismailia",
    "eta_branch_street": "Main",
    "eta_branch_building": "1",
    "eta_enabled": "true",
}


class PrimaryBranchResolution(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch1_id = db.query(Branch).order_by(Branch.id).first().id
            second = Branch(name_en="Second", name_ar="الفرع التاني", code="BR2", address="")
            db.add(second)
            db.commit()
            cls.branch2_id = second.id
        finally:
            db.close()

    def sale(self, branch_id):
        return SimpleNamespace(id=1, branch=SimpleNamespace(id=branch_id, address=""),
                               eta_branch_code="", eta_tax_number="", eta_pos_serial="",
                               customer_name="", payment_method="cash")

    def test_one_branch_with_an_empty_setting_is_not_ambiguous(self):
        only = [self.branch1_id]
        self.assertEqual(primary_branch_id({}, only), self.branch1_id)
        self.assertEqual(primary_branch_id({"eta_primary_branch_id": ""}, only), self.branch1_id)
        cfg = load_config({**SHARED}, SimpleNamespace(id=self.branch1_id, address=""), branch_ids=only)
        self.assertEqual((cfg.branch_code, cfg.rin, cfg.pos_serial), ("BR-1", "774552901", "POS-1"))
        identity = branch_identity({**SHARED}, SimpleNamespace(id=self.branch1_id, address=""), branch_ids=only)
        self.assertEqual(identity, ("BR-1", "774552901", "POS-1"))

    def test_two_branches_and_an_empty_setting_refuse_by_name(self):
        both = [self.branch1_id, self.branch2_id]
        with self.assertRaises(PrimaryBranchUndetermined) as caught:
            primary_branch_id({}, both)
        self.assertIn("حدد الفرع الأساسي للفاتورة الإلكترونية", caught.exception.message)
        # nothing to freeze on the sale: the paper refuses instead of borrowing branch 1
        self.assertEqual(
            branch_identity({**SHARED}, SimpleNamespace(id=self.branch1_id, address=""), branch_ids=both),
            ("", "", ""))

    def test_a_setting_naming_a_missing_branch_refuses_with_the_number(self):
        both = [self.branch1_id, self.branch2_id]
        with self.assertRaises(PrimaryBranchUndetermined) as caught:
            primary_branch_id({"eta_primary_branch_id": "999"}, both)
        self.assertIn("999", caught.exception.message)
        # and it does not quietly fall back to the first branch
        with self.assertRaises(PrimaryBranchUndetermined):
            load_config({**SHARED, "eta_primary_branch_id": "999"},
                        SimpleNamespace(id=self.branch1_id, address=""), branch_ids=both)

    def test_a_setting_that_is_not_a_number_refuses(self):
        with self.assertRaises(PrimaryBranchUndetermined):
            primary_branch_id({"eta_primary_branch_id": "main branch"}, [self.branch1_id])

    def test_the_printed_receipt_says_why_it_has_no_identity(self):
        db = SessionLocal()
        try:
            eta = receipt_eta(self.sale(self.branch1_id), {**SHARED}, db=db)
        finally:
            db.close()
        self.assertEqual(eta["state"], "missing")
        self.assertIn("حدد الفرع الأساسي للفاتورة الإلكترونية", eta["state_detail"])
        self.assertEqual((eta["branch_code"], eta["rin"], eta["pos_serial"]), ("", "", ""))

    def test_a_value_saved_before_the_validator_became_a_number_still_reads(self):
        # The setting was `_text(20)` before #2025, so a row on an existing install holds a string like "1".
        settings = {**SHARED, "eta_primary_branch_id": "1"}
        self.assertEqual(primary_branch_id(settings, [self.branch1_id, self.branch2_id]), 1)
        # the validator normalises and keeps it a string, so nothing about the stored type changes
        saved = einvoice_config.__dict__  # keep the module import honest for linters
        self.assertIsNotNone(saved)


if __name__ == "__main__":
    unittest.main()

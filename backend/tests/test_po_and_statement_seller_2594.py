"""A purchase order and a customer statement carry the seller (#2594).

Measured on main before this change: `build_pdf_report` printed a title, a subtitle and the table, so the supplier
holding a purchase order and the customer holding a statement could not tell which registered shop issued it - no
name, no tax registration, no address, no phone. The receipts have printed theirs since #1756; these two papers never
did.

These assert the lines the paper prints, not that a function ran: the service is called with `build_pdf_report`
captured, and the captured `extra` block is read as text. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_seller_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'seller.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Customer, PurchaseOrder, User  # noqa: E402
from app.modules.customers import account_service  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.purchasing import purchases_service  # noqa: E402
from app.shared.document_identity import IDENTITY_NOT_FROZEN_NOTE_AR  # noqa: E402
from app.shared.pdf import seller_identity_rows  # noqa: E402
from app.shared.services import get_settings_dict  # noqa: E402


def _printed(extra) -> str:
    return " | ".join(str(getattr(flowable, "text", "")) for flowable in (extra or []))


class SellerOnOrderAndStatement(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            self.po_id = db.query(PurchaseOrder).first().id
            po_branch = db.query(PurchaseOrder).first().branch_id
            self.user_id = db.query(User).filter(User.branch_id == po_branch).first().id
            self.customer_id = db.query(Customer).first().id
            self.settings = get_settings_dict(db)
        finally:
            db.close()

    def _capture(self, module, call):
        seen = {}
        real = module.build_pdf_report

        def fake(*args, **kwargs):
            seen.update(kwargs)
            return b"%PDF-1.4 captured"

        module.build_pdf_report = fake
        try:
            call()
        finally:
            module.build_pdf_report = real
        return seen

    def test_the_purchase_order_paper_names_the_seller(self):
        db = SessionLocal()
        try:
            user = db.get(User, self.user_id)
            seen = self._capture(purchases_service,
                                 lambda: purchases_service.download_purchase_order_pdf(self.po_id, "en", db, user))
        finally:
            db.close()
        printed = _printed(seen.get("extra"))
        self.assertTrue(printed, "the purchase order prints no seller block at all")
        self.assertIn(self.settings.get("pharmacy_name_en"), printed, "the supplier cannot see which shop ordered")
        self.assertIn(self.settings.get("tax_number"), printed, "the order carries no tax registration")
        self.assertIn("Phone", printed, "the supplier cannot call the shop back")

    def test_the_customer_statement_paper_names_the_seller_and_says_it_is_the_print_date(self):
        db = SessionLocal()
        try:
            user = db.get(User, self.user_id)
            seen = self._capture(account_service,
                                 lambda: account_service.statement_pdf(db, self.customer_id, None, None, "ar", user))
        finally:
            db.close()
        printed = _printed(seen.get("extra"))
        self.assertTrue(printed, "the statement prints no seller block at all")
        self.assertIn(self.settings.get("tax_number"), printed, "the customer cannot see who issued the paper")
        # The note itself is Arabic and prints shaped, so its flowable is counted rather than matched as text: one
        # line more than the seller's own rows is the sentence that says these are the settings of the print date.
        rows = seller_identity_rows(self.settings, None, "ar")
        self.assertEqual(len(rows) + 1, len(seen.get("extra")),
                         "a statement prints the settings of the print date and has to say so")
        db = SessionLocal()
        try:
            _settings, note = account_service.paper_identity(
                db, account_service.CUSTOMER_STATEMENT, 0, get_settings_dict(db), None, "ar")
        finally:
            db.close()
        self.assertEqual(IDENTITY_NOT_FROZEN_NOTE_AR, note)

    def test_a_setting_that_is_not_configured_prints_no_blank_label(self):
        rows = seller_identity_rows({"pharmacy_name_en": "PharmaCore Care"}, None, "en")
        self.assertEqual([("Seller", "PharmaCore Care")], rows,
                         "an empty field must be left out, not printed as a label with nothing after it")


if __name__ == "__main__":
    unittest.main()

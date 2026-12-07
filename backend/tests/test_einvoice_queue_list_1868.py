"""The e-invoice queue is per branch (#1868): a pharmacist does not read another branch's receipts.

`GET /api/einvoice/queue` was the one route in the app no test built a URL for. It is a tax list: every row is a
receipt the shop owes the authority, with its error text and its total. Served across branches it puts another
branch's receipts, and the reasons they were rejected, in front of whoever opens the page.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_finance_deny_audit as _fd  # noqa: E402
from test_finance_deny_audit import SessionLocal  # noqa: E402
from app.models import EtaOutbox  # noqa: E402

_Base = _fd.FinanceDenyAuditTests
_INHERITED = {name: None for name in dir(_Base) if name.startswith("test_")}


class EinvoiceQueueListTests(_Base):
    locals().update(_INHERITED)

    def _outbox(self, branch_id, status, receipt):
        db = SessionLocal()
        try:
            row = EtaOutbox(branch_id=branch_id, doc_kind="sale", receipt_number=receipt, status=status,
                            total_amount=100.0, payload="{}")
            db.add(row)
            db.commit()
            return row.id
        finally:
            db.close()

    def _ids(self, headers, query=""):
        r = self.c.get(f"/api/einvoice/queue{query}", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        return [item["id"] for item in r.json()["items"]]

    def test_the_owner_sees_every_branch_and_can_filter_by_status(self):
        mine = self._outbox(self.main_branch, "queued", "RCP-OWNER-1")
        theirs = self._outbox(self.staff_branch, "invalid", "RCP-OWNER-2")
        seen = self._ids(self.admin)
        self.assertIn(mine, seen)
        self.assertIn(theirs, seen)
        invalid = self._ids(self.admin, "?status=invalid")
        self.assertIn(theirs, invalid)
        self.assertNotIn(mine, invalid, "the status filter let a queued receipt through")

    def test_a_pharmacist_reads_their_branch_and_only_their_branch(self):
        theirs = self._outbox(self.staff_branch, "queued", "RCP-STAFF-1")
        mine = self._outbox(self.main_branch, "queued", "RCP-STAFF-2")
        seen = self._ids(self.staff)
        self.assertIn(theirs, seen)
        self.assertNotIn(mine, seen, "another branch's receipts are not this pharmacist's to read")

    def test_asking_for_another_branch_is_refused(self):
        r = self.c.get(f"/api/einvoice/queue?branch_id={self.main_branch}", headers=self.staff)
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json().get("code"), "branch_forbidden", r.json())


del _Base  # the class above keeps it as its base; removing the name stops pytest collecting the base twice

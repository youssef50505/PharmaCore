"""Every POST route is classified: it either carries the Idempotency-Key or it is declared as moving nothing.

The previous guard compared two hand-written lists (`COVERED` vs `MONEY_PATHS`) and could not fail when a money
route was added and forgotten (#2373). This one reads the app's own route table, so a new POST route fails here
until someone says which kind it is, and a line in MONEY_PATHS with no route behind it fails too.

`MOVES_NOTHING` is the decision, not a copy of anything: a route added to it is a statement that a duplicate send
writes no money, no stock and no document those are read from.
"""
import re
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.idempotency import PATHS, MONEY_PATHS  # noqa: E402
from app.main import app  # noqa: E402


def _walk(routes, prefix=""):
    out = []
    for r in routes:
        if type(r).__name__ == "_IncludedRouter":
            ctx = getattr(r, "include_context", None)
            out += _walk(r.original_router.routes, prefix + (getattr(ctx, "prefix", "") or ""))
            continue
        path = getattr(r, "path", None)
        if path is None:
            continue
        for method in (getattr(r, "methods", None) or []):
            out.append((method, prefix + path))
    return out


def post_routes():
    """Every POST route as a URL a client would send: {po_id} becomes 1."""
    return sorted({re.sub(r"\{[^}]+\}", "1", p) for m, p in _walk(app.routes) if m == "POST"})


# POSTs that create no money, no stock and no document a figure is read from. Each line is a decision.
MOVES_NOTHING = {
    "/api/admin/reset-demo-data": "operator reset of the demo data: a second send resets to the same seed",
    "/api/attendance/toggle": "flips today's attendance row; a repeat flips it back, which is why the screen re-reads it first",
    "/api/auth/change-password": "sets the caller's own password; the second send needs the new password as the current one and is refused",
    "/api/auth/login": "pre-auth: it is how a caller gets a token, and a repeat issues another token for the same user",
    "/api/auth/logout": "closes the caller's own session; a repeat finds it closed",
    "/api/auth/switch": "issues a token for the same user's other branch; nothing moves",
    "/api/branches": "creates a branch record; no figure on it",
    "/api/catalog/import/1/preview": "reads the file and reports what it would change; writes nothing",
    "/api/clinical/acknowledge": "records that the pharmacist read a clinical warning; a repeat writes the same acknowledgement",
    "/api/clinical/check": "answers a clinical question; writes nothing",
    "/api/contacts/import/1/apply": "creates contacts; no money and no stock on them",
    "/api/contacts/import/1/preview": "reads the file and reports what it would change; writes nothing",
    "/api/contacts/import/runs/1/undo": "reverses an import run; a second undo finds the run already reversed",
    "/api/customers": "creates a customer card; the card carries no balance until money is recorded against it",
    "/api/customers/1/policies": "attaches an insurance policy to a card; the money moves when a sale or a settlement uses it, and both are covered",
    "/api/customers/merge": "moves one card's balance onto another; a second merge finds nothing left to merge and writes nothing",
    "/api/customers/merge/preview": "shows what a merge would do; writes nothing",
    "/api/diagnostics/inbox": "writes a diagnostic note; a repeat appends the same note",
    "/api/drivers": "creates a driver record; no figure on it",
    "/api/drivers/sync": "pulls the driver list from the same source; the same list lands twice as one list",
    "/api/einvoice/queue/1/reissue": "re-issues a document; a document already issued refuses the second attempt",
    "/api/einvoice/run-now": "drains the outbox; each pending invoice is keyed by its sale, so a second run re-attempts rather than duplicates",
    "/api/eptts/check": "answers whether a sale can be reported; writes nothing",
    "/api/eptts/events/exported": "marks reported events as exported; a repeat marks the same events",
    "/api/eptts/sales/1/packs": "records the pack counts a sale is reported with; a repeat writes the same counts",
    "/api/held-invoices": "parks a cart; the cart is not a document until it is sold, and the sale is covered",
    "/api/held-invoices/1/discard": "drops a parked cart; a repeat finds it gone",
    "/api/held-invoices/1/resume": "hands a parked cart back to the till; nothing is written to money or stock",
    "/api/insurance/companies": "creates an insurer record; the settlements against it are covered",
    "/api/leaves": "records a leave request; no money moves until payroll runs, which is covered",
    "/api/ledger/periods/1/close": "closes a month in the books; a repeat finds it closed and refuses",
    "/api/ledger/periods/1/reopen": "reopens a closed month; a repeat finds it open",
    "/api/license/activate": "activates this installation's licence; a repeat returns the same activation",
    "/api/medicines": "creates a catalogue entry with no stock and no price movement",
    "/api/medicines/1/barcode-review": "records the pharmacist's answer about a barcode; a repeat writes the same answer",
    "/api/monitoring/client-event": "records a client error; a repeat records it again but moves nothing",
    "/api/notifications/read-all": "marks notifications read; the same rows end up read",
    "/api/notifications/scan": "scans for the conditions notifications are made from; a repeat finds the same ones",
    "/api/notifications/1/read": "marks one notification read; a repeat leaves it read",
    "/api/payroll/lock": "locks a payroll month; a repeat finds it locked",
    "/api/payroll/unlock": "unlocks a payroll month; a repeat finds it open",
    "/api/recalls": "opens a recall; the stock movement it causes goes through the covered adjustment path",
    "/api/recalls/1/close": "closes a recall; a repeat finds it closed",
    "/api/registers": "creates a drawer record; no figure on it until a shift opens, which is covered",
    "/api/rota": "writes a rota entry; no money until payroll runs, which is covered",
    "/api/rota/copy": "copies a week of the rota; the same copy lands on the same days",
    "/api/rota/sync-weekly-off": "writes the weekly day off into the rota; the same rows end up written",
    "/api/sales/1/delivery/assign": "a delivery state change; the state is the guard and a repeat refuses",
    "/api/sales/1/delivery/cancel": "a delivery state change; the state is the guard and a repeat refuses",
    "/api/sales/1/delivery/deliver": "a delivery state change; the state is the guard and a repeat refuses (the cash handover, remit, is covered)",
    "/api/sales/1/delivery/fail": "a delivery state change; the state is the guard and a repeat refuses",
    "/api/sales/1/delivery/start": "a delivery state change; the state is the guard and a repeat refuses",
    "/api/sales/1/receipt-print": "records that a copy of the receipt was printed; printing twice prints twice and moves nothing",
    "/api/sales/1/return-preview": "answers what a return would be worth; writes nothing",
    "/api/security/backup": "writes a backup file of the database; a second run writes a second file and restores nothing",
    "/api/security/restore/1": "operator restore of the whole database: a repeat restores the same file onto the same state",
    "/api/security/restore/1/dry-run": "checks a restore file without applying it; writes nothing",
    "/api/sessions/heartbeat": "stamps the session's last activity; a repeat stamps it again",
    "/api/sessions/lock": "locks the caller's own session; a repeat finds it locked",
    "/api/sessions/unlock": "unlocks a session with the caller's own credentials; a repeat finds it open",
    "/api/sessions/1/correct": "changes the recorded times of a session; a repeat writes the same times, and the money it feeds (payroll) is covered",
    "/api/setup/bootstrap": "the first-run setup; a second call finds the pharmacy already set up and refuses",
    "/api/setup/restore-upload": "uploads a restore file; the restore itself is the covered operator action",
    "/api/setup/restore/1": "first-run restore: the same file onto the same empty installation",
    "/api/shortages": "records a shortage note; no money and no stock movement on it",
    "/api/suppliers": "creates a supplier record; the payments against it are covered",
    "/api/suppliers/1/deactivate": "a state change; a repeat finds the supplier inactive",
    "/api/suppliers/1/reactivate": "a state change; a repeat finds the supplier active",
    "/api/transfers/1/cancel": "a transfer state change; the state is the guard and a repeat refuses (ship and receive are covered)",
    "/api/users": "creates a staff account; no figure on it",
}


class EveryPostRouteIsClassified(unittest.TestCase):
    def test_no_route_is_left_unclassified(self):
        """A money route added without a line in MONEY_PATHS, or a new route nobody classified, lands here."""
        unclassified = [p for p in post_routes() if not PATHS.match(p) and p not in MOVES_NOTHING]
        self.assertEqual(unclassified, [],
                         "classify each: money/stock -> MONEY_PATHS, otherwise -> MOVES_NOTHING")

    def test_every_money_pattern_has_a_route(self):
        """A line in MONEY_PATHS with no POST route behind it claims coverage nothing has."""
        posts = post_routes()
        dead = [pat for pat in MONEY_PATHS if not any(re.match("^" + pat + "$", p) for p in posts)]
        self.assertEqual(dead, [], "these MONEY_PATHS lines match no POST route")

    def test_no_stale_allow_list_entry(self):
        """A route renamed or deleted leaves its allowance behind, ready to excuse the next route of that name."""
        posts = set(post_routes())
        stale = sorted(set(MOVES_NOTHING) - posts)
        self.assertEqual(stale, [], "these MOVES_NOTHING entries match no POST route")

    def test_the_allow_list_is_not_a_blanket(self):
        """The list may not swallow a route that carries a figure."""
        for path in ("/api/sales", "/api/returns", "/api/customers/1/payments", "/api/transfers/ship"):
            self.assertFalse(path in MOVES_NOTHING, f"{path} moves money and cannot be excused")
            self.assertTrue(PATHS.match(path), f"{path} must be covered by MONEY_PATHS")


if __name__ == "__main__":
    unittest.main()

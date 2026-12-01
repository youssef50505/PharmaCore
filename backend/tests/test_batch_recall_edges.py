"""Batch recall edge cases on the Lot Recalls endpoints: preemptive recalls of a lot not yet in stock,
input validation, close-action validation, snapshot semantics of units_quarantined, branch-scoped
visibility in the detail view, and list filtering/pagination. Isolated temporary SQLite database."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_batch_recall as _base  # noqa: E402

_Base = _base.BatchRecallTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class BatchRecallEdgeTests(_Base):
    locals().update(_INHERITED)

    def test_open_recall_for_a_lot_not_in_stock_quarantines_nothing_but_blocks_receiving(self):
        med, ids, br, sup = self.lot("RE1", lot="REAL-LOT")
        r = self.call("admin", "POST", "/api/recalls",
                      {"medicine_id": med, "batch_number": "GHOST-LOT", "reason": "authority notice"})
        self.assertEqual((r.status_code, r.json()["units_quarantined"]), (200, 0), r.text)
        # the real lot is untouched
        self.assertEqual([self.status(i) for i in ids], [("active", 6), ("active", 4)])
        # the empty recall still gates receiving that lot
        po = self.call("admin", "POST", "/api/purchases",
                       {"supplier_id": sup, "branch_id": br[0],
                        "items": [{"medicine_id": med, "quantity_ordered": 5, "unit_cost": 3}]}).json()
        item = next(p for p in self.call("admin", "GET", "/api/purchases?limit=200").json()
                    if p["id"] == po["id"])["items"][0]
        rec = self.call("admin", "POST", f"/api/purchases/{po['id']}/receive",
                        {"items": [{"item_id": item["id"], "quantity_received": 5,
                                    "batch_number": "ghost-lot", "expiry_date": _base.EXPIRY}]})
        self.assertEqual((rec.status_code, rec.json()["code"]), (400, "batch_recalled"), rec.text)

    def test_create_recall_validates_medicine_and_batch_number(self):
        med, _, _, _ = self.lot("RE2")
        r = self.call("admin", "POST", "/api/recalls",
                      {"medicine_id": 999999, "batch_number": "L1", "reason": "x"})
        self.assertEqual((r.status_code, r.json()["code"]), (404, "medicine_not_found"), r.text)
        r = self.call("admin", "POST", "/api/recalls",
                      {"medicine_id": med, "batch_number": "   ", "reason": "x"})
        self.assertEqual((r.status_code, r.json()["code"]), (400, "batch_number_required"), r.text)
        r = self.call("admin", "POST", "/api/recalls",
                      {"medicine_id": med, "batch_number": "", "reason": "x"})
        self.assertEqual(r.status_code, 422, r.text)

    def test_close_recall_validates_id_and_action(self):
        r = self.call("admin", "POST", "/api/recalls/999999/close", {"action": "release"})
        self.assertEqual((r.status_code, r.json()["code"]), (404, "recall_not_found"), r.text)
        med, _, _, _ = self.lot("RE3")
        rid = self.open_recall(med, lot="LOT-A").json()["id"]
        self.assertEqual(self.call("admin", "POST", f"/api/recalls/{rid}/close",
                                   {"action": "destroy"}).status_code, 422)
        self.assertEqual(self.call("admin", "POST", f"/api/recalls/{rid}/close", {}).status_code, 422)
        # the recall is still open after the rejected closes
        self.assertEqual(self.call("admin", "GET", f"/api/recalls/{rid}").json()["status"], "open")

    def test_units_quarantined_is_a_snapshot_while_detail_tracks_quantity_now(self):
        med, ids, br, sup = self.lot("RE4", qtys=(6, 4))
        rid = self.open_recall(med).json()["id"]
        r = self.call("admin", "POST", f"/api/suppliers/{sup}/returns",
                      {"batch_id": ids[0], "quantity": 6, "reason": "recall"})
        self.assertEqual(r.status_code, 200, r.text)
        # the list number stays the at-recall snapshot...
        row = next(x for x in self.call("admin", "GET", "/api/recalls?status=open").json() if x["id"] == rid)
        self.assertEqual(row["units_quarantined"], 10)
        # ...while the detail shows what is still on the shelf
        d = self.call("admin", "GET", f"/api/recalls/{rid}").json()
        got = {b["batch_id"]: (b["quantity_at_recall"], b["quantity_now"], b["batch_status"]) for b in d["batches"]}
        self.assertEqual(got[ids[0]], (6, 0, "returned"))
        self.assertEqual(got[ids[1]], (4, 4, "recalled"))

    def test_branch_scoped_user_sees_only_own_branch_batches_in_detail(self):
        med, ids, br, sup = self.lot("RE5", qtys=(6, 4))
        rid = self.open_recall(med).json()["id"]
        login = self.c.post("/api/auth/login", json={"username": "inventory", "password": "inv123"})
        self.assertEqual(login.status_code, 200, login.text)
        h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        d = self.c.get(f"/api/recalls/{rid}", headers=h)
        self.assertEqual(d.status_code, 200, d.text)
        body = d.json()
        # the seeded inventory account belongs to the second branch: only that row comes back
        self.assertEqual([b["branch_id"] for b in body["batches"]], [br[1]])
        self.assertEqual(body["batches"][0]["quantity_now"], 4)

    def test_list_filters_by_status_and_paginates(self):
        med, _, _, _ = self.lot("RE6")
        rid_open = self.open_recall(med, lot="LOT-A").json()["id"]
        med2, _, _, _ = self.lot("RE6b")
        rid_closed = self.open_recall(med2, lot="LOT-A").json()["id"]
        c = self.call("admin", "POST", f"/api/recalls/{rid_closed}/close", {"action": "keep"})
        self.assertEqual(c.status_code, 200, c.text)
        open_rows = self.call("admin", "GET", "/api/recalls?status=open&limit=200").json()
        closed_rows = self.call("admin", "GET", "/api/recalls?status=closed&limit=200").json()
        self.assertIn(rid_open, [x["id"] for x in open_rows])
        self.assertNotIn(rid_closed, [x["id"] for x in open_rows])
        self.assertIn(rid_closed, [x["id"] for x in closed_rows])
        closed_detail = self.call("admin", "GET", f"/api/recalls/{rid_closed}").json()
        self.assertEqual(closed_detail["close_action"], "keep")
        self.assertIsNotNone(closed_detail["closed_at"])
        self.assertEqual(self.call("admin", "GET", "/api/recalls?status=bogus").status_code, 422)
        page = self.call("admin", "GET", "/api/recalls?limit=1&offset=0").json()
        self.assertEqual(len(page), 1)
        page2 = self.call("admin", "GET", "/api/recalls?limit=1&offset=1").json()
        self.assertEqual(len(page2), 1)
        self.assertNotEqual(page[0]["id"], page2[0]["id"])

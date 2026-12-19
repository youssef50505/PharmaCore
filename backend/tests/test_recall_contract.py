"""Lot Recalls API contract: validation (422), domain errors (400/404), role gates, list filters and paging,
response shape, and close semantics. Isolated temporary SQLite database.
NOTE: written without a runnable environment; run before merging."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_batch_recall import BatchRecallTests as _Lot  # noqa: E402
from test_purchases_hunt import SessionLocal, MedicineBatch  # noqa: E402
from app.shared.pagination import MAX_LIMIT  # noqa: E402

_INHERITED = {n: None for n in dir(_Lot) if n.startswith("test_")}

HEAD_KEYS = {"id", "medicine_id", "medicine_name_en", "medicine_name_ar", "batch_number", "reason", "status",
             "close_action", "units_quarantined", "units_held_now", "loose_quarantined", "loose_held_now",
             "created_at", "closed_at"}


class RecallContractTests(_Lot):
    locals().update(_INHERITED)

    def post_recall(self, body, role="admin"):
        return self.call(role, "POST", "/api/recalls", body)

    def test_create_validation_returns_422(self):
        med, _, _, _ = self.lot("RK1")
        for body in (
            {"batch_number": "X"},                                   # medicine_id missing
            {"medicine_id": med},                                    # batch_number missing
            {"medicine_id": med, "batch_number": ""},                # too short
            {"medicine_id": med, "batch_number": "L" * 81},          # too long
            {"medicine_id": med, "batch_number": "X", "reason": "r" * 256},
            {"medicine_id": "abc", "batch_number": "X"},
        ):
            r = self.post_recall(body)
            self.assertEqual(r.status_code, 422, (body, r.text))

    def test_create_domain_errors(self):
        med, _, _, _ = self.lot("RK2")
        r = self.post_recall({"medicine_id": 99999999, "batch_number": "X"})
        self.assertEqual((r.status_code, r.json()["code"]), (404, "medicine_not_found"))
        r = self.post_recall({"medicine_id": med, "batch_number": "   "})
        self.assertIn(r.status_code, (400, 422), r.text)
        if r.status_code == 400:
            self.assertEqual(r.json()["code"], "batch_number_required")
        self.assertEqual(self.open_recall(med).status_code, 200)
        r = self.open_recall(med, "  lot-a ")  # same lot ignoring case; the number is trimmed
        self.assertEqual((r.status_code, r.json()["code"]), (400, "recall_already_open"))

    def test_create_response_shape_and_trimmed_fields(self):
        med, ids, _, _ = self.lot("RK3")
        r = self.post_recall({"medicine_id": med, "batch_number": "  LOT-A ", "reason": "  bad seal "})
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual(set(j), HEAD_KEYS)
        self.assertEqual((j["batch_number"], j["reason"], j["status"], j["close_action"], j["units_quarantined"]),
                         ("LOT-A", "bad seal", "open", "", 10))
        self.assertEqual(j["units_held_now"], 10)  # open recall: live units still held
        self.assertIsNotNone(j["created_at"])
        self.assertIsNone(j["closed_at"])

    def test_empty_lot_can_still_be_recalled_with_zero_units(self):
        med, _, _, _ = self.lot("RK4")
        r = self.open_recall(med, "NO-SUCH-LOT")
        self.assertEqual((r.status_code, r.json()["units_quarantined"]), (200, 0), r.text)

    def test_close_validation_and_errors(self):
        med, _, _, _ = self.lot("RK5")
        rid = self.open_recall(med).json()["id"]
        for body in ({}, {"action": "destroy"}, {"action": ""}, {"action": None}):
            r = self.call("admin", "POST", f"/api/recalls/{rid}/close", body)
            self.assertEqual(r.status_code, 422, (body, r.text))
        self.assertEqual(self.call("admin", "GET", f"/api/recalls/{rid}").json()["status"], "open")
        r = self.call("admin", "POST", "/api/recalls/99999999/close", {"action": "keep"})
        self.assertEqual((r.status_code, r.json()["code"]), (404, "recall_not_found"))
        self.assertEqual(self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "keep"}).status_code, 200)
        r = self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "keep"})
        self.assertEqual((r.status_code, r.json()["code"]), (400, "recall_already_closed"))

    def test_close_release_skips_a_batch_already_returned(self):
        med, ids, br, sup = self.lot("RK6")
        rid = self.open_recall(med).json()["id"]
        r = self.call("admin", "POST", f"/api/suppliers/{sup}/returns", {"batch_id": ids[0], "quantity": 6, "reason": "recall"})
        self.assertEqual(r.status_code, 200, r.text)
        c = self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "release"}).json()
        self.assertEqual((c["units_released"], c["status"], c["close_action"]), (4, "closed", "release"))
        self.assertEqual(self.status(ids[0]), ("returned", 0))
        self.assertEqual(self.status(ids[1]), ("active", 4))
        self.assertIsNotNone(c["closed_at"])

    def test_close_keep_leaves_batches_quarantined_and_lot_can_be_reopened_only_after_close(self):
        med, ids, _, _ = self.lot("RK7")
        rid = self.open_recall(med).json()["id"]
        self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "keep"})
        self.assertEqual([self.status(i)[0] for i in ids], ["recalled", "recalled"])
        # a closed recall no longer blocks opening a new one for the same lot
        self.assertEqual(self.open_recall(med).status_code, 200)

    def test_list_filters_paging_order_and_validation(self):
        metas = [self.lot(f"RK8{i}")[0] for i in range(3)]
        rids = [self.open_recall(m).json()["id"] for m in metas]
        self.call("admin", "POST", f"/api/recalls/{rids[0]}/close", {"action": "keep"})
        allrows = self.call("admin", "GET", "/api/recalls").json()
        got = [r["id"] for r in allrows]
        self.assertEqual(got, sorted(got, reverse=True))  # newest first
        for r in allrows:
            self.assertEqual(set(r), HEAD_KEYS)
        self.assertTrue(all(r["status"] == "open" for r in self.call("admin", "GET", "/api/recalls?status=open").json()))
        self.assertIn(rids[0], [r["id"] for r in self.call("admin", "GET", "/api/recalls?status=closed").json()])
        self.assertEqual(len(self.call("admin", "GET", "/api/recalls?limit=1").json()), 1)
        p1 = self.call("admin", "GET", "/api/recalls?limit=1&offset=0").json()[0]["id"]
        p2 = self.call("admin", "GET", "/api/recalls?limit=1&offset=1").json()[0]["id"]
        self.assertNotEqual(p1, p2)
        for q in ("status=bogus", "limit=0", f"limit={MAX_LIMIT + 1}", "offset=-1", "limit=abc"):
            self.assertEqual(self.call("admin", "GET", f"/api/recalls?{q}").status_code, 422, q)

    def test_detail_shape(self):
        med, ids, br, _ = self.lot("RK9")
        rid = self.open_recall(med).json()["id"]
        d = self.call("admin", "GET", f"/api/recalls/{rid}").json()
        self.assertEqual(set(d), HEAD_KEYS | {"batches", "sold_from_lot", "sold_from_lot_truncated", "lot_totals",
                                   "in_transit", "units_in_transit", "units_accounted_now"})
        self.assertEqual(sorted(d["batches"][0]), sorted(
            ["batch_id", "branch_id", "branch_name_en", "branch_name_ar", "quantity_at_recall", "quantity_now",
             "loose_at_recall", "loose_now", "batch_status"]))
        self.assertEqual({b["quantity_at_recall"] for b in d["batches"]}, {6, 4})
        self.assertEqual(d["sold_from_lot"], [])
        self.assertEqual(d["lot_totals"], {k: {"boxes": 0, "loose": 0, "tablets": 0}
                                           for k in ("sold", "returned", "still_out", "returned_without_invoice")})
        self.assertEqual(self.call("admin", "GET", "/api/recalls/abc").status_code, 422)

    def test_role_gates_on_every_route(self):
        med, _, _, _ = self.lot("RKA")
        rid = self.open_recall(med).json()["id"]
        routes = (("POST", "/api/recalls", {"medicine_id": med, "batch_number": "ZZ"}),
                  ("GET", "/api/recalls", None), ("GET", f"/api/recalls/{rid}", None),
                  ("POST", f"/api/recalls/{rid}/close", {"action": "keep"}))
        for role in ("cashier", "assistant"):
            for m, p, b in routes:
                self.assertEqual(self.call(role, m, p, b).status_code, 403, (role, m, p))
        for m, p, b in routes:
            self.assertEqual(self.c.request(m, p, json=b).status_code, 401, (m, p))
        self.assertEqual(self.call("pharmacist", "GET", "/api/recalls").status_code, 200)

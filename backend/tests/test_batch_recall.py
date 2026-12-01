"""Batch recall: quarantine a lot in every branch, block selling/transferring/receiving it, list who bought from it,
return it to the supplier, or release it. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, Supplier, clock, EXPIRY  # noqa: E402
from app.models import Branch, BatchRecallItem, Sale, SaleItem, User  # noqa: E402
from app.modules.inventory import recall_service  # noqa: E402
from sqlalchemy import text  # noqa: E402
from app.models.base import local_now  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class BatchRecallTests(_Base):
    locals().update(_INHERITED)

    def lot(self, tag, lot="LOT-A", qtys=(6, 4)):
        """One medicine with the same lot in each of two branches. Returns (medicine_id, [batch ids], branches, supplier_id)."""
        db = SessionLocal()
        try:
            br = [b.id for b in db.query(Branch).order_by(Branch.id).all()][:2]
            sup = Supplier(name_en="S" + tag, name_ar="مورد", is_active=True)
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet", purchase_price=3, selling_price=6, min_stock=1)
            db.add_all([sup, m])
            db.flush()
            ids = []
            for b, q in zip(br, qtys):
                mb = MedicineBatch(medicine_id=m.id, branch_id=b, supplier_id=sup.id, batch_number=lot, expiry_date=clock.today() + timedelta(days=200),
                                   quantity=q, initial_quantity=q, purchase_price=3, selling_price=6, status="active")
                db.add(mb)
                db.flush()
                ids.append(mb.id)
            db.commit()
            return m.id, ids, br, sup.id
        finally:
            db.close()

    def status(self, bid):
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, bid)
            return b.status, b.quantity
        finally:
            db.close()

    def inv_headers(self):
        login = self.c.post("/api/auth/login", json={"username": "inventory", "password": "inv123"})
        return {"Authorization": f"Bearer {login.json()['access_token']}"}

    def open_recall(self, med, lot="LOT-A", role="admin"):
        return self.call(role, "POST", "/api/recalls", {"medicine_id": med, "batch_number": lot, "reason": "supplier notice"})

    def test_open_quarantines_all_branches_keeps_units_and_blocks_use(self):
        med, ids, br, sup = self.lot("RC1")
        r = self.open_recall(med, "lot-a")  # lot numbers match ignoring case
        self.assertEqual((r.status_code, r.json()["units_quarantined"]), (200, 10), r.text)
        self.assertEqual([self.status(i) for i in ids], [("recalled", 6), ("recalled", 4)])
        t = self.call("admin", "POST", "/api/transfers/ship", {"from_branch_id": br[0], "to_branch_id": br[1], "medicine_id": med, "quantity": 1})
        self.assertEqual(t.json()["code"], "stock_insufficient")  # a recalled lot cannot be shipped
        self.assertEqual(self.open_recall(med).json()["code"], "recall_already_open")

    def test_receiving_a_recalled_lot_is_refused(self):
        med, ids, br, sup = self.lot("RC2")
        self.open_recall(med)
        po = self.call("admin", "POST", "/api/purchases", {"supplier_id": sup, "branch_id": br[0], "items": [{"medicine_id": med, "quantity_ordered": 5, "unit_cost": 3}]}).json()
        item = next(p for p in self.call("admin", "GET", "/api/purchases?limit=200").json() if p["id"] == po["id"])["items"][0]
        rec = self.call("admin", "POST", f"/api/purchases/{po['id']}/receive", {"items": [{"item_id": item["id"], "quantity_received": 5, "batch_number": "LOT-A", "expiry_date": EXPIRY}]})
        self.assertEqual((rec.status_code, rec.json()["code"]), (400, "batch_recalled"))
        ok = self.call("admin", "POST", f"/api/purchases/{po['id']}/receive", {"items": [{"item_id": item["id"], "quantity_received": 5, "batch_number": "LOT-B", "expiry_date": EXPIRY}]})
        self.assertEqual(ok.status_code, 200, ok.text)

    def test_detail_lists_batches_and_sales_and_hides_contacts_from_inventory_manager(self):
        med, ids, br, sup = self.lot("RC3")
        db = SessionLocal()
        try:
            cashier = db.query(User).first().id
            s = Sale(invoice_number="RC3-INV", branch_id=br[0], cashier_id=cashier, subtotal=12, total_amount=12, status="completed", customer_name="Mona", customer_phone="01012345678")
            db.add(s)
            db.flush()
            db.add(SaleItem(sale_id=s.id, medicine_id=med, batch_id=ids[0], medicine_name_en="RC3", batch_number="LOT-A", quantity=2, unit="box", unit_price=6, line_total=12))
            db.commit()
        finally:
            db.close()
        rid = self.open_recall(med).json()["id"]
        d = self.call("admin", "GET", f"/api/recalls/{rid}").json()
        self.assertEqual([(b["quantity_now"], b["batch_status"]) for b in d["batches"]], [(6, "recalled"), (4, "recalled")])
        self.assertEqual([(x["invoice_number"], x["quantity"], x["customer_phone"]) for x in d["sold_from_lot"]], [("RC3-INV", 2, "01012345678")])
        login = self.c.post("/api/auth/login", json={"username": "inventory", "password": "inv123"})
        inv = {"Authorization": f"Bearer {login.json()['access_token']}"}
        d2 = self.c.get(f"/api/recalls/{rid}", headers=inv)
        self.assertEqual(d2.status_code, 200, d2.text)
        self.assertTrue(all(x["customer_phone"] == "" and x["customer_name"] == "" for x in d2.json()["sold_from_lot"]))

    def test_list_sums_units_in_sql_and_matches_detail(self):
        med, ids, br, sup = self.lot("RC10")
        rid = self.open_recall(med).json()["id"]
        rows = self.call("admin", "GET", "/api/recalls").json()
        mine = [x for x in rows if x["id"] == rid]
        self.assertEqual([x["units_quarantined"] for x in mine], [10])
        self.assertEqual(self.call("admin", "GET", f"/api/recalls/{rid}").json()["units_quarantined"], 10)
        self.assertEqual([x["id"] for x in self.call("admin", "GET", "/api/recalls?status=closed").json()], [x["id"] for x in rows if x["status"] == "closed"])

    def test_recall_without_batches_lists_zero_units(self):
        db = SessionLocal()
        try:
            m = Medicine(name_en="RC11", name_ar="دواء", barcode="RC11", category="x", dosage_form="Tablet", purchase_price=3, selling_price=6, min_stock=1)
            db.add(m)
            db.commit()
            med = m.id
        finally:
            db.close()
        rid = self.open_recall(med, "NO-STOCK").json()["id"]
        self.assertEqual([x["units_quarantined"] for x in self.call("admin", "GET", "/api/recalls").json() if x["id"] == rid], [0])

    def test_branch_scoped_user_is_not_crowded_out_by_other_branches_sales(self):
        """The cap applies after the branch filter: newer sales in another branch must not hide this branch's sale."""
        med, ids, br, sup = self.lot("RC12")
        db = SessionLocal()
        try:
            inv = db.query(User).filter(User.username == "inventory").first()
            own = inv.branch_id
            other = next(b for b in br if b != own) if own in br else br[0]
            if own is None:
                self.skipTest("inventory user has no branch in this fixture")
            cashier = db.query(User).first().id
            for n, (branch, ts) in enumerate([(own, -5), (other, -1), (other, 0), (other, 1)]):
                s = Sale(invoice_number=f"RC12-{n}", branch_id=branch, cashier_id=cashier, subtotal=6, total_amount=6, status="completed",
                         created_at=local_now() + timedelta(days=ts))
                db.add(s)
                db.flush()
                db.add(SaleItem(sale_id=s.id, medicine_id=med, batch_id=ids[0], medicine_name_en="RC12", batch_number="Lot-A", quantity=1, unit="box", unit_price=6, line_total=6))
            db.commit()
        finally:
            db.close()
        rid = self.open_recall(med).json()["id"]
        old = recall_service.SOLD_LIMIT
        recall_service.SOLD_LIMIT = 2
        try:
            login = self.c.post("/api/auth/login", json={"username": "inventory", "password": "inv123"})
            h = {"Authorization": f"Bearer {login.json()['access_token']}"}
            d = self.c.get(f"/api/recalls/{rid}", headers=h).json()
            self.assertEqual([x["invoice_number"] for x in d["sold_from_lot"]], ["RC12-0"])
            admin = self.call("admin", "GET", f"/api/recalls/{rid}").json()
            self.assertEqual(len(admin["sold_from_lot"]), 2)  # the owner sees all branches, capped
        finally:
            recall_service.SOLD_LIMIT = old

    def test_branch_user_close_releases_only_their_branch_and_the_recall_stays_open(self):
        med, ids, br, sup = self.lot("RCB")
        recall_id = self.open_recall(med).json()["id"]
        self.assertEqual([self.status(i) for i in ids], [("recalled", 6), ("recalled", 4)])
        r = self.c.post(f"/api/recalls/{recall_id}/close", json={"action": "release"}, headers=self.inv_headers())
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["units_released"], r.json()["closed"]), (4, False), r.text)  # only the user's own branch
        self.assertEqual(self.status(ids[0]), ("recalled", 6))  # the other branch stays quarantined
        self.assertEqual(self.status(ids[1]), ("active", 4))
        again = self.call("admin", "POST", f"/api/recalls/{recall_id}/close", {"action": "release"})
        self.assertEqual((again.json()["units_released"], again.json()["closed"]), (6, True), again.text)
        self.assertEqual(self.status(ids[0]), ("active", 6))

    def test_branch_release_closes_the_recall_when_nothing_stays_quarantined(self):
        med, ids, br, sup = self.lot("RCD")
        recall_id = self.open_recall(med).json()["id"]
        ret = self.call("admin", "POST", f"/api/suppliers/{sup}/returns", {"batch_id": ids[0], "quantity": 6, "reason": "recall"})
        self.assertEqual(ret.status_code, 200, ret.text)  # the other branch's stock already went back to the supplier
        r = self.c.post(f"/api/recalls/{recall_id}/close", json={"action": "release"}, headers=self.inv_headers())
        self.assertEqual((r.json()["units_released"], r.json()["closed"], r.json()["status"]), (4, True, "closed"), r.text)

    def test_branch_user_keep_records_the_intent_and_the_recall_stays_open(self):
        med, ids, br, sup = self.lot("RCK")
        recall_id = self.open_recall(med).json()["id"]
        r = self.c.post(f"/api/recalls/{recall_id}/close", json={"action": "keep"}, headers=self.inv_headers())
        self.assertEqual((r.status_code, r.json()["closed"]), (200, False), r.text)
        self.assertEqual([self.status(i) for i in ids], [("recalled", 6), ("recalled", 4)])  # a branch keep moves nothing

    def test_list_reports_the_full_count_in_a_header(self):
        self.open_recall(self.lot("RCH")[0])
        r = self.call("admin", "GET", "/api/recalls?limit=1")
        self.assertEqual(r.status_code, 200, r.text)
        total = int(r.headers["x-total-count"])
        self.assertGreaterEqual(total, 1)
        self.assertEqual(len(r.json()), 1)  # the body stays a plain array of one page
        past = self.call("admin", "GET", f"/api/recalls?offset={total}")
        self.assertEqual(past.json(), [])
        self.assertEqual(int(past.headers["x-total-count"]), total)

    def test_sold_from_lot_reports_when_the_list_is_capped(self):
        med, ids, br, sup = self.lot("RCT")
        db = SessionLocal()
        try:
            cashier = db.query(User).first().id
            for n in range(2):
                sl = Sale(invoice_number=f"RCT-{n}", branch_id=br[0], cashier_id=cashier, subtotal=6, total_amount=6, status="completed")
                db.add(sl)
                db.flush()
                db.add(SaleItem(sale_id=sl.id, medicine_id=med, batch_id=ids[0], medicine_name_en="RCT", batch_number="Lot-A", quantity=1, unit="box", unit_price=6, line_total=6))
            db.commit()
        finally:
            db.close()
        rid = self.open_recall(med).json()["id"]
        old = recall_service.SOLD_LIMIT
        recall_service.SOLD_LIMIT = 1
        try:
            d = self.call("admin", "GET", f"/api/recalls/{rid}").json()
            self.assertEqual(len(d["sold_from_lot"]), 1)
            self.assertTrue(d["sold_from_lot_truncated"])  # the page can say "and more" instead of hiding them
        finally:
            recall_service.SOLD_LIMIT = old
        d = self.call("admin", "GET", f"/api/recalls/{rid}").json()
        self.assertFalse(d["sold_from_lot_truncated"])

    def test_lot_lookup_index_exists_after_migration(self):
        db = SessionLocal()
        try:
            if db.bind.dialect.name == "sqlite":
                rows = db.execute(text("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='sale_items'"))
            else:
                rows = db.execute(text("SELECT indexname FROM pg_indexes WHERE tablename='sale_items'"))
            names = {r[0] for r in rows}
        finally:
            db.close()
        self.assertIn("ix_sale_items_medicine_lower_batch", names)

    def test_open_recall_unique_index_exists_after_migration(self):
        db = SessionLocal()
        try:
            if db.bind.dialect.name == "sqlite":
                rows = db.execute(text("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='batch_recalls'"))
            else:
                rows = db.execute(text("SELECT indexname FROM pg_indexes WHERE tablename='batch_recalls'"))
            names = {r[0] for r in rows}
        finally:
            db.close()
        self.assertIn("ux_batch_recalls_open_lot", names)

    def test_recalled_batch_can_be_returned_to_the_supplier(self):
        med, ids, br, sup = self.lot("RC4")
        self.open_recall(med)
        listed = self.call("admin", "GET", f"/api/suppliers/{sup}/returnable-batches").json()
        self.assertEqual({b["batch_id"] for b in listed}, set(ids))
        r = self.call("admin", "POST", f"/api/suppliers/{sup}/returns", {"batch_id": ids[0], "quantity": 6, "reason": "recall"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.status(ids[0]), ("returned", 0))
        self.assertEqual(self.status(ids[1]), ("recalled", 4))

    def test_close_release_and_keep(self):
        med, ids, br, sup = self.lot("RC5")
        rid = self.open_recall(med).json()["id"]
        c = self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "release"})
        self.assertEqual((c.status_code, c.json()["units_released"], c.json()["status"]), (200, 10, "closed"), c.text)
        self.assertEqual([self.status(i) for i in ids], [("active", 6), ("active", 4)])
        self.assertEqual(self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "release"}).json()["code"], "recall_already_closed")
        med2, ids2, _, _ = self.lot("RC5b")
        rid2 = self.open_recall(med2).json()["id"]
        k = self.call("admin", "POST", f"/api/recalls/{rid2}/close", {"action": "keep"})
        self.assertEqual((k.json()["units_released"], k.json()["close_action"]), (0, "keep"))
        self.assertEqual([self.status(i)[0] for i in ids2], ["recalled", "recalled"])
        self.assertEqual(self.call("cashier", "POST", "/api/recalls", {"medicine_id": med, "batch_number": "X"}).status_code, 403)
        self.assertEqual(self.call("admin", "GET", "/api/recalls/999999").status_code, 404)
        self.assertEqual(len(self.call("admin", "GET", "/api/recalls?status=closed").json()) >= 2, True)

    def test_a_customer_return_does_not_release_a_recalled_lot(self):
        from app.models import Shift, ShiftMember
        med, ids, br, sup = self.lot("RC6")
        db = SessionLocal()
        try:
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        self.call("admin", "POST", "/api/shifts/open", {"branch_id": br[0], "opening_cash": 0})
        sale = self.call("admin", "POST", "/api/sales", {"branch_id": br[0], "items": [{"medicine_id": med, "quantity": 1}], "payment_method": "cash", "amount_paid": 100000})
        self.assertEqual(sale.status_code, 200, sale.text)
        self.open_recall(med)
        self.assertEqual(self.status(ids[0]), ("recalled", 5))
        r = self.call("admin", "POST", "/api/returns", {"items": [{"medicine_id": med, "quantity": 1, "batch_id": ids[0]}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.status(ids[0]), ("recalled", 6))

    def test_reopening_a_kept_lot_lists_its_quarantined_batches_and_release_frees_them(self):
        med, ids, br, sup = self.lot("RC7")
        first = self.open_recall(med).json()["id"]
        self.assertEqual(self.call("admin", "POST", f"/api/recalls/{first}/close", {"action": "keep"}).status_code, 200)
        self.assertEqual([self.status(i)[0] for i in ids], ["recalled", "recalled"])
        second = self.open_recall(med)
        self.assertEqual((second.status_code, second.json()["units_quarantined"]), (200, 10), second.text)
        c = self.call("admin", "POST", f"/api/recalls/{second.json()['id']}/close", {"action": "release"})
        self.assertEqual((c.status_code, c.json()["units_released"]), (200, 10), c.text)
        self.assertEqual([self.status(i) for i in ids], [("active", 6), ("active", 4)])

    def test_recall_with_zero_stock_and_unknown_lot_open_and_close_cleanly(self):
        med, ids, br, sup = self.lot("RC8", qtys=(0, 3))
        r = self.open_recall(med)
        self.assertEqual((r.status_code, r.json()["units_quarantined"]), (200, 3), r.text)
        none = self.open_recall(med, "NO-SUCH-LOT")
        self.assertEqual((none.status_code, none.json()["units_quarantined"]), (200, 0), none.text)
        self.assertEqual(self.call("admin", "POST", f"/api/recalls/{none.json()['id']}/close", {"action": "release"}).json()["units_released"], 0)

    def test_double_close_and_blank_lot_are_refused(self):
        med, ids, br, sup = self.lot("RC9")
        self.assertEqual(self.open_recall(med, "   ").status_code in (400, 422), True)
        rid = self.open_recall(med).json()["id"]
        self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "keep"})
        self.assertEqual(self.call("admin", "POST", f"/api/recalls/{rid}/close", {"action": "release"}).json()["code"], "recall_already_closed")
        self.assertEqual([self.status(i)[0] for i in ids], ["recalled", "recalled"])

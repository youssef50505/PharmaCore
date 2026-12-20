"""The sales waiting for the e-invoice setup, named instead of only counted.

`/api/einvoice/queue` lists `EtaOutbox` rows, and a row is written only once a receipt is built - which cannot
happen before the setup. So the queue reads empty exactly while every sale is waiting, and the status screen
counted them on `Sale.eta_status` with nothing able to name them. This endpoint names them, read-only and paged.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_eta_pending_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'eta_pending.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Sale  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class PendingConfigSales(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.cashier = login(cls.c, "cashier", "cash123")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def page(self, **params):
        r = self.c.get("/api/einvoice/pending-config", headers=self.admin, params=params)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def status_pending(self):
        s = self.c.get("/api/einvoice/status", headers=self.admin).json()
        return s["counts"]["pending_config"]

    def test_the_list_total_is_the_number_the_status_screen_shows(self):
        """The banner says "60 waiting" and the list has to hold those same 60, or one of them is lying."""
        body = self.page(page_size=100)
        self.assertEqual(body["total"], self.status_pending())
        self.assertGreater(body["total"], 0)
        self.assertEqual(len(body["items"]), body["total"])

    def test_a_row_says_which_sale_so_the_pharmacist_can_find_it(self):
        body = self.page(page_size=5)
        row = body["items"][0]
        self.assertEqual(set(row), {"sale_id", "invoice_number", "sale_date", "total_amount"})
        self.assertTrue(row["invoice_number"], "a row without the invoice number cannot be found in the sales screen")
        self.assertRegex(row["sale_date"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertGreater(row["total_amount"], 0)
        db = SessionLocal()
        try:
            sale = db.query(Sale).filter(Sale.id == row["sale_id"]).first()
            self.assertIsNotNone(sale)
            self.assertEqual(sale.invoice_number, row["invoice_number"])
            self.assertAlmostEqual(float(sale.total_amount), row["total_amount"], places=2)
        finally:
            db.close()

    def test_paging_walks_the_whole_list_without_repeating_a_row(self):
        total = self.page(page_size=1)["total"]
        seen, page, pages = set(), 1, 0
        while True:
            body = self.page(page=page, page_size=10)
            pages += 1
            for row in body["items"]:
                self.assertNotIn(row["sale_id"], seen, "a sale came back on two pages")
                seen.add(row["sale_id"])
            if len(seen) >= total or not body["items"]:
                break
            page += 1
        self.assertEqual(len(seen), total)
        self.assertEqual(pages, (total + 9) // 10)
        # a page past the end is empty, not an error, and the total stays the same
        beyond = self.page(page=pages + 5, page_size=10)
        self.assertEqual(beyond["items"], [])
        self.assertEqual(beyond["total"], total)

    def test_a_sale_that_already_has_a_receipt_is_not_waiting(self):
        before = self.page(page_size=1)
        target = before["items"][0]["sale_id"]
        db = SessionLocal()
        try:
            db.query(Sale).filter(Sale.id == target).update({Sale.eta_status: "valid"})
            db.commit()
        finally:
            db.close()
        after = self.page(page_size=100)
        self.assertEqual(after["total"], before["total"] - 1)
        self.assertNotIn(target, [r["sale_id"] for r in after["items"]])

    def test_a_cashier_cannot_read_the_money_list(self):
        r = self.c.get("/api/einvoice/pending-config", headers=self.cashier)
        self.assertEqual(r.status_code, 403, r.text)

    def test_there_is_no_write_route_on_this_list(self):
        r = self.c.post("/api/einvoice/pending-config", headers=self.admin, json={})
        self.assertIn(r.status_code, (404, 405), "the list is read-only; a POST here would be an action nobody asked for")


if __name__ == "__main__":
    unittest.main()

"""The returns path speaks Arabic (#1710).

Two money refusals on this path answered English when the client asked for Arabic while the rest of the path
answered Arabic: one mistake in one language, the next in another. One of them was a regression - the bilingual
sentence it used to carry was lost when the wording was cleaned up.

This pins the sentences the cashier reads, the digits they carry, and then walks every refusal `returns_service.py`
can raise to make sure a new one cannot ship with nothing Arabic to show for it.
"""
import ast
import os
import re
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retrefusal_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.i18n import translate_detail  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.values import digits_ar  # noqa: E402

ARABIC = re.compile(r"[\u0600-\u06FF]")
REPO = Path(__file__).resolve().parents[2]
RETURNS_SERVICE = REPO / "backend/app/modules/pos/returns_service.py"
TILL_TABLE = REPO / "frontend/src/shared/api/errorMessages.ts"
TILL_API = REPO / "frontend/src/shared/api/api.ts"


def _has_arabic(s: str) -> bool:
    return bool(ARABIC.search(s))


class ReturnRefusalArabic(unittest.TestCase):
    """The sentences themselves, no database: what the server hands a client that asked for Arabic."""

    def test_returning_more_than_is_left_says_so_in_arabic(self):
        en = "Cannot return 15 tablets of QCP36-A: only 3 left to return."
        out = translate_detail(en)
        self.assertNotEqual(out, en, "the refusal still comes back in English")
        self.assertTrue(_has_arabic(out), out)
        self.assertNotIn("{", out)
        # the same three facts the English sentence carries, or the cashier cannot fix the mistake
        self.assertIn("QCP36-A", out, "the medicine the customer brought back")
        self.assertIn("١٥", out, "what was asked for, in the digits the screen uses")
        self.assertIn("٣", out, "what is still returnable")
        self.assertIn("مينفعش ترجّع", out, "the way out: hand back fewer")

    def test_a_refund_method_the_route_cannot_honour_says_so_in_arabic(self):
        out = translate_detail("Refund method must be cash, card, instapay or wallet.")
        self.assertTrue(_has_arabic(out), out)
        for method in ("كاش", "كارت", "إنستا باي", "محفظة"):
            self.assertIn(method, out, "the methods the till does accept, so the cashier can pick one")

    def test_a_count_is_written_the_way_the_screen_writes_it(self):
        """The sentence above prints ١٥ and ٣; the digits a Latin-shaped group would have carried are not what the
        screen shows anywhere else (the money lane's Arabic-Indic pass)."""
        self.assertEqual(digits_ar(15), "١٥")
        out = translate_detail("Cannot return 15 tablets of QCP36-A: only 3 left to return.")
        self.assertNotIn("15", out)
        self.assertNotIn(" 3 ", out)

    def test_every_refusal_on_the_returns_path_can_be_read_by_the_cashier(self):
        """Walk the raise sites: each one answers in Arabic from the server, or the till has a line for its code.

        A new refusal added here with an English detail and no till line fails this: that is the mistake #1710 is.
        """
        src = RETURNS_SERVICE.read_text(encoding="utf-8")
        till = set(re.findall(r"^\s{2}([a-z0-9_]+): \{ ar:", TILL_TABLE.read_text(encoding="utf-8"), re.M))
        till |= set(re.findall(r"code === '([a-z0-9_]+)'", TILL_API.read_text(encoding="utf-8")))
        uncovered, sites = [], 0
        for node in ast.walk(ast.parse(src)):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "ApiError" and len(node.args) >= 3):
                continue
            sites += 1
            code = node.args[1].value
            detail = node.args[2]
            if isinstance(detail, ast.Constant) and isinstance(detail.value, str):
                text = detail.value
            elif isinstance(detail, ast.JoinedStr):
                # the literal halves only: an f-string that already carries Arabic is bilingual on its own
                text = "".join(v.value for v in detail.values if isinstance(v, ast.Constant))
            else:
                text = ""
            server_arabic = _has_arabic(text) or translate_detail(text) != text
            if not (server_arabic or code in till):
                uncovered.append(f"line {node.lineno}: {code}")
        self.assertGreater(sites, 40, "the walk lost the raise sites; it is not protecting the path")
        self.assertEqual(uncovered, [], "these refusals answer English with nothing for the cashier:\n" + "\n".join(uncovered))


class ReturnQuantityRefusalOverHttp(unittest.TestCase):
    """The sentence a cashier actually gets, end to end: a sale-tied return asking for more than was sold."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="QCP36-A", name_ar="اختبار المرتجع", barcode="PHC-RR-01",
                           purchase_price=10, selling_price=50, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="RR-B1",
                                 expiry_date=clock.today() + timedelta(days=200), quantity=10, loose_units=0,
                                 initial_quantity=10, purchase_price=10, status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100})
        assert r.status_code == 200, r.text
        r = cls.c.post("/api/sales", headers=cls.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 10000,
            "items": [{"medicine_id": cls.med_id, "quantity": 2}],
        })
        assert r.status_code == 200, r.text
        cls.sale = r.json()
        cls.sale_id = cls.sale.get("id") or cls.sale.get("sale", {}).get("id")
        cls.line_id = (cls.sale.get("items") or cls.sale.get("sale", {}).get("items"))[0]["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_asking_for_more_than_the_invoice_sold_answers_in_arabic(self):
        r = self.c.post(f"/api/sales/{self.sale_id}/returns", headers={**self.h, "Accept-Language": "ar"}, json={
            "items": [{"sale_item_id": self.line_id, "quantity": 3, "unit": "box"}],
        })
        self.assertEqual(r.status_code, 400, r.text)
        body = r.json()
        self.assertEqual(body["code"], "return_quantity_exceeds")
        detail = body["detail"]
        self.assertTrue(_has_arabic(detail), detail)
        self.assertIn("QCP36-A", detail)
        self.assertIn("٩٠", detail, "three boxes asked for")
        self.assertIn("٦٠", detail, "two boxes sold, so sixty tablets is what is left")
        self.assertNotIn("Cannot return", detail)

    def test_the_same_refusal_stays_english_without_the_header(self):
        r = self.c.post(f"/api/sales/{self.sale_id}/returns", headers=self.h, json={
            "items": [{"sale_item_id": self.line_id, "quantity": 3, "unit": "box"}],
        })
        self.assertEqual(r.status_code, 400, r.text)
        self.assertTrue(r.json()["detail"].startswith("Cannot return"), r.json())


if __name__ == "__main__":
    unittest.main()

"""The till's refusal keeps its own sentence, in the reader's language (#1493).

Measured on 1170859c: sales_service raised `stock_insufficient` with "Metformin: only 12 tablets in stock for this
invoice (boxes + strips + tablets together).", and the frontend replaced every known code's sentence with its table
line - `inventoryErrors.ts` says "That is more than the batch has in stock." - so the cashier lost the medicine name
and the count and read a stock-screen word on a sale.

The server sentence is bilingual now, because a translated table cannot carry the two numbers.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_1493_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sale.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import tablets_per_box  # noqa: E402


class TheSaleRefusalKeepsItsSentence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app)
        cls.h = {}
        for user, password in (("cashier", "cash123"), ("admin", "admin123")):
            token = cls.c.post("/api/auth/login", json={"username": user, "password": password}).json()["access_token"]
            cls.h[user] = {"Authorization": f"Bearer {token}"}
        with SessionLocal() as db:
            med = db.query(Medicine).order_by(Medicine.id).first()
            branch = db.query(Branch).order_by(Branch.id).first().id
            batch = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med.id).first()
            cls.med, cls.branch = med.id, branch
            cls.name_en, cls.name_ar = med.name_en, med.name_ar
            # the refusal counts tablets, the shelf is counted in boxes: the two numbers differ by the pack
            cls.have = int(batch.quantity if batch else 0) * int(tablets_per_box(med))
        shift = cls.c.post("/api/shifts/open", headers=cls.h["cashier"], json={"branch_id": cls.branch, "opening_float": 100})
        assert shift.status_code == 200, shift.text

    def sell(self, quantity, language=None):
        headers = dict(self.h["cashier"])
        if language:
            headers["Accept-Language"] = language
        return self.c.post("/api/sales", headers=headers, json={
            "branch_id": self.branch, "payment_method": "cash",
            "items": [{"medicine_id": self.med, "quantity": quantity}], "amount_paid": 100000})

    def test_the_refusal_names_the_medicine_and_the_count_in_english(self):
        r = self.sell(self.have + 100)
        self.assertEqual(400, r.status_code, r.text)
        self.assertEqual("stock_insufficient", r.json().get("code"))
        detail = r.json().get("detail", "")
        self.assertIn(self.name_en, detail, "the refusal lost the medicine name")
        self.assertIn(str(self.have), detail, "the refusal lost the count the cashier needs")

    def test_the_same_sentence_comes_back_in_arabic(self):
        r = self.sell(self.have + 100, language="ar")
        self.assertEqual(400, r.status_code, r.text)
        detail = r.json().get("detail", "")
        self.assertRegex(detail, "[\u0600-\u06ff]", "an Arabic reader got the English sentence")
        # the medicine keeps its own name, which is English: what must not be English is the sentence around it
        self.assertIn(str(self.have), detail, "the Arabic sentence lost the count")


if __name__ == "__main__":
    unittest.main()

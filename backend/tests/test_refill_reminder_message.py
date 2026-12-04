"""The refill reminder a patient receives on WhatsApp reads like Arabic, not like a database row.

The message is written for the customer, so its date must be the way a person writes a date in Egypt
(٧/١٢/٢٠٢٦), not the stored 2026-12-07. The pharmacist sees this text before sending it.
"""
import os
import sys
import tempfile
import unittest
import urllib.parse
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_refillmsg_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'refillmsg.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

ARABIC_DIGITS = "٠١٢٣٤٥٦٧٨٩"


def message_of(url: str) -> str:
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    return query.get("text", [""])[0]


class RefillReminderMessageTests(unittest.TestCase):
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
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/customers", headers=cls.h, json={
            "name_en": "Refill Patient", "name_ar": "مريض دوري", "phone": "0100 777 4567",
            "address": "الإسماعيلية", "next_refill_date": "2026-12-07",
        })
        assert r.status_code == 200, r.text
        cls.customer_id = r.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def reminder(self):
        r = self.c.get("/api/shortages/refills-due", headers=self.h, params={"days": 30})
        self.assertEqual(r.status_code, 200, r.text)
        row = next((x for x in r.json()["items"] if x["customer_id"] == self.customer_id), None)
        self.assertIsNotNone(row, "the customer with a refill date is in the radar")
        self.assertTrue(row["whatsapp_url"], "a customer with a phone has a WhatsApp link")
        return message_of(row["whatsapp_url"])

    def test_the_date_is_written_the_way_a_patient_reads_it(self):
        text = self.reminder()
        self.assertNotIn("2026-12-07", text)
        self.assertIn("٧/١٢/٢٠٢٦", text)

    def test_the_message_carries_no_ascii_digits_at_all(self):
        text = self.reminder()
        self.assertFalse([c for c in text if c in "0123456789"], text)

    def test_the_rest_of_the_message_is_unchanged(self):
        text = self.reminder()
        self.assertIn("السلام عليكم", text)
        self.assertIn("مريض دوري", text)
        self.assertIn("إعادة صرف", text)

    def test_a_patient_whose_refill_date_has_gone_by_is_told_it_is_late(self):
        """The radar's whole point is the patient who skipped: their message must not read as an appointment
        that is still coming. The suite's clock is frozen at 2026-12-15, so this customer (2026-12-07) is late."""
        text = self.reminder()
        self.assertIn("فات معاد", text)
        self.assertNotIn("نود تذكيركم بموعد", text)
        self.assertIn("٧/١٢/٢٠٢٦", text)

    def test_a_patient_who_is_not_due_yet_still_gets_the_appointment_reminder(self):
        r = self.c.post("/api/customers", headers=self.h, json={
            "name_en": "Upcoming Patient", "name_ar": "مريض جاي", "phone": "0100 777 8912",
            "address": "الإسماعيلية", "next_refill_date": "2026-12-18",
        })
        self.assertEqual(r.status_code, 200, r.text)
        upcoming_id = r.json()["id"]
        r = self.c.get("/api/shortages/refills-due", headers=self.h, params={"days": 30})
        row = next(x for x in r.json()["items"] if x["customer_id"] == upcoming_id)
        text = message_of(row["whatsapp_url"])
        self.assertIn("نود تذكيركم بموعد", text)
        self.assertNotIn("فات معاد", text)
        self.assertIn("١٨/١٢/٢٠٢٦", text)

    def test_the_number_the_link_opens_is_still_the_customer(self):
        r = self.c.get("/api/shortages/refills-due", headers=self.h, params={"days": 30})
        row = next(x for x in r.json()["items"] if x["customer_id"] == self.customer_id)
        self.assertTrue(row["whatsapp_url"].startswith("https://wa.me/201007774567?"))


if __name__ == "__main__":
    unittest.main()

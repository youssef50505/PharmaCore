"""The refill reminder a patient receives on WhatsApp reads like Arabic, not like a database row.

The message is written for the customer, so its date must be the way a person writes a date in Egypt
(٧/١٢/٢٠٢٦), not the stored 2026-12-07. The pharmacist sees this text before sending it.

Both patients' refill dates are counted from the suite's frozen business clock, not written as fixed
December dates: the conftest anchor is "the 15th of the month the suite runs in", so a literal
2026-12-18 stopped being a date in the future the moment the calendar reached 1 January 2027, and this
file then failed on a rule it does not own. A late patient is 8 days behind the clock and an upcoming one
3 days ahead, whatever day the suite runs.
"""
import os
import sys
import tempfile
import unittest
import urllib.parse
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_refillmsg_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'refillmsg.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.clock import today as business_today  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

ARABIC_DIGITS = "٠١٢٣٤٥٦٧٨٩"


def as_the_patient_reads_it(value: date) -> str:
    """The date as the reminder writes it: ٧/١٢/٢٠٢٦, no leading zeros. Written out here on purpose - the
    test must not ask the code under test what the answer looks like."""
    return f"{value.day}/{value.month}/{value.year}".translate(str.maketrans("0123456789", ARABIC_DIGITS))


LATE_DATE = business_today() - timedelta(days=8)  # the refill the patient skipped
UPCOMING_DATE = business_today() + timedelta(days=3)  # inside the radar's 30-day window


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
            "address": "الإسماعيلية", "next_refill_date": LATE_DATE.isoformat(),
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
        self.assertNotIn(LATE_DATE.isoformat(), text)
        self.assertIn(as_the_patient_reads_it(LATE_DATE), text)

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
        that is still coming. The suite's clock is frozen at the 15th of the month it runs in, and this
        customer's refill is 8 days behind it, so the message says the refill is late."""
        text = self.reminder()
        self.assertIn("فات معاد", text)
        self.assertNotIn("نود تذكيركم بموعد", text)
        self.assertIn(as_the_patient_reads_it(LATE_DATE), text)

    def test_a_patient_who_is_not_due_yet_still_gets_the_appointment_reminder(self):
        r = self.c.post("/api/customers", headers=self.h, json={
            "name_en": "Upcoming Patient", "name_ar": "مريض جاي", "phone": "0100 777 8912",
            "address": "الإسماعيلية", "next_refill_date": UPCOMING_DATE.isoformat(),
        })
        self.assertEqual(r.status_code, 200, r.text)
        upcoming_id = r.json()["id"]
        r = self.c.get("/api/shortages/refills-due", headers=self.h, params={"days": 30})
        row = next(x for x in r.json()["items"] if x["customer_id"] == upcoming_id)
        text = message_of(row["whatsapp_url"])
        self.assertIn("نود تذكيركم بموعد", text)
        self.assertNotIn("فات معاد", text)
        self.assertIn(as_the_patient_reads_it(UPCOMING_DATE), text)

    def test_the_number_the_link_opens_is_still_the_customer(self):
        r = self.c.get("/api/shortages/refills-due", headers=self.h, params={"days": 30})
        row = next(x for x in r.json()["items"] if x["customer_id"] == self.customer_id)
        self.assertTrue(row["whatsapp_url"].startswith("https://wa.me/201007774567?"))


if __name__ == "__main__":
    unittest.main()

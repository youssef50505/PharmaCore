"""The pack-check answers with the lot's real state, and says how much is still held (#1798).

A pharmacist with a pack in hand asks barcode + lot. The screen printed "Its recall is closed." for a lot closed with
`keep` - whose batches are still `recalled` and unsellable - and the lookup carried no live unit figure at all, so the
answer to "how much is still held" was always the quantity from the day the recall opened.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_lookup_state_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'lk.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class LookupStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            brs = db.query(Branch).order_by(Branch.id).all()
            sup = db.query(Supplier).order_by(Supplier.id).first()
            cls.b1, cls.b2 = brs[0].id, brs[1].id
            cls.lots = {}
            for tag, qty1, qty2 in (("LKOPEN", 5, 0), ("LKEEP", 3, 2), ("LREL", 4, 0)):
                med = Medicine(name_en=f"Med {tag}", name_ar=f"دواء {tag}", barcode=tag, category="x",
                               dosage_form="Tablet", purchase_price=10.0, selling_price=20.0, min_stock=0,
                               strips_per_box=2, tablets_per_strip=10, active_ingredient="x", strength="1mg")
                db.add(med)
                db.flush()
                for branch_id, qty in ((cls.b1, qty1), (cls.b2, qty2)):
                    if qty:
                        db.add(MedicineBatch(medicine_id=med.id, branch_id=branch_id, supplier_id=sup.id,
                                             batch_number="LOT-" + tag, expiry_date=clock.today() + timedelta(days=300),
                                             quantity=qty, initial_quantity=qty, purchase_price=10.0,
                                             selling_price=20.0, status="active"))
                db.commit()
                cls.lots[tag] = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in (("admin", ("admin", "admin123")), ("pharmacist", ("pharmacist", "pharma123"))):
            tok = cls.c.post("/api/auth/login", json={"username": u, "password": p}).json()["access_token"]
            cls.h[role] = {"Authorization": f"Bearer {tok}"}
        cls.open = {}
        for tag in cls.lots:
            r = cls.c.post("/api/recalls", headers=cls.h["admin"],
                           json={"medicine_id": cls.lots[tag], "batch_number": "LOT-" + tag, "reason": "supplier notice"})
            assert r.status_code == 200, r.text
            cls.open[tag] = r.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def lookup(self, tag, role="admin"):
        r = self.c.get(f"/api/recalls/lookup?barcode={tag}&batch_number=LOT-{tag}", headers=self.h[role])
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def close(self, tag, action):
        r = self.c.post(f"/api/recalls/{self.open[tag]}/close", headers=self.h["admin"], json={"action": action})
        # two tests read the same kept lot; whichever runs second finds it already closed, and that is the same state
        if r.status_code == 400 and r.json().get("code") == "recall_already_closed":
            return
        self.assertEqual(r.status_code, 200, r.text)

    def test_an_open_recall_says_how_much_is_held(self):
        d = self.lookup("LKOPEN")
        self.assertEqual((d["recall"]["status"], d["recall"]["units_held_now"]), ("open", 5),
                         f"an open recall must answer with the units still held: {d['recall']}")

    def test_a_kept_recall_is_not_reported_as_released(self):
        self.close("LKEEP", "keep")
        d = self.lookup("LKEEP")
        self.assertEqual(d["recall"]["status"], "closed")
        self.assertEqual(d["recall"]["close_action"], "keep")
        self.assertEqual(d["recall"]["units_held_now"], 5,
                         f"kept units are still held after the close: {d['recall']}")
        self.assertEqual([b["status"] for b in d["batches"]], ["recalled", "recalled"],
                         "and the batches say so, which is what the screen reads")

    def test_a_released_recall_holds_nothing(self):
        self.close("LREL", "release")
        d = self.lookup("LREL")
        self.assertEqual(d["recall"]["close_action"], "release")
        self.assertIsNone(d["recall"]["units_held_now"], "released units are on the shelf, not held")
        self.assertEqual([b["status"] for b in d["batches"]], ["active"])

    def test_a_branch_reads_its_own_held_units(self):
        self.close("LKEEP", "keep")
        d = self.lookup("LKEEP", role="pharmacist")
        self.assertEqual(d["recall"]["units_held_now"], 3,
                         f"the pharmacist's branch holds 3 of the kept 5: {d['recall']}")

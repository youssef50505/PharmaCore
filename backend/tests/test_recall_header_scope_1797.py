"""The recall sheet's header counts exactly the rows the sheet lists (#1797).

A branch pharmacist's sheet lists their branch. The header used to add up the whole chain, so a sheet holding 3 read
"7 held" - the figure the pharmacy quotes to the supplier, over a table that showed one branch. The owner's sheet lists
every branch, so the same rule gives the chain's total there.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_recall_scope_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'scope.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class RecallHeaderScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            brs = db.query(Branch).order_by(Branch.id).all()
            sup = db.query(Supplier).order_by(Supplier.id).first()
            med = Medicine(name_en="Scope Med", name_ar="دواء النطاق", barcode="SCP-1", category="x",
                           dosage_form="Tablet", purchase_price=10.0, selling_price=20.0, min_stock=0,
                           strips_per_box=2, tablets_per_strip=10, active_ingredient="x", strength="1mg")
            db.add(med)
            db.flush()
            for branch_id, qty in ((brs[0].id, 3), (brs[1].id, 2)):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=branch_id, supplier_id=sup.id, batch_number="SCP-LOT",
                                     expiry_date=clock.today() + timedelta(days=300), quantity=qty, initial_quantity=qty,
                                     purchase_price=10.0, selling_price=20.0, status="active"))
            db.commit()
            cls.med_id, cls.b1, cls.b2 = med.id, brs[0].id, brs[1].id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in (("admin", ("admin", "admin123")), ("pharmacist", ("pharmacist", "pharma123"))):
            tok = cls.c.post("/api/auth/login", json={"username": u, "password": p}).json()["access_token"]
            cls.h[role] = {"Authorization": f"Bearer {tok}"}
        # the recall is the chain's: it quarantines the lot everywhere
        r = cls.c.post("/api/recalls", headers=cls.h["admin"],
                       json={"medicine_id": cls.med_id, "batch_number": "SCP-LOT", "reason": "defect"})
        assert r.status_code == 200, r.text
        cls.recall_id = r.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_a_branch_sheet_counts_its_own_branch(self):
        d = self.c.get(f"/api/recalls/{self.recall_id}", headers=self.h["pharmacist"]).json()
        self.assertEqual([b["branch_id"] for b in d["batches"]], [self.b1],
                         f"the pharmacist's sheet lists one branch: {d['batches']}")
        self.assertEqual(d["units_held_now"], 3,
                         f"the header has to count the rows below it, not the chain: {d['units_held_now']}")
        self.assertEqual(d["units_quarantined"], 3, "and the at-recall figure the same way")
        self.assertEqual(d["units_accounted_now"]["boxes"], 3)

    def test_the_owner_sheet_still_counts_the_chain(self):
        d = self.c.get(f"/api/recalls/{self.recall_id}", headers=self.h["admin"]).json()
        self.assertEqual(sorted(b["branch_id"] for b in d["batches"]), sorted([self.b1, self.b2]))
        self.assertEqual(d["units_held_now"], 5)
        self.assertEqual(d["units_accounted_now"]["boxes"], 5)
        self.assertEqual(sum(b["quantity_now"] for b in d["batches"]), d["units_held_now"],
                         "the header equals the sum of the rows it lists")

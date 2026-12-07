"""Each recall row's units are the units that person's own sheet lists (#1811).

The list summed every branch's units into one figure, so a branch pharmacist read "7 held" for a lot their branch held
3 of - the number the pharmacy quotes to the supplier. The owner's list is the chain's, and stays the chain's.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_recall_list_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'list.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class RecallListScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            brs = db.query(Branch).order_by(Branch.id).all()
            sup = db.query(Supplier).order_by(Supplier.id).first()
            med = Medicine(name_en="List Med", name_ar="دواء القائمة", barcode="LST-1", category="x",
                           dosage_form="Tablet", purchase_price=10.0, selling_price=20.0, min_stock=0,
                           strips_per_box=2, tablets_per_strip=10, active_ingredient="x", strength="1mg")
            db.add(med)
            db.flush()
            for branch_id, qty in ((brs[0].id, 3), (brs[1].id, 2)):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=branch_id, supplier_id=sup.id, batch_number="LST-LOT",
                                     expiry_date=clock.today() + timedelta(days=300), quantity=qty, initial_quantity=qty,
                                     purchase_price=10.0, selling_price=20.0, status="active"))
            db.commit()
            cls.med_id, cls.b1 = med.id, brs[0].id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in (("admin", ("admin", "admin123")), ("pharmacist", ("pharmacist", "pharma123"))):
            tok = cls.c.post("/api/auth/login", json={"username": u, "password": p}).json()["access_token"]
            cls.h[role] = {"Authorization": f"Bearer {tok}"}
        r = cls.c.post("/api/recalls", headers=cls.h["admin"],
                       json={"medicine_id": cls.med_id, "batch_number": "LST-LOT", "reason": "defect"})
        assert r.status_code == 200, r.text
        cls.recall_id = r.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def row(self, role):
        rows = self.c.get("/api/recalls", headers=self.h[role]).json()
        return next(r for r in rows if r["id"] == self.recall_id)

    def test_a_branch_list_row_counts_its_own_branch(self):
        r = self.row("pharmacist")
        self.assertEqual(r["units_held_now"], 3, f"the pharmacist's list has to count their shelves: {r}")
        self.assertEqual(r["units_quarantined"], 3)
        # and it agrees with the sheet they open from that row
        d = self.c.get(f"/api/recalls/{self.recall_id}", headers=self.h["pharmacist"]).json()
        self.assertEqual(d["units_held_now"], r["units_held_now"], "the row and the sheet it opens must agree")

    def test_the_owner_list_row_is_the_chain(self):
        r = self.row("admin")
        self.assertEqual(r["units_held_now"], 5)
        self.assertEqual(r["units_quarantined"], 5)

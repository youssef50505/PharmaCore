"""GET /api/medicines: default limit, offset paging with a stable order, total in X-Total-Count,
search stays (and treats % and _ literally), low-stock filter pages after filtering."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_medpage_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'medpage.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core.clock import now as clock_now, today as clock_today  # noqa: E402

N_EXTRA = 130


class MedicinesPaginationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            branch = db.query(Branch).first()
            for i in range(N_EXTRA):
                m = Medicine(
                    name_en=f"Zeta Page {i:03d}", name_ar=f"زيتا {i}", brand_name="", active_ingredient="ing",
                    barcode=f"PGTEST{i:05d}", category="General", manufacturer="M", dosage_form="Tablet",
                    strength="1", package_size="1", purchase_price=5, selling_price=8, min_stock=15,
                    storage_requirements="", image_url="", requires_prescription=False, strips_per_box=1,
                    tablets_per_strip=1, is_active=True,
                )
                db.add(m)
                db.flush()
                db.add(MedicineBatch(medicine_id=m.id, branch_id=branch.id, batch_number=f"PG{i}", expiry_date=clock_today() + timedelta(days=400),
                                     quantity=100, initial_quantity=100, purchase_price=5, status="active"))
            db.add(Medicine(name_en="Discount 50% Cream", name_ar="كريم", brand_name="", active_ingredient="x", barcode="PCT50",
                            category="General", manufacturer="M", dosage_form="Cream", strength="1", package_size="1", purchase_price=5,
                            selling_price=8, min_stock=15, storage_requirements="", image_url="", requires_prescription=False,
                            strips_per_box=1, tablets_per_strip=1, is_active=True))
            db.add(Medicine(name_en="Discount 500 Cream", name_ar="كريم٢", brand_name="", active_ingredient="x", barcode="PCT500",
                            category="General", manufacturer="M", dosage_form="Cream", strength="1", package_size="1", purchase_price=5,
                            selling_price=8, min_stock=15, storage_requirements="", image_url="", requires_prescription=False,
                            strips_per_box=1, tablets_per_strip=1, is_active=True))
            for twin in range(2):  # same name twice: only the id tie-breaker orders them
                db.add(Medicine(name_en="Twin Tablet", name_ar="توأم", brand_name="", active_ingredient="x", barcode=f"TWIN{twin}",
                                category="General", manufacturer="M", dosage_form="Tab", strength="1", package_size="1", purchase_price=5,
                                selling_price=8, min_stock=15, storage_requirements="", image_url="", requires_prescription=False,
                                strips_per_box=1, tablets_per_strip=1, is_active=True))
            db.commit()
            cls.total = db.query(Medicine).filter(Medicine.is_active == True).count()  # noqa: E712
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def get(self, **params):
        r = self.c.get("/api/medicines", params=params, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r

    def test_default_limit_is_100_and_total_header_has_the_rest(self):
        r = self.get()
        self.assertEqual(len(r.json()), 100)
        self.assertEqual(int(r.headers["X-Total-Count"]), self.total)
        self.assertGreater(self.total, 100)

    def test_pages_cover_everything_once_in_stable_order(self):
        seen = []
        off = 0
        while True:
            page = self.get(limit=40, offset=off).json()
            if not page:
                break
            seen += [m["id"] for m in page]
            off += 40
        self.assertEqual(len(seen), self.total)
        self.assertEqual(len(set(seen)), self.total)

    def test_order_is_by_name_then_id(self):
        # The database sorts names by its own collation (PostgreSQL en_US ignores punctuation, so
        # 'Cataflam' comes before 'C-Retard'; SQLite and Python compare code points). The contract is
        # "name, then id", so compare with the database's own ORDER BY, never with Python's sorted().
        with SessionLocal() as db:
            expected = [i for (i,) in db.query(Medicine.id).filter(Medicine.is_active == True)  # noqa: E712
                        .order_by(Medicine.name_en.asc(), Medicine.id.asc()).all()]
        got = self.get(limit=500).json()
        self.assertEqual([m["id"] for m in got][:len(expected)], expected[:500])

    def test_same_name_is_ordered_by_id_on_every_page(self):
        twins = [m["id"] for m in self.get(search="Twin Tablet").json() if m["name_en"] == "Twin Tablet"]
        self.assertEqual(len(twins), 2)
        self.assertEqual(twins, sorted(twins))
        # and the tie-breaker keeps them apart across a page boundary: page size 1 returns each exactly once
        seen = []
        for off in range(self.total):
            page = self.get(limit=1, offset=off).json()
            seen += [m["id"] for m in page]
        self.assertEqual(len(seen), len(set(seen)))

    def test_limit_bounds(self):
        self.assertEqual(self.c.get("/api/medicines?limit=0", headers=self.h).status_code, 422)
        self.assertEqual(self.c.get("/api/medicines?limit=501", headers=self.h).status_code, 422)
        self.assertEqual(self.c.get("/api/medicines?offset=-1", headers=self.h).status_code, 422)
        self.assertEqual(len(self.get(limit=500).json()), min(500, self.total))

    def test_search_count_and_paging(self):
        r = self.get(search="Zeta Page", limit=50)
        self.assertEqual(len(r.json()), 50)
        self.assertEqual(int(r.headers["X-Total-Count"]), N_EXTRA)
        r2 = self.get(search="Zeta Page", limit=50, offset=100)
        self.assertEqual(len(r2.json()), 30)

    def test_percent_in_search_is_literal(self):
        r = self.get(search="50%")
        self.assertEqual([m["name_en"] for m in r.json()], ["Discount 50% Cream"])
        self.assertEqual(int(r.headers["X-Total-Count"]), 1)

    def test_arabic_indic_digits_find_barcode(self):
        r = self.get(search="PGTEST٠٠٠٠٧")
        self.assertEqual([m["barcode"] for m in r.json()], ["PGTEST00007"])

    def test_low_stock_pages_after_filtering(self):
        full = self.get(low_stock_only="true", limit=500)
        total = int(full.headers["X-Total-Count"])
        self.assertEqual(total, len(full.json()))
        self.assertTrue(all(m["is_low_stock"] for m in full.json()))
        if total > 1:
            first = self.get(low_stock_only="true", limit=1).json()
            self.assertEqual(len(first), 1)
            self.assertEqual(first[0]["id"], full.json()[0]["id"])

    def test_branch_filter_and_category_still_work(self):
        # 2: the two Creams this test adds. The seed's taxable non-medicine line is the Herbal Shampoo 400ml, a
        # Bottle, so it does not answer a Cream filter - 3 was counting a seeded Sunscreen this branch no longer adds.
        self.assertEqual(len(self.get(dosage_form="Cream").json()), 2)
        r = self.get(category="General", limit=1)
        self.assertEqual(len(r.json()), 1)
        self.assertLess(int(r.headers["X-Total-Count"]), self.total)


if __name__ == "__main__":
    unittest.main()

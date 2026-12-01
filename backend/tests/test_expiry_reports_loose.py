"""Expiry reports and the owner digest must count the loose tablets of an opened box.

The expirations page (_expiry_cost) already counts loose tablets as stock at risk, priced pro-rata. The
expiry-by-branch report, the expired/near export sheet and the owner digest's low-stock and expiry counts
used only MedicineBatch.quantity: a loose-only batch was invisible to all of them, at-risk values dropped the
loose tablets, and the digest's low-stock count disagreed with the dashboard card. Isolated temporary SQLite
database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.modules.analytics.report_export import ExportRequest, _expired_sheet  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class ExpiryReportsLooseTests(_Base):
    locals().update(_INHERITED)

    def make_med(self, barcode, batches, min_stock=0, tablets=10, cost=100, sell=150):
        """batches: list of (quantity, loose_units, expiry_date)."""
        db = SessionLocal()
        try:
            m = Medicine(name_en=barcode, name_ar="دواء", barcode=barcode, category="x", dosage_form="Tablet",
                         purchase_price=cost, selling_price=sell, min_stock=min_stock,
                         strips_per_box=1, tablets_per_strip=tablets)
            db.add(m)
            db.flush()
            for i, (qty, loose, expiry) in enumerate(batches):
                db.add(MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=f"{barcode}-B{i}",
                                     expiry_date=expiry, quantity=qty, loose_units=loose,
                                     initial_quantity=max(qty, 1), purchase_price=cost, selling_price=sell, status="active"))
            db.commit()
            return m.id
        finally:
            db.close()

    def expiry_report(self):
        r = self.call("admin", "GET", "/api/reports/expiry-by-branch")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        out = dict(body["totals"])
        out["expired_batches"] = sum(b["expired_batches"] for b in body["branches"])
        out["near_batches"] = sum(b["near_batches"] for b in body["branches"])
        return out

    def digest(self):
        r = self.call("admin", "GET", "/api/kpi/owner-digest")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_expiry_by_branch_counts_loose_tablets(self):
        before = self.expiry_report()
        expired_day = clock.today() - timedelta(days=1)
        near_day = clock.today() + timedelta(days=10)
        # expired loose-only batch: 5 loose of 10 a box at 100 cost = 50 at risk; near: 1 box + 3 loose = 130
        self.make_med("EXP-LOOSE", [(0, 5, expired_day), (1, 3, near_day)])
        after = self.expiry_report()
        self.assertEqual(round(after["expired_value"] - before["expired_value"], 2), 50.0)
        self.assertEqual(after["expired_batches"] - before["expired_batches"], 1)  # the loose-only batch is a batch at risk
        self.assertEqual(round(after["near_value"] - before["near_value"], 2), 130.0)
        self.assertEqual(after["near_batches"] - before["near_batches"], 1)

    def test_owner_digest_low_stock_counts_loose_tablets(self):
        before = self.digest()
        # 2 boxes + 7 loose = 27 tablets > min 2 boxes (20 tablets): NOT low
        self.make_med("DIG-LOOSE-OK", [(2, 7, clock.today() + timedelta(days=300))], min_stock=2)
        # 2 whole boxes, no loose = 20 tablets <= min 3 boxes (30 tablets): low
        self.make_med("DIG-LOOSE-LOW", [(2, 0, clock.today() + timedelta(days=300))], min_stock=3)
        after = self.digest()
        self.assertEqual(after["low_stock_count"] - before["low_stock_count"], 1)

    def test_owner_digest_expiry_counts_include_loose_only_batches(self):
        before = self.digest()
        self.make_med("DIG-EXP-LOOSE", [(0, 5, clock.today() - timedelta(days=1)),
                                        (0, 3, clock.today() + timedelta(days=10))])
        after = self.digest()
        exp_key = "expiry" if "expiry" in after else "expiring_soon"
        # find the nested dict whatever its name
        block = after.get("expiry") or {k: after[k] for k in ("expiring_soon", "expired", "near_days") if k in after}
        before_block = before.get("expiry") or {k: before[k] for k in ("expiring_soon", "expired", "near_days") if k in before}
        self.assertEqual(block.get("expired", 0) - before_block.get("expired", 0), 1)
        self.assertEqual(block.get("expiring_soon", 0) - before_block.get("expiring_soon", 0), 1)

    def test_expired_sheet_lists_loose_only_batches_with_pro_rata_value(self):
        db = SessionLocal()
        try:
            self.make_med("XLS-LOOSE", [(0, 5, clock.today() - timedelta(days=1)),
                                        (2, 0, clock.today() - timedelta(days=2))])
            class _U:
                role = "admin"
                id = 1
                branch_id = None
                permissions = {}
            req = ExportRequest(db=db, user=_U(), ar=False, branch_id=None, month=None, date_from=None, date_to=None)
            sheet = _expired_sheet(req)
            rows = {r[2]: r for r in sheet.rows if r[2].startswith("XLS-LOOSE")}
            self.assertEqual(rows["XLS-LOOSE-B0"][5], "0 (+5 loose)")
            self.assertEqual(float(rows["XLS-LOOSE-B0"][6]), 50.0)  # 5 loose of 10 a box at 100
            self.assertEqual(rows["XLS-LOOSE-B1"][5], "2")
            self.assertEqual(float(rows["XLS-LOOSE-B1"][6]), 200.0)
        finally:
            db.close()

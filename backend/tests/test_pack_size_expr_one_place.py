"""The pack-size expression lives in one place, and the numbers it feeds do not move.

Six surfaces built the same CASE for the tablets in a box (the stock valuation, the dashboard KPIs, the owner's
low-stock count, the low-stock export sheet, the stock-on-hand report and the stock ledger's on-hand query, whose
difference column would show a phantom difference on every medicine if it drifted). They all call
tablets_per_box_expr() now.
This pins the numbers each of those surfaces returns for one fixture, including the two pack shapes the CASE has to
get right: a real pack, and a medicine whose pack columns are 0 or 1, where the expression must still say 1 and never 0
(a division by zero would break the report, and a pack of 0 would value loose tablets at infinity).
"""
import os
import re
import sys
import tempfile
import unittest
import warnings
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_pack_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pack.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch  # noqa: E402
from app.modules.analytics.dashboard_service import _stock_kpis  # noqa: E402
from app.modules.analytics.owner_kpi_service import _low_stock_count  # noqa: E402
from app.modules.analytics.report_export import ExportRequest, _low_stock_sheet  # noqa: E402
from app.modules.analytics.report_extras_service import _stock_on_hand  # noqa: E402
from app.modules.inventory.ledger_report import stock_ledger  # noqa: E402
from app.modules.inventory.stock_service import valuation_summary  # noqa: E402


class _Owner:
    role = "admin"
    id = 1
    branch_id = None
    permissions = {}


# The pack rule in Python, in both shapes it was written by hand: the column names, and the same product on two
# locals (`max(1, spb or 1) * max(1, tps or 1)`), which is how six of the twelve copies are written.
_PACK_COLUMN_FORM = re.compile(r"strips_per_box[^\n]{0,60}\*[^\n]{0,60}tablets_per_strip"
                               r"|tablets_per_strip[^\n]{0,60}\*[^\n]{0,60}strips_per_box")
_PACK_LOCAL_FORM = re.compile(r"max\(\s*1\s*,\s*[\w.]+\s+or\s+1\s*\)\s*\*\s*max\(\s*1\s*,\s*[\w.]+\s+or\s+1\s*\)")

# Debt, one entry per file with an owner, and it may only shrink. Issue #2108 carries the ten remaining sites.
KNOWN_PY_PACK_COPIES = {
    "app/modules/analytics/report_export.py",  # 3 sites, held by open PRs
    "app/modules/inventory/stock_service.py",  # 4 sites, the inventory lane
    "app/modules/inventory/branch_service.py",  # 1 site, SQL form, the inventory lane
    "app/modules/inventory/expiry_discounts.py",  # 1 site, the inventory lane
    "app/modules/platform/alerts.py",  # 1 site, the platform lane
}


def _pack_rule_offenders(app_dir: Path) -> tuple[set, int]:
    """Files under `app/` that multiply the two pack columns themselves, and how many files were read."""
    offenders, scanned = set(), 0
    for path in app_dir.rglob("*.py"):
        if path.parent.name == "shared" and path.name == "pack_cost.py":
            continue  # the one place: pack_cost.tablets_per_box()
        scanned += 1
        text = path.read_text(encoding="utf-8")
        if _PACK_COLUMN_FORM.search(text) or _PACK_LOCAL_FORM.search(text):
            offenders.add(str(path.relative_to(app_dir.parent)))
    return offenders, scanned


def _guard_diff(found: set, known: set) -> tuple[set, set]:
    """(new sites that must fail the build, known entries that are gone and only need a warning)."""
    return found - known, known - found


class PackSizeOnePlaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        db.add_all([Branch(name_en="A", name_ar="أ", code="PA"), Branch(name_en="B", name_ar="ب", code="PB")])
        db.flush()
        t = clock.today()
        specs = [  # (name, strips, tablets_per_strip, min_stock, buy, sell, [(qty, loose)])
            ("PK20", 2, 10, 2, 100, 150, [(2, 15)]),   # pack 20: 2 boxes + 15 loose = 2.75 box equivalents, 55 tablets
            ("PK01", 1, 1, 4, 10, 20, [(5, 0)]),       # pack 1 through the else_=1 branch: 5 tablets
            ("PK00", 0, 0, 2, 7, 10, [(0, 1)]),        # pack 0/0 is still 1, never a division by zero: 1 tablet
            ("PK99", 10, 10, 1, 3, 5, []),             # pack 100, no batches at all: 0 tablets
        ]
        for name, strips, per_strip, min_stock, buy, sell, batches in specs:
            m = Medicine(name_en=name, name_ar=name, barcode=name, category="x", dosage_form="Tablet",
                         purchase_price=buy, selling_price=sell, min_stock=min_stock,
                         strips_per_box=strips, tablets_per_strip=per_strip)
            db.add(m)
            db.flush()
            for k, (qty, loose) in enumerate(batches):
                db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number=f"{name}-{k}",
                                     expiry_date=t + timedelta(days=200), quantity=qty, loose_units=loose,
                                     initial_quantity=max(qty, 1), purchase_price=buy, selling_price=sell,
                                     status="active"))
        db.commit()
        db.close()

    def test_the_valuation_says_the_same_numbers(self):
        db = SessionLocal()
        try:
            v = valuation_summary(db, None, clock.today(), _Owner())
        finally:
            db.close()
        # 2 + 5 + 0 boxes plus 15/20 + 0 + 1/1 of an opened box (7.75), floored to whole box equivalents
        self.assertEqual(v["total_active_units"], 8, v)
        self.assertEqual(v["total_batches"], 3, v)
        self.assertEqual(v["cost_value"], 332.0, v)     # (2 + 0.75) * 100 + 5 * 10 + 1 * 7
        self.assertEqual(v["retail_value"], 522.5, v)   # 2.75 * 150 + 5 * 20 + 1 * 10

    def test_the_dashboard_card_says_the_same_numbers(self):
        db = SessionLocal()
        try:
            kpis, _alerts, _expiring = _stock_kpis(db, None, clock.today())
        finally:
            db.close()
        # whole boxes plus the share of an opened box, floored: 7 + 1.75 -> 8
        self.assertEqual(kpis["total_stock_units"], 8, kpis)
        # PK00 (1 tablet of a minimum 2) only. PK99 has no batch rows at all, and a never-stocked medicine is not low
        # stock (#188): the card now applies the bell's rule, so this number moved by exactly that one medicine
        self.assertEqual(kpis["low_stock_count"], 1, kpis)

    def test_the_owner_digest_counts_the_same_low_stock(self):
        db = SessionLocal()
        try:
            count = _low_stock_count(db, None, clock.today())
        finally:
            db.close()
        # the digest reads stock through the batches, so a medicine with no batch at all is not in its count
        self.assertEqual(count, 1)

    def test_the_low_stock_export_sheet_says_the_same_numbers(self):
        db = SessionLocal()
        try:
            sheet = _low_stock_sheet(ExportRequest(db=db, user=_Owner(), ar=False, branch_id=None,
                                                   month=None, date_from=None, date_to=None))
        finally:
            db.close()
        rows = [[r[1], r[3], r[4]] for r in sheet.rows]
        # whole box-equivalents in the column: 1 tablet of a pack of 1 is 1, and a pack of 100 with no stock is 0
        self.assertEqual(rows, [["PK00", "1", "2"], ["PK99", "0", "1"]], sheet.rows)

    def test_the_stock_on_hand_report_says_the_same_numbers(self):
        db = SessionLocal()
        try:
            stock = _stock_on_hand(db, None)
            # the names are read before the session closes: a closed Session re-opens a connection on its next use,
            # and that transaction is never closed, so the connection stays checked out, idle in transaction,
            # holding AccessShareLock on medicines. The next module's drop_all then waits on it forever, which is
            # how this file stalled the postgres shard (see issue #1374).
            by_name = {db.get(Medicine, mid).name_en: (units, float(value)) for mid, (units, value) in stock.items()}
        finally:
            db.close()
        self.assertEqual(by_name, {"PK20": (2, 275.0), "PK01": (5, 50.0), "PK00": (1, 7.0)}, by_name)

    def test_the_stock_ledger_on_hand_says_the_same_numbers(self):
        db = SessionLocal()
        try:
            report = stock_ledger(db, _Owner(), None, None, None, None, "", 500, 0)
        finally:
            db.close()
        by_name = {r["medicine_name_en"]: r for r in report["rows"]}
        # the shelf in whole tablets: 2 boxes of 20 + 15 loose, 5 boxes of 1, and 1 loose tablet of a 0/0 pack
        self.assertEqual(by_name["PK20"]["on_hand_now"], 55, by_name.get("PK20"))
        self.assertEqual(by_name["PK01"]["on_hand_now"], 5, by_name.get("PK01"))
        self.assertEqual(by_name["PK00"]["on_hand_now"], 1, by_name.get("PK00"))
        # nothing was ever moved, so the closing is 0 and the difference is the whole shelf: a pack expression
        # that drifted here would invent a difference on every medicine, not just one wrong number
        for name in ("PK20", "PK01", "PK00"):
            self.assertEqual(by_name[name]["closing"], 0, by_name.get(name))
            self.assertEqual(by_name[name]["difference"], by_name[name]["on_hand_now"], by_name.get(name))
        # the medicine with no batch and no movement is in no ledger row at all
        self.assertNotIn("PK99", by_name)

    def test_no_surface_builds_its_own_pack_case(self):
        """The expression is written once, in shared/services.py. Every other module asks for it.

        The scan looks for the CASE itself, not the column name: plenty of modules name strips_per_box to store or
        print a pack, and that is fine. What must not exist is a second place that decides what a box is worth.
        """
        root = Path(__file__).resolve().parent.parent
        build = re.compile(r"case\(\s*\(\s*[\w.]*strips_per_box\s*>\s*1")
        offenders = []
        scanned = 0
        for path in (root / "app").rglob("*.py"):
            if path.parent.name == "shared" and path.name == "services.py":
                continue
            scanned += 1
            if build.search(path.read_text(encoding="utf-8")):
                offenders.append(str(path.relative_to(root)))
        # a scan that read nothing proves nothing
        self.assertGreaterEqual(scanned, 200, "the scan found no modules to read")
        self.assertEqual(offenders, [], "these modules build their own pack-size CASE instead of calling tablets_per_box_expr()")

    def test_no_surface_multiplies_the_two_pack_columns_itself(self):
        """The Python half of the rule: a box is `pack_cost.tablets_per_box(med)`, never a hand-written product.

        The CASE scan above only sees the SQL half. The Python half was written by hand in twelve places, and six of
        them name the columns only through local variables (`max(1, spb or 1) * max(1, tps or 1)`), so a scan for the
        column names alone saw seven of the twelve. `_pack_rule_offenders` looks for both shapes.

        This fails on a NEW copy and only warns when the known list has an entry that is gone: a guard that goes red
        when someone pays a debt is a guard that gets deleted a week later.
        """
        root = Path(__file__).resolve().parent.parent
        found, scanned = _pack_rule_offenders(root / "app")
        # a scan that walked nothing would pass this test and prove nothing
        self.assertGreater(scanned, 100, f"the scan only saw {scanned} files")
        new, stale = _guard_diff(found, KNOWN_PY_PACK_COPIES)
        if stale:
            warnings.warn(f"the pack-rule debt list has {len(stale)} entries that are gone, remove them: "
                          + ", ".join(sorted(stale)), UserWarning, stacklevel=2)
        self.assertEqual(new, set(),
                         "these modules multiply the pack columns themselves instead of calling tablets_per_box()")

    def test_the_guard_fails_on_a_new_copy_and_not_on_a_fixed_one(self):
        """The guard itself: a new site fails the build, a paid-off debt does not (issue #2108)."""
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "app" / "modules"
            app.mkdir(parents=True)
            (Path(tmp) / "app" / "shared").mkdir()
            (Path(tmp) / "app" / "shared" / "pack_cost.py").write_text(
                "def tablets_per_box(med):\n    return max(1, med.strips_per_box or 1) * max(1, med.tablets_per_strip or 1)\n")

            (app / "clean.py").write_text(
                "from app.shared.pack_cost import tablets_per_box\n\n\ndef f(m):\n    return tablets_per_box(m)\n")

            found, scanned = _pack_rule_offenders(Path(tmp) / "app")
            self.assertEqual((found, scanned), (set(), 1), "a clean tree has no offenders, and the home is not scanned")

            # a new copy, written the way the six local-variable sites are written: the guard must see it
            (app / "fresh.py").write_text("def f(m):\n    return max(1, m.spb or 1) * max(1, m.tps or 1)\n")
            found, _ = _pack_rule_offenders(Path(tmp) / "app")
            self.assertEqual(found, {"app/modules/fresh.py"})
            new, stale = _guard_diff(found, set())
            self.assertEqual(new, {"app/modules/fresh.py"}, "a new copy fails the guard")

            # the same file, with the copy paid off, while the known list still names it: warning, not a failure
            (app / "fresh.py").write_text("from app.shared.pack_cost import tablets_per_box\n\n\ndef f(m):\n    return tablets_per_box(m)\n")
            found, _ = _pack_rule_offenders(Path(tmp) / "app")
            new, stale = _guard_diff(found, {"app/modules/fresh.py"})
            self.assertEqual(new, set(), "a paid-off debt does not fail the guard")
            self.assertEqual(stale, {"app/modules/fresh.py"}, "and it is reported so the list can be cleaned")

if __name__ == "__main__":
    unittest.main()

"""Arabic error details for owner-owned routers (app/i18n.py + errors.py hook).

English stays the default; Arabic only when the request asks for it via
Accept-Language / X-UI-Lang. Status codes never change, and machine-code details
the frontend pattern-matches keep working.
"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_i18n_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'i18n.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.i18n import EXACT, translate_detail  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

AR = {"Accept-Language": "ar"}

# Static details that are protocol codes, not user-facing sentences: never translated.
SKIP_STRINGS = {
    "attendance_managed_by_sessions",
    "session_row_use_sessions_correct",
    "muted must be a list of: ",
    # protocol tokens the client keys off; the same text comes back in Arabic (test_auth_error_i18n pins them)
    "no_session",
    "session_closed",
    # protocol tokens the client keys off (test_auth_error_i18n pins setup_already_done)
    "setup_already_done",
    "demo_reset_unavailable",
}
COVERED_ROUTERS = ["shifts.py", "advances.py", "leaves.py", "rota.py",
                   # admin.py was split into these; together they are the old admin.py surface
                   "users.py", "backup_api.py", "settings_api.py", "audit.py", "branches.py", "finance_api.py",
                   "notifications.py", "attendance.py", "reports.py",
                   # the rules of those routers moved into services; the English details moved with them
                   "branch_service.py", "finance_service.py", "shift_lifecycle.py", "cash_out.py", "shift_read_model.py", "attendance_service.py", "reports_service.py",
                   "advance_service.py", "rota_service.py", "session_hours_router.py", "audit_service.py", "leave_service.py", "clinical_service.py", "clinical_alternatives.py", "report_extras_service.py", "owner_kpi_service.py", "owner_periods.py", "einvoice_service.py",
                   # customers and patients: list, debt account, insurance policies, drivers
                   "customers_service.py", "account_service.py", "customers_api.py",
                   # stock transfers that travel: ship / receive / cancel
                   "transit_service.py",
                   # lot recalls: open / close quarantine
                   "recall_service.py",
                   # controlled-drug register and dispensing
                   "controlled_service.py", "controlled_register.py",
                   # suppliers and purchase orders
                   "purchases_service.py", "suppliers_service.py", "supplier_prices_service.py", "purchases_api.py",
                   "settings_service.py",
                   "sessions_service.py",
                   "quick_switch_service.py",

                   "auth_service.py",

                   "setup_service.py",

                   "notifications_service.py",

                   "session_hours_service.py",

                   "daily_closing_service.py",
]


def _has_arabic(s: str) -> bool:
    return any("؀" <= ch <= "ۿ" for ch in s)


class ErrorI18nTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123")})

    def test_english_is_the_default(self):
        r = self.c.post("/api/shifts/999999/handover", json={"to_user_id": 1, "counted_cash": 0}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["detail"], "Shift not found.")

    def test_arabic_detail_on_accept_language(self):
        r = self.c.post("/api/shifts/999999/handover", json={"to_user_id": 1, "counted_cash": 0}, headers={**self.h["admin"], **AR})
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["detail"], "الشفت غير موجود.")

    def test_arabic_detail_on_x_ui_lang(self):
        r = self.c.post("/api/shifts/999999/handover", json={"to_user_id": 1, "counted_cash": 0}, headers={**self.h["admin"], "X-UI-Lang": "ar"})
        self.assertEqual(r.json()["detail"], "الشفت غير موجود.")

    def test_close_cycle_arabic_and_reason_prefix(self):
        h = {**self.h["shift_manager"], **AR}
        r = self.c.post("/api/shifts/open", json={"opening_cash": 100}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["shift"]["id"] if "shift" in r.json() else r.json()["id"]
        # wrong count -> 409, protocol prefix must survive translation
        r = self.c.post(f"/api/shifts/{sid}/close", json={"counted_cash": 50}, headers=h)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertTrue(r.json()["detail"].startswith("reason_required"), r.json())
        self.assertIn("الدرج", r.json()["detail"])
        # with a reason it closes
        r = self.c.post(f"/api/shifts/{sid}/close", json={"counted_cash": 50, "difference_reason": "test reason"}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        # closing again with a different count -> already closed, in Arabic (an identical repeat is the #325 double-submit replay)
        r = self.c.post(f"/api/shifts/{sid}/close", json={"counted_cash": 51, "difference_reason": "test reason"}, headers=h)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["detail"], "الشفت ده مقفول بالفعل.")
        # and in English without the header
        r = self.c.post(f"/api/shifts/{sid}/close", json={"counted_cash": 51, "difference_reason": "test reason"}, headers=self.h["shift_manager"])
        self.assertEqual(r.json()["detail"], "This shift is already closed.")

    def test_fstring_detail_translated(self):
        r = self.c.post(
            "/api/leaves",
            json={"user_id": 1, "date_from": "2026-01-01", "date_to": "2026-04-30", "kind": "vacation"},
            headers={**self.h["admin"], **AR},
        )
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("62", r.json()["detail"])
        self.assertTrue(_has_arabic(r.json()["detail"]), r.json())

    def test_transfer_details_translated(self):
        self.assertEqual(translate_detail("Transfer not found."), "التحويل غير موجود.")
        self.assertEqual(translate_detail("Source and destination branch must be different."), "فرع المصدر وفرع الوجهة لازم يكونوا مختلفين.")
        self.assertEqual(translate_detail("Cannot transfer from or to an inactive branch."), "مينفعش التحويل من أو لفرع موقوف.")
        self.assertEqual(translate_detail("Permission denied. This belongs to another branch."), "مش مسموح. ده تابع لفرع تاني.")
        out = translate_detail("This transfer is 'completed', not in transit.")
        self.assertTrue(_has_arabic(out), out)
        # #1791: the status is one of our own words, so it is named in Arabic too - leaving "completed" in an Arabic
        # sentence was the last English word on the transfers screen
        self.assertIn("مكتمل", out)
        self.assertNotIn("completed", out)
        # a status we have no word for still shows as the code rather than vanishing
        self.assertIn("weird_status", translate_detail("This transfer is 'weird_status', not in transit."))
        out = translate_detail("Insufficient non-expired stock (requested 10, available 4). Expired batches are blocked.")
        self.assertTrue(_has_arabic(out), out)
        self.assertIn("10", out)
        self.assertIn("4", out)

    def test_recall_details_translated(self):
        self.assertEqual(translate_detail("This lot already has an open recall."), "التشغيلة دي عليها سحب مفتوح بالفعل.")
        self.assertEqual(translate_detail("Recall not found."), "السحب مش موجود.")
        self.assertEqual(translate_detail("This recall is already closed."), "السحب ده مقفول بالفعل.")
        # raised by the recall flow too, already cataloged for the batch flow
        self.assertTrue(_has_arabic(translate_detail("Batch number cannot be empty.")))
        self.assertTrue(_has_arabic(translate_detail("Medicine not found.")))

    def test_controlled_details_translated(self):
        self.assertEqual(translate_detail("Sale not found."), "عملية البيع مش موجودة.")
        self.assertEqual(translate_detail("This medicine is not marked as a controlled drug."), "الدواء ده مش مسجل كمادة خاضعة للرقابة.")
        self.assertEqual(translate_detail("This medicine is not on that sale."), "الدواء ده مش موجود في عملية البيع دي.")
        self.assertEqual(
            translate_detail("The prescription details for this sale and medicine are already recorded."),
            "بيانات الروشتة لعملية البيع دي والدواء ده متسجلة بالفعل.",
        )

    def test_machine_codes_pass_through(self):
        for code in ("session_locked", "active_user_mismatch", "attendance_managed_by_sessions"):
            self.assertEqual(translate_detail(code), code)
        self.assertTrue(translate_detail("reason_required: the drawer does not match, write the reason.").startswith("reason_required"))

    def test_catalog_covers_every_static_detail(self):
        """Every plain English detail="..." in a covered router has an Arabic translation."""
        app_dir = Path(__file__).resolve().parent.parent / "app"
        missing = set()
        for name in COVERED_ROUTERS:
            matches = [p for p in app_dir.rglob(name) if "api" in p.parts]
            src = (matches[0] if matches else next(app_dir.rglob(name))).read_text(encoding="utf-8")
            literals = re.findall(r'detail="([^"]+)"', src) + re.findall(r'ApiError\(\d+, "[a-z_]+", "([^"]+)"', src)
            for s in literals:
                if _has_arabic(s) or s in SKIP_STRINGS:
                    continue
                if s not in EXACT:
                    missing.add(f"{name}: {s}")
        self.assertEqual(missing, set(), "missing Arabic translations:\n" + "\n".join(sorted(missing)))

    def test_purchasing_details_translated(self):
        self.assertEqual(translate_detail("Purchase order not found."), "أمر الشراء غير موجود.")
        self.assertEqual(translate_detail("Payment amount must be at least 0.01 EGP."), "مبلغ الدفعة لازم يكون 0.01 جنيه على الأقل.")
        # f-string details keep their values, and a status word is shown in Arabic
        for en, must in [
            ("Cannot receive purchase order with status 'received'.", ["مستلم"]),
            ("Cannot pay against purchase order PO-7: nothing was received on it (status 'ordered').", ["PO-7", "مطلوب"]),
            ("Payment exceeds what is still owed on PO-7 (12.50 EGP). Pay on account without a PO for the rest.", ["PO-7", "12.50"]),
            ("Settle the outstanding balance (300.00 EGP) before deactivating this supplier.", ["300.00"]),
            ("Batch is disposed; only active or recalled batches can be returned.", ["متلفة"]),
            ("Cannot receive 10 units; only 4 remaining on order.", ["10", "4"]),
            ("Lot L-9 is under an open recall and cannot be received.", ["L-9"]),
            ("Cannot cancel PO PO-3: 5.00 EGP was already paid to the supplier. Return the goods to the supplier instead so the credit is recorded.", ["PO-3", "5.00"]),
            ("Medicine #12 is inactive and cannot be ordered.", ["12"]),
        ]:
            out = translate_detail(en)
            self.assertNotEqual(out, en)
            self.assertTrue(_has_arabic(out), out)
            self.assertNotIn("{", out)
            for m in must:
                self.assertIn(m, out)

    def test_supplier_not_found_arabic_over_http(self):
        r = self.c.get("/api/suppliers/999999/statement", headers={**self.h["admin"], **AR})
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["detail"], "المورد غير موجود.")
        r = self.c.post("/api/purchases/999999/approve", headers={**self.h["admin"], **AR})
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["detail"], "أمر الشراء غير موجود.")


if __name__ == "__main__":
    unittest.main()


class TransferAndRecallRefusalsTests(unittest.TestCase):
    """#1791: the transfers screen answered in English on an Arabic screen, in the refusal a pharmacist reads most."""

    def test_insufficient_stock_on_a_transfer_is_arabic_with_its_numbers(self):
        out = translate_detail(
            "Insufficient non-expired stock (requested 9999 tablets, available 1610). Expired batches are blocked.")
        self.assertIn("9999", out)
        self.assertIn("1610", out)
        self.assertTrue(_has_arabic(out), out)
        self.assertNotIn("Insufficient", out)

    def test_the_same_refusal_without_the_unit_still_translates(self):
        out = translate_detail(
            "Insufficient non-expired stock (requested 9999, available 1610). Expired batches are blocked.")
        self.assertTrue(_has_arabic(out), out)

    def test_every_refusal_the_recall_screen_can_show_is_arabic(self):
        for en in ("Medicine not found.", "Batch number cannot be empty.", "This lot already has an open recall.",
                   "Recall not found.", "This recall is already closed.", "No medicine found matching this barcode."):
            out = translate_detail(en)
            self.assertTrue(_has_arabic(out), f"{en} -> {out}")


class ValidationAndStatusDefaultsTests(unittest.TestCase):
    """#2326: the 422 was built in Arabic without reading the request, and the framework's own sentences (a path
    that does not exist, a method that is not allowed) were never in the catalog at all. Both are the same bug in
    two places: a path that skipped the translation the rest of the envelope goes through."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.create_all(engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_422_is_english_when_nothing_asked_for_arabic(self):
        body = self.c.post("/api/auth/login", json={"username": "admin"}).json()
        self.assertNotIn("بيانات", body["detail"])
        self.assertEqual(body["errors"][0]["message"], "This field is required")

    def test_422_is_arabic_when_arabic_was_asked_for(self):
        r = self.c.post("/api/auth/login", json={"username": "admin"}, headers=AR)
        body = r.json()
        self.assertIn("بيانات غير صالحة", body["detail"])
        self.assertEqual(body["errors"][0]["message"], "هذا الحقل مطلوب")

    def test_a_path_that_does_not_exist_is_arabic_on_an_arabic_screen(self):
        r = self.c.get("/api/definitely-not-a-route", headers=AR)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["detail"], "الصفحة أو الطلب ده مش موجود.")

    def test_a_path_that_does_not_exist_stays_english_otherwise(self):
        r = self.c.get("/api/definitely-not-a-route")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["detail"], "Not Found")

    def test_a_method_that_is_not_allowed_is_arabic_on_an_arabic_screen(self):
        r = self.c.request("DELETE", "/api/health", headers=AR)
        self.assertEqual(r.status_code, 405)
        self.assertEqual(r.json()["detail"], "الطلب ده مش مسموح بالطريقة دي.")

    def test_every_status_default_the_framework_can_raise_answers_in_arabic(self):
        """The question is not whether a particular English sentence has a line next to it - that list is the
        library's, and it moves with the Python version (413 is "Request Entity Too Large" on one and "Content Too
        Large" on the next). The question is whether the pharmacist sees Arabic. Keyed by status, it always will."""
        from http import HTTPStatus

        from app.core.i18n import translate_status_default

        for code in (400, 401, 403, 404, 405, 406, 409, 410, 412, 413, 415, 422, 423, 428, 429, 500, 501, 502,
                     503, 504):
            english = HTTPStatus(code).phrase
            out = translate_status_default(code, english)
            self.assertTrue(_has_arabic(out), f"{code} {english} -> {out}")

    def test_a_sentence_a_router_wrote_is_not_treated_as_a_status_default(self):
        from app.core.i18n import translate_status_default

        self.assertEqual(translate_status_default(409, "Only the owner can do this."),
                         "Only the owner can do this.")

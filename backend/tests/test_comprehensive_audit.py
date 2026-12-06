"""
PharmaCore v1.0 — Comprehensive QA, Financial, Inventory, Concurrency, Security & Stress Test Suite.
Runs 100% against an ISOLATED temporary SQLite database (never touches backend/data/pharmacore.db).
"""
import concurrent.futures
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

# Set isolated temp DB BEFORE importing app modules
TEST_TMP_DIR = Path(tempfile.mkdtemp(prefix="pharmacore_qa_"))
TEST_DB_PATH = TEST_TMP_DIR / "test_pharmacore.db"
TEST_BACKUP_DIR = TEST_TMP_DIR / "backups"
TEST_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB_PATH.as_posix()}"

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.core.database as db_mod
import app.modules.platform.api.backup_api as backup_router_mod
from app.core.database import Base, SessionLocal, engine
from app.models import (
    AuditLog,
    Branch,
    Customer,
    Expense,
    Medicine,
    MedicineBatch,
    Notification,
    PurchaseOrder,
    PurchaseOrderItem,
    Sale,
    SaleItem,
    StockMovement,
    Supplier,
    User,
)
from app.modules.platform.seed import seed_database
from app.main import app
from app.core import clock

# Redirect backup paths strictly to temp directory so production backups are never touched
db_mod.DB_PATH = TEST_DB_PATH
db_mod.BACKUP_DIR = TEST_BACKUP_DIR
backup_router_mod.BACKUP_DIR = TEST_BACKUP_DIR

import asyncio
import uvicorn
import urllib.request
import urllib.error


class LiveTestServer:
    """Runs FastAPI in a background thread on an ephemeral local port against the isolated test DB."""

    def __init__(self, port: int = 8765):
        self.port = port
        self.base_url = f"http://127.0.0.1:{port}"
        self.server = None
        self.thread = None

    def start(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()

        config = uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="error")
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()

        for _ in range(40):
            try:
                status, _ = self.req("/api/health")
                if status == 200:
                    return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("Isolated test server failed to start")

    def stop(self):
        if self.server:
            self.server.should_exit = True
        if self.thread:
            self.thread.join(timeout=3)
        engine.dispose()

    def req(self, path: str, method: str = "GET", data=None, token: str | None = None, headers: dict | None = None):
        hdrs = dict(headers or {})
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        body = None
        if data is not None:
            if isinstance(data, bytes):
                body = data
            else:
                hdrs["Content-Type"] = "application/json"
                body = json.dumps(data).encode("utf-8")
        r = urllib.request.Request(self.base_url + path, data=body, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(r, timeout=15) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def login(self, username: str, password: str) -> str:
        st, body = self.req("/api/auth/login", "POST", {"username": username, "password": password})
        assert st == 200, f"Login failed for {username}: {st} {body}"
        return json.loads(body)["access_token"]


SERVER = LiveTestServer(port=8765)


class ComprehensivePharmacyAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        SERVER.start()
        cls.admin_tok = SERVER.login("admin", "admin123")
        cls.pharma_tok = SERVER.login("pharmacist", "pharma123")
        cls.cashier_tok = SERVER.login("cashier", "cash123")
        cls.inv_tok = SERVER.login("inventory", "inv123")
        shift_status, shift_body = SERVER.req(
            "/api/shifts/open", "POST", {"branch_id": 1, "opening_cash": 0}, token=cls.admin_tok
        )
        assert shift_status == 200, f"Open shift failed: {shift_body}"

    @classmethod
    def tearDownClass(cls):
        SERVER.stop()
        shutil.rmtree(TEST_TMP_DIR, ignore_errors=True)

    # =========================================================================
    # SECTION 1: CRITICAL TEST — NEW PURCHASE PRICE & MULTI-BATCH FEFO / COGS
    # =========================================================================
    def test_01_panadol_new_purchase_price_multi_batch_fefo_cogs(self):
        """
        Scenario:
        - Medicine: Panadol Test
        - Batch 1: 100 boxes @ purchase 50 EGP, selling 60 EGP, exp 2027-06-01
        - Batch 2: 50 boxes @ purchase 55 EGP, exp 2028-01-01
        Verify separate batches, historical preservation, COGS across multi-batch sale, FEFO order.
        """
        st, body = SERVER.req(
            "/api/medicines",
            "POST",
            {
                "name_en": "Panadol Audit 500",
                "name_ar": "بنادول اختبار 500",
                "barcode": "6229990001001",
                "category": "Analgesics",
                "purchase_price": 50.0,
                "selling_price": 60.0,
                "min_stock": 10,
                "initial_quantity": 100,
                "batch_number": "PAN-OLD-50",
                "expiry_date": "2027-06-01",
                "branch_id": 1,
            },
            token=self.admin_tok,
        )
        self.assertEqual(st, 200, body)
        med = json.loads(body)
        med_id = med["id"]

        # Create PO for Batch 2 at new purchase price 55 EGP
        st, po_body = SERVER.req(
            "/api/purchases",
            "POST",
            {
                "supplier_id": 1,
                "branch_id": 1,
                "notes": "Price increase test",
                "items": [{"medicine_id": med_id, "quantity_ordered": 50, "unit_cost": 55.0}],
            },
            token=self.admin_tok,
        )
        self.assertEqual(st, 200, po_body)
        po_id = json.loads(po_body)["id"]

        # Fetch PO item id
        pos = json.loads(SERVER.req("/api/purchases", token=self.admin_tok)[1])
        po = next(p for p in pos if p["id"] == po_id)
        po_item_id = po["items"][0]["id"]

        # Receive Batch 2
        st, rec_body = SERVER.req(
            f"/api/purchases/{po_id}/receive",
            "POST",
            {
                "items": [
                    {
                        "item_id": po_item_id,
                        "quantity_received": 50,
                        "batch_number": "PAN-NEW-55",
                        "expiry_date": "2028-01-01",
                    }
                ]
            },
            token=self.admin_tok,
        )
        self.assertEqual(st, 200, rec_body)
        rec_json = json.loads(rec_body)

        # Check 1 & 2 & 3: Separate batches preserved with distinct purchase prices
        med_after = json.loads(SERVER.req(f"/api/medicines/barcode/6229990001001?branch_id=1", token=self.admin_tok)[1])
        self.assertEqual(len(med_after["batches"]), 2)
        b_old = next(b for b in med_after["batches"] if b["batch_number"] == "PAN-OLD-50")
        b_new = next(b for b in med_after["batches"] if b["batch_number"] == "PAN-NEW-55")
        self.assertEqual(b_old["quantity"], 100)
        self.assertEqual(b_old["purchase_price"], 50.0)
        self.assertEqual(b_old["expiry_date"], "2027-06-01")
        self.assertEqual(b_new["quantity"], 50)
        self.assertEqual(b_new["purchase_price"], 55.0)
        self.assertEqual(b_new["expiry_date"], "2028-01-01")

        # Check 4: System flags price change alert / prompt metadata on PO receipt
        self.assertIn("price_changes", rec_json, "PO receipt must alert admin when purchase price changes!")
        self.assertTrue(len(rec_json["price_changes"]) >= 1)

        # Check 9, 10, 12: Multi-batch FEFO sale of 120 boxes -> 100 @ 50 + 20 @ 55 = COGS 6100.00!
        st, sale_body = SERVER.req(
            "/api/sales",
            "POST",
            {
                "branch_id": 1,
                "items": [{"medicine_id": med_id, "quantity": 120}],
                "payment_method": "cash",
                "amount_paid": 7200.0,
            },
            token=self.admin_tok,
        )
        self.assertEqual(st, 200, sale_body)
        sale = json.loads(sale_body)
        self.assertEqual(len(sale["items"]), 2, "Sale should split across 2 FEFO batches")
        self.assertEqual(sale["items"][0]["batch_number"], "PAN-OLD-50")
        self.assertEqual(sale["items"][0]["quantity"], 100)
        self.assertEqual(sale["items"][1]["batch_number"], "PAN-NEW-55")
        self.assertEqual(sale["items"][1]["quantity"], 20)
        # Exact COGS = 100*50 + 20*55 = 6100.00; Revenue = 120*60 = 7200.00; Gross Profit = 1100.00
        self.assertEqual(sale["total_cost"], 6100.0)
        self.assertEqual(sale["total_amount"], 7200.0)
        self.assertEqual(sale["profit"], 1100.0)

        # Verify remaining stock is 30 boxes strictly in PAN-NEW-55
        med_post = json.loads(SERVER.req("/api/medicines/barcode/6229990001001?branch_id=1", token=self.admin_tok)[1])
        self.assertEqual(med_post["available_quantity"], 30)

    def test_02_expired_batch_strictly_blocked_at_pos(self):
        st, body = SERVER.req(
            "/api/medicines",
            "POST",
            {
                "name_en": "Expired Only Drug",
                "name_ar": "دواء منتهي",
                "barcode": "6229990001002",
                "purchase_price": 20.0,
                "selling_price": 30.0,
                "initial_quantity": 0,
            },
            token=self.admin_tok,
        )
        med_id = json.loads(body)["id"]
        # Add an expired batch via batch API -> should either be rejected or marked expired & unsellable
        SERVER.req(
            "/api/medicines/batches",
            "POST",
            {
                "medicine_id": med_id,
                "branch_id": 1,
                "batch_number": "EXP-TEST-01",
                "expiry_date": (clock.today() - timedelta(days=5)).isoformat(),
                "quantity": 10,
                "purchase_price": 20.0,
            },
            token=self.admin_tok,
        )
        st, body = SERVER.req(
            "/api/sales",
            "POST",
            {
                "branch_id": 1,
                "items": [{"medicine_id": med_id, "quantity": 1}],
                "payment_method": "cash",
                "amount_paid": 30.0,
            },
            token=self.admin_tok,
        )
        self.assertEqual(st, 400, f"Expired batch MUST be blocked at POS! Got {st}: {body}")

    # =========================================================================
    # SECTION 2: CONCURRENCY, RACE CONDITIONS & IDEMPOTENCY
    # =========================================================================
    def test_03_concurrent_last_unit_sale_no_negative_stock(self):
        """Two employees attempt to sell the LAST 1 unit simultaneously."""
        st, body = SERVER.req(
            "/api/medicines",
            "POST",
            {
                "name_en": "Last Unit Race Drug",
                "name_ar": "دواء السباق",
                "barcode": "6229990001003",
                "purchase_price": 40.0,
                "selling_price": 60.0,
                "initial_quantity": 1,
                "batch_number": "RACE-1",
                "expiry_date": "2028-05-01",
                "branch_id": 1,
            },
            token=self.admin_tok,
        )
        med_id = json.loads(body)["id"]

        barrier = threading.Barrier(4)

        def try_buy(idx):
            barrier.wait()
            return SERVER.req(
                "/api/sales",
                "POST",
                {
                    "branch_id": 1,
                    "items": [{"medicine_id": med_id, "quantity": 1}],
                    "payment_method": "cash",
                    "amount_paid": 60.0,
                },
                token=self.admin_tok if idx % 2 == 0 else self.pharma_tok,
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            results = list(ex.map(try_buy, range(4)))

        successes = [r for r in results if r[0] == 200]
        server_errors = [r for r in results if r[0] >= 500]
        self.assertEqual(len(server_errors), 0, f"Server 500 during concurrency: {server_errors}")
        self.assertEqual(len(successes), 1, f"Expected exactly 1 sale of last unit, got {len(successes)}: {results}")

        med_after = json.loads(SERVER.req("/api/medicines/barcode/6229990001003?branch_id=1", token=self.admin_tok)[1])
        self.assertEqual(med_after["available_quantity"], 0, "Stock must be exactly 0, never negative!")
        for b in med_after["batches"]:
            self.assertGreaterEqual(b["quantity"], 0, "Batch quantity became negative!")

    def test_04_concurrent_distinct_sales_unique_invoice_numbers(self):
        """6 simultaneous checkouts must NEVER collide on invoice_number or raise 500."""
        st, body = SERVER.req(
            "/api/medicines",
            "POST",
            {
                "name_en": "Bulk Concurrent Drug",
                "name_ar": "دواء تزامن",
                "barcode": "6229990001004",
                "purchase_price": 10.0,
                "selling_price": 20.0,
                "initial_quantity": 50,
                "batch_number": "CONC-50",
                "expiry_date": "2028-06-01",
                "branch_id": 1,
            },
            token=self.admin_tok,
        )
        med_id = json.loads(body)["id"]

        barrier = threading.Barrier(6)

        def sell_one(_):
            barrier.wait()
            return SERVER.req(
                "/api/sales",
                "POST",
                {
                    "branch_id": 1,
                    "items": [{"medicine_id": med_id, "quantity": 1}],
                    "payment_method": "cash",
                    "amount_paid": 20.0,
                },
                token=self.admin_tok,
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            results = list(ex.map(sell_one, range(6)))

        statuses = [r[0] for r in results]
        self.assertTrue(all(s == 200 for s in statuses), f"Concurrent sales failed (likely invoice_number collision): {results}")
        invoices = [json.loads(r[1])["invoice_number"] for r in results]
        self.assertEqual(len(set(invoices)), 6, f"Duplicate invoice numbers generated: {invoices}")
        med_after = json.loads(SERVER.req("/api/medicines/barcode/6229990001004?branch_id=1", token=self.admin_tok)[1])
        self.assertEqual(med_after["available_quantity"], 44)

    def test_05_concurrent_double_refund_prevented(self):
        """Two employees attempt to refund the SAME sale at the exact same moment."""
        st, body = SERVER.req(
            "/api/medicines",
            "POST",
            {
                "name_en": "Double Refund Drug",
                "name_ar": "دواء استرداد",
                "barcode": "6229990001005",
                "purchase_price": 30.0,
                "selling_price": 50.0,
                "initial_quantity": 10,
                "batch_number": "REF-10",
                "expiry_date": "2028-07-01",
                "branch_id": 1,
            },
            token=self.admin_tok,
        )
        med_id = json.loads(body)["id"]
        sale = json.loads(
            SERVER.req(
                "/api/sales",
                "POST",
                {"branch_id": 1, "items": [{"medicine_id": med_id, "quantity": 3}], "payment_method": "cash", "amount_paid": 150.0},
                token=self.admin_tok,
            )[1]
        )
        sale_id = sale["id"]

        barrier = threading.Barrier(4)

        def try_refund(_):
            barrier.wait()
            return SERVER.req(f"/api/sales/{sale_id}/refund", "POST", {}, token=self.admin_tok)

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            results = list(ex.map(try_refund, range(4)))

        successes = [r for r in results if r[0] == 200]
        self.assertEqual(len(successes), 1, f"Double refund occurred! {results}")
        med_after = json.loads(SERVER.req("/api/medicines/barcode/6229990001005?branch_id=1", token=self.admin_tok)[1])
        self.assertEqual(med_after["available_quantity"], 10, "Stock was over-restored due to double refund!")

    def test_06_idempotency_key_prevents_duplicate_checkout_on_retry(self):
        """Network disconnects after server commits; client retries with same Idempotency-Key."""
        st, body = SERVER.req(
            "/api/medicines",
            "POST",
            {
                "name_en": "Idempotency Drug",
                "name_ar": "دواء تكرار",
                "barcode": "6229990001006",
                "purchase_price": 25.0,
                "selling_price": 40.0,
                "initial_quantity": 10,
                "batch_number": "IDEMP-10",
                "expiry_date": "2028-08-01",
                "branch_id": 1,
            },
            token=self.admin_tok,
        )
        med_id = json.loads(body)["id"]
        idem_key = "pos-retry-key-998877"
        payload = {"branch_id": 1, "items": [{"medicine_id": med_id, "quantity": 2}], "payment_method": "card", "amount_paid": 80.0}

        st1, b1 = SERVER.req("/api/sales", "POST", payload, token=self.admin_tok, headers={"Idempotency-Key": idem_key})
        st2, b2 = SERVER.req("/api/sales", "POST", payload, token=self.admin_tok, headers={"Idempotency-Key": idem_key})
        self.assertEqual(st1, 200)
        self.assertEqual(st2, 200)
        self.assertEqual(json.loads(b1)["invoice_number"], json.loads(b2)["invoice_number"], "Retry created a duplicate invoice!")
        med_after = json.loads(SERVER.req("/api/medicines/barcode/6229990001006?branch_id=1", token=self.admin_tok)[1])
        self.assertEqual(med_after["available_quantity"], 8, "Retry deducted stock twice!")

    # =========================================================================
    # SECTION 3: SECURITY & RBAC BYPASS TESTS
    # =========================================================================
    def test_07_cashier_cannot_bypass_discount_cap_via_item_discount(self):
        """CRITICAL RBAC BUG: Cashier attempts to apply 90% item-level discount while keeping invoice discount=0."""
        meds = json.loads(SERVER.req("/api/medicines?branch_id=1", token=self.cashier_tok)[1])
        m = next(x for x in meds if x["available_quantity"] >= 2 and x["selling_price"] >= 50)
        st, body = SERVER.req(
            "/api/sales",
            "POST",
            {
                "branch_id": 1,
                "items": [{"medicine_id": m["id"], "quantity": 1, "discount_amount": round(m["selling_price"] * 0.9, 2)}],
                "discount_amount": 0.0,
                "payment_method": "cash",
                "amount_paid": m["selling_price"],
            },
            token=self.cashier_tok,
        )
        self.assertEqual(st, 403, f"SECURITY BUG: Cashier bypassed 10% discount limit using item-level discount! Status={st}, Body={body}")

    def test_08_cashier_cannot_zero_out_customer_debt_balance(self):
        """CRITICAL RBAC BUG: Cashier attempts PUT /api/customers/{id} to erase customer's debt_balance."""
        # The demo opens every customer card at zero: a balance with no document behind it is exactly what makes
        # the trial balance disagree with the cards, so the seed does not write one. This test makes its own debt
        # the legitimate way - a credit sale at the till - and then tries to erase it.
        db = SessionLocal()
        try:
            med = (
                db.query(Medicine.id)
                .join(MedicineBatch, MedicineBatch.medicine_id == Medicine.id)
                .filter(MedicineBatch.branch_id == 1, MedicineBatch.quantity > 0,
                        MedicineBatch.status == "active", MedicineBatch.expiry_date > date.today())
                .order_by(Medicine.id.asc())
                .first()
            )
        finally:
            db.close()
        self.assertIsNotNone(med, "the audit database needs at least one medicine on the shelf at branch 1")
        st, body = SERVER.req("/api/customers", "POST", {
            "name_en": "Audit Debtor", "name_ar": "مدين", "phone": "01000000987", "address": "Cairo",
        }, token=self.admin_tok)
        self.assertEqual(st, 200, body)
        debtor_id = json.loads(body)["id"]
        st, body = SERVER.req("/api/sales", "POST", {
            "branch_id": 1, "customer_id": debtor_id, "payment_method": "credit", "amount_paid": 0.0,
            "items": [{"medicine_id": med[0], "quantity": 1}],
        }, token=self.admin_tok)
        self.assertEqual(st, 200, body)
        custs = json.loads(SERVER.req("/api/customers", token=self.admin_tok)[1])
        debtor = next(c for c in custs if c["id"] == debtor_id)
        orig_debt = debtor["debt_balance"]
        self.assertGreater(orig_debt, 0, "the credit sale above is what puts a balance on this card")

        st, body = SERVER.req(
            f"/api/customers/{debtor['id']}",
            "PUT",
            {"debt_balance": 0.0},
            token=self.cashier_tok,
        )
        # Either 403 or debt_balance MUST remain unchanged
        custs_after = json.loads(SERVER.req("/api/customers", token=self.admin_tok)[1])
        debtor_after = next(c for c in custs_after if c["id"] == debtor["id"])
        self.assertEqual(
            debtor_after["debt_balance"],
            orig_debt,
            f"SECURITY BUG: Cashier erased customer debt from {orig_debt} to {debtor_after['debt_balance']}!",
        )

    def test_09_sql_injection_and_csv_formula_injection_protection(self):
        # SQLi attempt in medicine search
        sqli = "' OR 1=1; DROP TABLE medicines; --"
        st, _ = SERVER.req(f"/api/medicines?search={urllib.request.quote(sqli)}", token=self.admin_tok)
        self.assertEqual(st, 200)
        meds_after = json.loads(SERVER.req("/api/medicines", token=self.admin_tok)[1])
        self.assertGreater(len(meds_after), 10)

        # CSV formula injection test
        st, body = SERVER.req(
            "/api/medicines",
            "POST",
            {
                "name_en": "=CMD|' /C calc'!A0",
                "name_ar": "اختبار حقن",
                "barcode": "6229990001009",
                "purchase_price": 10.0,
                "selling_price": 20.0,
            },
            token=self.admin_tok,
        )
        self.assertEqual(st, 200)
        st_csv, csv_bytes = SERVER.req("/api/medicines/export/csv", token=self.admin_tok)
        csv_text = csv_bytes.decode("utf-8-sig")
        self.assertNotIn(",=CMD|", csv_text, "SECURITY BUG: Unescaped Excel formula injection in CSV export!")

    def test_10_login_rate_limiting_blocks_brute_force(self):
        """Repeated failed logins for same username should be throttled (429)."""
        statuses = []
        for _ in range(8):
            st, _ = SERVER.req("/api/auth/login", "POST", {"username": "bruteforce_target", "password": "wrong"})
            statuses.append(st)
        self.assertIn(429, statuses, f"SECURITY BUG: No brute-force rate limiting on /api/auth/login! Got {statuses}")

    # =========================================================================
    # SECTION 4: FINANCIAL, REFUND CREDIT, SUPPLIER & NOTIFICATION ACCURACY
    # =========================================================================
    def test_11_credit_sale_refund_reverses_customer_debt(self):
        """Refunding a credit sale MUST reverse the customer's debt_balance."""
        custs = json.loads(SERVER.req("/api/customers", token=self.admin_tok)[1])
        cust = custs[0]
        orig_debt = cust["debt_balance"]
        meds = json.loads(SERVER.req("/api/medicines?branch_id=1", token=self.admin_tok)[1])
        m = next(x for x in meds if x["available_quantity"] >= 2)

        st, sb = SERVER.req(
            "/api/sales",
            "POST",
            {
                "branch_id": 1,
                "customer_id": cust["id"],
                "items": [{"medicine_id": m["id"], "quantity": 1}],
                "payment_method": "credit",
                "amount_paid": 0.0,
            },
            token=self.admin_tok,
        )
        self.assertEqual(st, 200, sb)
        sale = json.loads(sb)

        # Refund it
        st_r, _ = SERVER.req(f"/api/sales/{sale['id']}/refund", "POST", {}, token=self.admin_tok)
        self.assertEqual(st_r, 200)

        cust_after = next(c for c in json.loads(SERVER.req("/api/customers", token=self.admin_tok)[1]) if c["id"] == cust["id"])
        self.assertAlmostEqual(
            cust_after["debt_balance"],
            orig_debt,
            places=2,
            msg=f"FINANCIAL BUG: Refunding credit sale did not reverse customer debt! Expected {orig_debt}, got {cust_after['debt_balance']}",
        )

    def test_12_duplicate_low_stock_notification_spam_prevented(self):
        """Selling low-stock item 3 times should NOT create 3 identical unread low-stock alerts."""
        st, body = SERVER.req(
            "/api/medicines",
            "POST",
            {
                "name_en": "Low Stock Spam Drug",
                "name_ar": "دواء تنبيه",
                "barcode": "6229990001012",
                "purchase_price": 10.0,
                "selling_price": 20.0,
                "min_stock": 10,
                "initial_quantity": 8,
                "batch_number": "SPAM-8",
                "expiry_date": "2028-09-01",
                "branch_id": 1,
            },
            token=self.admin_tok,
        )
        med_id = json.loads(body)["id"]
        for _ in range(3):
            SERVER.req(
                "/api/sales",
                "POST",
                {"branch_id": 1, "items": [{"medicine_id": med_id, "quantity": 1}], "payment_method": "cash", "amount_paid": 20.0},
                token=self.admin_tok,
            )
        notifs = json.loads(SERVER.req("/api/notifications", token=self.admin_tok)[1])
        matching = [n for n in notifs if "Low Stock Spam Drug" in n["title_en"] and not n["is_read"]]
        self.assertEqual(len(matching), 1, f"BUG: Duplicate low-stock notifications created ({len(matching)} copies)!")

    def test_13_dashboard_today_sales_matches_fresh_sale_immediately(self):
        """A sale made RIGHT NOW must immediately increment Dashboard 'total_sales_today' and 'transactions_today'."""
        before = json.loads(SERVER.req("/api/dashboard/summary?branch_id=1", token=self.admin_tok)[1])["kpis"]
        meds = json.loads(SERVER.req("/api/medicines?branch_id=1", token=self.admin_tok)[1])
        m = next(x for x in meds if x["available_quantity"] >= 1)
        st, sb = SERVER.req(
            "/api/sales",
            "POST",
            {"branch_id": 1, "items": [{"medicine_id": m["id"], "quantity": 1}], "payment_method": "cash", "amount_paid": m["selling_price"]},
            token=self.admin_tok,
        )
        self.assertEqual(st, 200)
        after = json.loads(SERVER.req("/api/dashboard/summary?branch_id=1", token=self.admin_tok)[1])["kpis"]
        self.assertEqual(
            after["transactions_today"],
            before["transactions_today"] + 1,
            f"TIMEZONE BUG: Fresh sale did not count in transactions_today! Before={before['transactions_today']}, After={after['transactions_today']}",
        )

    def test_14_partial_po_receipt_and_overreceive_validation(self):
        """Receiving only part of a PO must set status='partial' (not 'received'), and over-receiving must be rejected."""
        meds = json.loads(SERVER.req("/api/medicines", token=self.admin_tok)[1])
        m = meds[0]
        st, po_b = SERVER.req(
            "/api/purchases",
            "POST",
            {"supplier_id": 1, "branch_id": 1, "items": [{"medicine_id": m["id"], "quantity_ordered": 20, "unit_cost": m["purchase_price"]}]},
            token=self.admin_tok,
        )
        po_id = json.loads(po_b)["id"]
        po = next(p for p in json.loads(SERVER.req("/api/purchases", token=self.admin_tok)[1]) if p["id"] == po_id)
        item_id = po["items"][0]["id"]

        # Partial receive 8 of 20
        st_part, _ = SERVER.req(
            f"/api/purchases/{po_id}/receive",
            "POST",
            {"items": [{"item_id": item_id, "quantity_received": 8, "batch_number": "PART-8", "expiry_date": "2028-10-01"}]},
            token=self.admin_tok,
        )
        self.assertEqual(st_part, 200)
        po_mid = next(p for p in json.loads(SERVER.req("/api/purchases", token=self.admin_tok)[1]) if p["id"] == po_id)
        self.assertEqual(po_mid["status"], "partial", f"BUG: Partial receipt marked PO as '{po_mid['status']}' instead of 'partial'!")

        # Attempt to over-receive (remaining is 12, try receiving 15)
        st_over, _ = SERVER.req(
            f"/api/purchases/{po_id}/receive",
            "POST",
            {"items": [{"item_id": item_id, "quantity_received": 15, "batch_number": "OVER-15", "expiry_date": "2028-10-01"}]},
            token=self.admin_tok,
        )
        self.assertEqual(st_over, 400, "BUG: Over-receiving PO quantity beyond ordered amount was allowed!")

    def test_15_backup_restore_creates_pre_restore_safety_snapshot(self):
        """Restoring a backup MUST first create a safety backup of the current DB."""
        st, bk = SERVER.req("/api/security/backup", "POST", {}, token=self.admin_tok)
        self.assertEqual(st, 200)
        fname = json.loads(bk)["filename"]
        before_count = len(json.loads(SERVER.req("/api/security/backups", token=self.admin_tok)[1]))

        # Restore requires the exact filename echoed back as confirmation.
        st_r, r_body = SERVER.req(f"/api/security/restore/{fname}", "POST", {}, token=self.admin_tok)
        self.assertEqual(st_r, 409, r_body)
        st_r, r_body = SERVER.req(f"/api/security/restore/{fname}", "POST", {"confirm": fname}, token=self.admin_tok)
        self.assertEqual(st_r, 200, r_body)
        # A restore ends every earlier session: sign in again for the tests that follow.
        type(self).admin_tok = SERVER.login("admin", "admin123")
        after_count = len(json.loads(SERVER.req("/api/security/backups", token=self.admin_tok)[1]))
        self.assertGreater(after_count, before_count, "BUG: Restore overwrote live DB without creating a pre-restore safety backup!")

    def test_16_inventory_adjustment_blocks_adding_to_disposed_or_expired_batch(self):
        """Cannot add stock (adjustment_in) onto a disposed or expired batch."""
        exp_data = json.loads(SERVER.req("/api/expirations", token=self.admin_tok)[1])
        exp_batch = exp_data["buckets"]["expired"][0]
        st, body = SERVER.req(
            "/api/inventory/adjust",
            "POST",
            {
                "medicine_id": exp_batch["medicine_id"],
                "batch_id": exp_batch["id"],
                "branch_id": 1,
                "movement_type": "adjustment_in",
                "quantity": 5,
                "reason": "Should fail on expired batch",
            },
            token=self.admin_tok,
        )
        self.assertEqual(st, 400, f"BUG: System allowed adding stock to an expired batch! Status={st} {body}")

    def test_17_stress_and_performance_benchmark(self):
        """Insert 500 extra medicines + batches and measure API response times under 10 concurrent clients."""
        db = SessionLocal()
        try:
            today = clock.today()
            new_meds = []
            for i in range(500):
                new_meds.append(
                    Medicine(
                        name_en=f"StressMed {i}",
                        name_ar=f"دواء ضغط {i}",
                        active_ingredient=f"Compound-{i % 40}",
                        barcode=f"622888{i:07d}",
                        category="General",
                        purchase_price=30.0 + (i % 50),
                        selling_price=45.0 + (i % 50),
                        min_stock=10,
                    )
                )
            db.add_all(new_meds)
            db.flush()
            db.add_all(
                [
                    MedicineBatch(
                        medicine_id=m.id,
                        branch_id=1,
                        batch_number=f"STR-{m.id}",
                        expiry_date=today + timedelta(days=300),
                        quantity=25,
                        initial_quantity=25,
                        purchase_price=m.purchase_price,
                        status="active",
                    )
                    for m in new_meds
                ]
            )
            db.commit()
        finally:
            db.close()

        # Measure barcode lookup, full medicine list, and 10-client concurrent dashboard hits
        t0 = time.perf_counter()
        st, _ = SERVER.req("/api/medicines/barcode/6228880000250", token=self.admin_tok)
        barcode_ms = (time.perf_counter() - t0) * 1000
        self.assertEqual(st, 200)

        t1 = time.perf_counter()
        st, body = SERVER.req("/api/medicines?branch_id=1", token=self.admin_tok)
        list_ms = (time.perf_counter() - t1) * 1000
        self.assertEqual(st, 200)
        med_count = len(json.loads(body))

        t2 = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
            dash_results = list(ex.map(lambda _: SERVER.req("/api/dashboard/summary", token=self.admin_tok)[0], range(10)))
        concurrent_10_ms = (time.perf_counter() - t2) * 1000
        self.assertTrue(all(s == 200 for s in dash_results))

        print(
            f"\n[PERF BENCHMARK] medicines={med_count} | barcode_lookup={barcode_ms:.1f}ms | "
            f"list_all_meds={list_ms:.1f}ms | 10_concurrent_dashboards={concurrent_10_ms:.1f}ms"
        )

    def test_18_admin_accept_and_reject_selling_price_update_preserves_old_batch_price(self):
        """Verify admin accepting new default selling price leaves old batch historical price untouched, and batch_price policy works."""
        st, b = SERVER.req(
            "/api/medicines",
            "POST",
            {
                "name_en": "Price Policy Med",
                "name_ar": "دواء تسعير",
                "barcode": "6229990001018",
                "purchase_price": 50.0,
                "selling_price": 60.0,
                "initial_quantity": 10,
                "batch_number": "POL-OLD",
                "expiry_date": "2027-06-01",
                "branch_id": 1,
            },
            token=self.admin_tok,
        )
        med_id = json.loads(b)["id"]

        # Create PO at 55 EGP and receive WITH update_default_selling_price=True -> 68 EGP
        po_id = json.loads(
            SERVER.req(
                "/api/purchases",
                "POST",
                {"supplier_id": 1, "branch_id": 1, "items": [{"medicine_id": med_id, "quantity_ordered": 10, "unit_cost": 55.0}]},
                token=self.admin_tok,
            )[1]
        )["id"]
        po = next(p for p in json.loads(SERVER.req("/api/purchases", token=self.admin_tok)[1]) if p["id"] == po_id)
        st_rec, rec_b = SERVER.req(
            f"/api/purchases/{po_id}/receive",
            "POST",
            {
                "items": [
                    {
                        "item_id": po["items"][0]["id"],
                        "quantity_received": 10,
                        "batch_number": "POL-NEW",
                        "expiry_date": "2028-01-01",
                        "update_default_selling_price": True,
                        "new_default_selling_price": 68.0,
                    }
                ]
            },
            token=self.admin_tok,
        )
        self.assertEqual(st_rec, 200, rec_b)
        rec = json.loads(rec_b)
        self.assertTrue(rec["price_changes"][0]["updated_default_selling_price"])

        med_now = json.loads(SERVER.req("/api/medicines/barcode/6229990001018?branch_id=1", token=self.admin_tok)[1])
        self.assertEqual(med_now["selling_price"], 68.0)
        b_old = next(x for x in med_now["batches"] if x["batch_number"] == "POL-OLD")
        b_new = next(x for x in med_now["batches"] if x["batch_number"] == "POL-NEW")
        # Historical old batch retains 50 cost / 60 sell; new batch has 55 cost / 68 sell
        self.assertEqual(b_old["purchase_price"], 50.0)
        self.assertEqual(b_old["selling_price"], 60.0)
        self.assertEqual(b_new["purchase_price"], 55.0)
        self.assertEqual(b_new["selling_price"], 68.0)

        # Switch pricing_policy to batch_price and sell 12 units (10 @ 60 + 2 @ 68 = 736 EGP, COGS = 10*50 + 2*55 = 610 EGP)
        SERVER.req("/api/settings", "PUT", {"settings": {"pricing_policy": "batch_price"}}, token=self.admin_tok)
        st_s, sb = SERVER.req(
            "/api/sales",
            "POST",
            {"branch_id": 1, "items": [{"medicine_id": med_id, "quantity": 12}], "payment_method": "cash", "amount_paid": 736.0},
            token=self.admin_tok,
        )
        SERVER.req("/api/settings", "PUT", {"settings": {"pricing_policy": "default_price"}}, token=self.admin_tok)
        self.assertEqual(st_s, 200, sb)
        sale = json.loads(sb)
        self.assertEqual(sale["total_amount"], 736.0)
        self.assertEqual(sale["total_cost"], 610.0)
        self.assertEqual(sale["profit"], 126.0)

    def test_19_po_cancel_blocked_after_stock_sold_and_decimal_precision(self):
        """PO cannot be cancelled after any stock from its batch is sold; Decimal arithmetic has zero float drift."""
        st, b = SERVER.req(
            "/api/medicines",
            "POST",
            {
                "name_en": "Decimal Precision Med",
                "name_ar": "دواء دقة عشري",
                "barcode": "6229990001019",
                "purchase_price": 19.99,
                "selling_price": 33.33,
                "initial_quantity": 0,
            },
            token=self.admin_tok,
        )
        med_id = json.loads(b)["id"]
        po_id = json.loads(
            SERVER.req(
                "/api/purchases",
                "POST",
                {"supplier_id": 1, "branch_id": 1, "items": [{"medicine_id": med_id, "quantity_ordered": 5, "unit_cost": 19.99}]},
                token=self.admin_tok,
            )[1]
        )["id"]
        po = next(p for p in json.loads(SERVER.req("/api/purchases", token=self.admin_tok)[1]) if p["id"] == po_id)
        SERVER.req(
            f"/api/purchases/{po_id}/receive",
            "POST",
            {"items": [{"item_id": po["items"][0]["id"], "quantity_received": 5, "batch_number": "DEC-5", "expiry_date": "2028-12-01"}]},
            token=self.admin_tok,
        )
        # Sell 3 units: 3 * 33.33 = 99.99, COGS = 3 * 19.99 = 59.97, Profit = 40.02 exact
        st_s, sb = SERVER.req(
            "/api/sales",
            "POST",
            {"branch_id": 1, "items": [{"medicine_id": med_id, "quantity": 3}], "payment_method": "cash", "amount_paid": 100.0},
            token=self.admin_tok,
        )
        self.assertEqual(st_s, 200, sb)
        sale = json.loads(sb)
        self.assertEqual(sale["total_amount"], 99.99)
        self.assertEqual(sale["total_cost"], 59.97)
        self.assertEqual(sale["profit"], 40.02)
        self.assertEqual(sale["change_amount"], 0.01)

        # Now try canceling the PO -> MUST fail with 400 because 3 units were already sold!
        st_c, _ = SERVER.req(f"/api/purchases/{po_id}/cancel", "POST", {}, token=self.admin_tok)
        self.assertEqual(st_c, 400, "Canceling PO after selling its stock MUST be blocked!")

    def test_20_concurrent_20_clients_stress(self):
        """20 simultaneous client threads hitting barcode lookup + medicine search + dashboard."""
        t0 = time.perf_counter()
        def worker(i):
            if i % 3 == 0:
                return SERVER.req("/api/medicines/barcode/6228880000100", token=self.admin_tok)[0]
            elif i % 3 == 1:
                return SERVER.req("/api/medicines?search=StressMed&branch_id=1", token=self.admin_tok)[0]
            else:
                return SERVER.req("/api/dashboard/summary?branch_id=1", token=self.admin_tok)[0]

        with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
            results = list(ex.map(worker, range(20)))
        elapsed = (time.perf_counter() - t0) * 1000
        self.assertTrue(all(r == 200 for r in results), f"20-client concurrency errors: {results}")
        print(f"\n[STRESS 20 CLIENTS] 20 simultaneous mixed requests completed in {elapsed:.1f}ms (all HTTP 200)")


if __name__ == "__main__":
    unittest.main(verbosity=2)

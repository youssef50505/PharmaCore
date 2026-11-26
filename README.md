# PharmaCore — Complete Pharmacy Management System (v1.0)

Full-stack bilingual (**Arabic RTL / English LTR**, **EGP** currency) Pharmacy Management System built with **FastAPI + SQLAlchemy (SQLite / PostgreSQL-ready)** and **React + TypeScript + Tailwind CSS**.

## Modules Included (v1.0 — Core Pharmacy Suite)
1. **Dashboard** — Today's Sales, Gross Profit, Transactions, Stock Valuation, Low-Stock & Expiry Alerts, Daily/Weekly/Monthly Sales Charts, Best-Selling Medicines, Recent Transactions.
2. **Medicine Management** — Full bilingual medicine profiles (AR/EN name, active ingredient, barcode, category, dosage form, strength, buy/sell price, margin, Rx flag, storage), Batch tracking, CSV Import/Export, Movement History.
3. **Point of Sale (POS)** — Barcode scanner support, automatic **FEFO (First Expired, First Out)** batch allocation, strict expired-batch blocking, discounts with role caps, loyalty points redemption, Cash/Card/InstaPay/Wallet/Credit payments, printable bilingual receipts & PDF download, authorized refunds.
4. **Inventory Management** — Live valuation (Cost vs Retail vs Margin), Stock Adjustments / Damage write-offs, Physical Stocktake with variance calculation, Automatic Reorder Suggestions, Movement Ledger.
5. **Expiration Date Management (FEFO)** — Expired (blocked), Critical (≤30d), Warning (31–90d), Safe (>90d) buckets, Dispose & Return-to-Supplier workflows, PDF report.
6. **Suppliers & Purchasing** — Supplier directory & payables, Purchase Orders, Receive PO into FEFO batches, Supplier Payments.
7. **Customer & Patient Management** — Profiles, loyalty points, refill reminders, role-protected clinical notes (allergies & chronic conditions), purchase history.
8. **Financial Management** — P&L summary (Revenue, COGS, Gross Profit, Operating Expenses, Net Profit), Payment method breakdown, Expense recording, Supplier & Customer debts.
9. **Employees & Shifts** — RBAC (`admin` owner, `shift_manager`, `pharmacist`, `assistant`, `cashier`, `delivery`, `inventory_manager`), staff management, attendance check-in/out, cash-drawer shifts with blind close, cashier sales performance.
10. **Reports & Analytics** — Most/Least sold, Highest-profit, Category breakdown, Employee performance, one-click **PDF** and **Excel (`.xlsx`)** exports.
11. **Notifications & Alerts** — Low-stock, expiry, purchase orders, failed logins, backup reminders.
12. **Barcode & QR Code Studio** — Barcode lookup, live Code128 & QR generation, printable multi-label sticker sheet.
13. **Multi-Branch Management** — Branch performance comparison & FEFO inter-branch stock transfers.
14. **Security, Backup & Settings** — PBKDF2-SHA256 hashing, JWT auth, Audit Trail, one-click DB snapshot Backup/Download/Restore, Pharmacy Settings.

> **v2 Roadmap:** Cleanly structured to integrate the **Roshtaty AI Prescription Reader** (Gemini Vision Arabic/English handwriting recognition) in v2.

## Quick Start
Double-click `start.bat` on Windows, or run manually in two terminals:

```powershell
# Terminal 1 — Backend API (http://127.0.0.1:8000)
cd backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# Terminal 2 — Frontend UI (http://localhost:5173)
cd frontend
npm.cmd run dev
```

## Documentation
Detailed guides live in [`docs/`](docs/):
- [Architecture](docs/architecture.md)
- [Architecture gaps review (Arabic)](docs/architecture-gaps.md)
- [Roles & Permissions matrix](docs/roles-and-permissions.md)
- [Shifts & cash drawer rules](docs/shifts-and-drawer.md)
- [Shared device mode (Arabic user guide)](docs/shared-device-mode.md)
- [Security & production settings](docs/security-production.md)
- [API overview](docs/api-overview.md)
- [Local setup & git flow](docs/setup-local.md)
- [Vercel deployment (blocked deploys note)](docs/deployment-vercel.md)
- [Changelog](docs/changelog.md)

## Demo Accounts
Demo mode only (`PHARMACORE_DEMO_DATA` not `0`):

| Role | Username | Password |
| :--- | :--- | :--- |
| Owner (admin) | `admin` | `admin123` |
| Shift Manager | `shift` | `shift123` |
| Pharmacist | `pharmacist` | `pharma123` |
| Assistant | `assistant` | `assist123` |
| Cashier | `cashier` | `cash123` |
| Inventory Manager | `inventory` | `inv123` |
| Delivery | `delivery` | `deliver123` |

## Production start (no demo data, no known passwords)
Set these before the first start:
- `PHARMACORE_SECRET_KEY` a long random string (if missing, a random key is created once in `backend/data/.secret_key`)
- `PHARMACORE_DEMO_DATA=0` creates one branch and one `admin` account, no sample data
- `PHARMACORE_ADMIN_PASSWORD` the owner password (if missing, a random one is printed once in the server log)
- `DATABASE_URL` a PostgreSQL URL for hosted use (SQLite on a serverless host is erased on restart)

The demo accounts above exist only when `PHARMACORE_DEMO_DATA` is not `0`.

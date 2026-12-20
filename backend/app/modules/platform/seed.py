from datetime import date, datetime, timedelta
import os
import random
from sqlalchemy.orm import Session
from app.models import (
    Attendance,
    AuditLog,
    Branch,
    Customer,
    PartyOpeningBalance,
    Expense,
    Medicine,
    MedicineBatch,
    Notification,
    PurchaseOrder,
    PurchaseOrderItem,
    Sale,
    SaleItem,
    SequenceCounter,
    StockMovement,
    Supplier,
    SupplierPayment,
    SystemSetting,
    User,
)
from app.core.security import hash_password
from app.core import clock
from app.shared.document_identity import SALE_RECEIPT, freeze_identity
from app.shared.services import ledger_row, money_float, movement_cost
from app.modules.finance.expense_text import expense_text
from app.modules.customers.customer_text import allergy_text, condition_text


def _demo_enabled() -> bool:
    return os.getenv("PHARMACORE_DEMO_DATA", "0").strip().lower() in ("1", "true", "yes", "on")


DEMO_RESET_PATH = "POST /api/admin/reset-demo-data"


def demo_data_state(result: dict | None, flag_on: bool) -> str:
    """What the startup line may say about demo data. The flag alone is not the answer: a database that already
    holds data is never seeded, and a line that says "on" while the pharmacy is empty is the half that misleads."""
    if not flag_on:
        return "off"
    if result and result.get("status") == "skipped_existing_data":
        return "ignored-existing-data"
    return "on"


def demo_seed_notice(result: dict | None) -> str | None:
    """The line that turns a silent skip into something an operator can act on: what made it skip, and the way out."""
    if not result or result.get("status") != "skipped_existing_data":
        return None
    return (
        f"PHARMACORE_DEMO_DATA is on but the demo data was not loaded: this database already has data "
        f"(branch {result.get('branch_id')} '{result.get('branch_name')}', {result.get('branches')} branch(es), "
        f"{result.get('medicines')} medicine(s)). The demo seed only runs on an empty database. "
        f"To load the demo dataset, sign in as the owner and use Settings -> Restore demo data ({DEMO_RESET_PATH}), "
        f"which wipes this database and seeds it again - never on a pharmacy with real data - or start from an "
        f"empty database. See docs/setup-local.md."
    )


def _seed_minimal(db: Session) -> bool:
    """Headless production start: one main branch and one owner account, only when
    PHARMACORE_ADMIN_PASSWORD is set explicitly. Without it the database stays empty and the
    first-run wizard (POST /api/setup/bootstrap, see docs/security-production.md) creates the
    pharmacy, branch and owner from the UI - no generated passwords in logs. Returns whether it
    wrote anything."""
    pwd = os.getenv("PHARMACORE_ADMIN_PASSWORD", "").strip()
    if not pwd:
        print("[PharmaCore] Fresh production database: open the app to complete the first-run setup wizard.", flush=True)
        return False
    branch = Branch(name_en="Main Branch", name_ar="الفرع الرئيسي", code="BR-MAIN-01", is_main=True)
    db.add(branch)
    db.flush()
    db.add(User(username="admin", full_name_en="Owner", full_name_ar="المدير العام", password_hash=hash_password(pwd),
                role="admin", branch_id=branch.id, shift_schedule="Full Day (09:00 - 18:00)"))
    db.commit()
    return True


def seed_database(db: Session) -> dict:
    """Fill an empty database, and report what it did so startup can say it out loud. A database that already has a
    branch is left alone - that is the rule that keeps a real pharmacy safe - but the caller must be able to tell
    "seeded" from "skipped because there was already data", otherwise the log claims demo data is on while the
    catalogue is empty (D-demo-seed-skip)."""
    existing = db.query(Branch).order_by(Branch.id).first()
    if existing:
        return {
            "status": "skipped_existing_data",
            "branch_id": existing.id,
            "branch_name": existing.name_en,
            "branches": db.query(Branch).count(),
            "medicines": db.query(Medicine).count(),
        }
    if not _demo_enabled():
        wrote = _seed_minimal(db)
        return {"status": "minimal" if wrote else "wizard"}

    today = clock.today()
    now = clock.now()

    # 1. Branches
    branches = [
        Branch(
            name_en="Nasr City Main Branch",
            name_ar="الفرع الرئيسي - مدينة نصر",
            code="BR-NSR-01",
            address="42 Abbas El-Akkad St., Nasr City, Cairo",
            phone="+20 2 2274 8810",
            manager_name="Dr. Ahmed Hassan",
            is_main=True,
        ),
        Branch(
            name_en="Maadi Branch",
            name_ar="فرع المعادي",
            code="BR-MAD-02",
            address="18 Road 9, Maadi, Cairo",
            phone="+20 2 2358 4421",
            manager_name="Dr. Sara Mahmoud",
            is_main=False,
        ),
        Branch(
            name_en="Sheikh Zayed Branch",
            name_ar="فرع الشيخ زايد",
            code="BR-ZYD-03",
            address="Arkan Plaza Strip, Sheikh Zayed, Giza",
            phone="+20 2 3851 9033",
            manager_name="Dr. Youssef Tarek",
            is_main=False,
        ),
    ]
    db.add_all(branches)
    db.flush()
    b_main, b_maadi, b_zayed = branches

    # 2. Users (RBAC)
    users = [
        User(
            username="admin",
            full_name_en="Dr. Ahmed Hassan",
            full_name_ar="د. أحمد حسن",
            email="ahmed@pharmacore.eg",
            phone="01001234501",
            password_hash=hash_password("admin123"),
            role="admin",
            branch_id=b_main.id,
            salary=18000.0,
            shift_schedule="Full Day (09:00 - 18:00)",
        ),
        User(
            username="pharmacist",
            full_name_en="Dr. Sara Mahmoud",
            full_name_ar="د. سارة محمود",
            email="sara@pharmacore.eg",
            phone="01001234502",
            password_hash=hash_password("pharma123"),
            role="pharmacist",
            branch_id=b_main.id,
            salary=12500.0,
            shift_schedule="Morning (09:00 - 17:00)",
        ),
        User(
            username="cashier",
            full_name_en="Omar Khaled",
            full_name_ar="عمر خالد",
            email="omar@pharmacore.eg",
            phone="01001234503",
            password_hash=hash_password("cash123"),
            role="assistant",
            branch_id=b_main.id,
            salary=7500.0,
            shift_schedule="Evening (16:00 - 00:00)",
        ),
        User(
            username="inventory",
            full_name_en="Mona Adel",
            full_name_ar="منى عادل",
            email="mona@pharmacore.eg",
            phone="01001234504",
            password_hash=hash_password("inv123"),
            role="pharmacist",
            branch_id=b_maadi.id,
            salary=10500.0,
            shift_schedule="Morning (08:30 - 16:30)",
        ),
    ]
    db.add_all(users)
    db.flush()
    u_admin, u_pharma, u_cashier, u_inv = users
    db.add_all([
        User(username="shift", full_name_en="Dr. Omar Fathy", full_name_ar="د. عمر فتحي", email="omar@pharmacore.eg",
             phone="01001234505", password_hash=hash_password("shift123"), role="pharmacist",
             branch_id=b_main.id, salary=15000.0, shift_schedule="Morning (09:00 - 17:00)"),
        User(username="assistant", full_name_en="Nour Ali", full_name_ar="نور علي", email="nour@pharmacore.eg",
             phone="01001234506", password_hash=hash_password("assist123"), role="assistant",
             branch_id=b_main.id, salary=7500.0, shift_schedule="Evening (15:00 - 23:00)"),
        User(username="delivery", full_name_en="Karim Samir", full_name_ar="كريم سمير", email="karim@pharmacore.eg",
             phone="01001234507", password_hash=hash_password("deliver123"), role="delivery",
             branch_id=b_main.id, salary=5000.0, shift_schedule="Evening (15:00 - 23:00)"),
    ])
    db.flush()

    # 3. Suppliers
    suppliers = [
        Supplier(
            name_en="Ibnsina Pharma",
            name_ar="ابن سينا فارما",
            contact_person="Karim El-Sayed",
            phone="16017",
            email="orders@ibnsinapharma.eg",
            address="Smart Village, Giza, Egypt",
            tax_id="EG-204-889-110",
            payment_terms="Net 30",
        ),
        Supplier(
            name_en="United Company of Pharmacists (UCP)",
            name_ar="الشركة المتحدة للصيادلة",
            contact_person="Heba Nabil",
            phone="16745",
            email="supply@ucp-egypt.com",
            address="10th of Ramadan Industrial Zone",
            tax_id="EG-309-441-225",
            payment_terms="Net 45",
        ),
        Supplier(
            name_en="PharmaOverseas",
            name_ar="فارما أوفرسيز",
            contact_person="Tarek Mansour",
            phone="19619",
            email="sales@pharmaoverseas.com",
            address="Obour City, Cairo, Egypt",
            tax_id="EG-512-667-890",
            payment_terms="Net 30",
        ),
        Supplier(
            name_en="Ramco Medical Distributors",
            name_ar="رامكو للتوزيع الدوائي",
            contact_person="Nourhan Fawzy",
            phone="01223344556",
            email="ramco@medical.eg",
            address="Heliopolis, Cairo, Egypt",
            tax_id="EG-601-112-334",
            payment_terms="Cash on Delivery",
            balance_due=0.0,
        ),
    ]
    db.add_all(suppliers)
    db.flush()
    s_ibn, s_ucp, s_overseas, s_ramco = suppliers

    # 4. Medicines
    med_specs = [
        ("Panadol Extra", "بنادول إكسترا", "Panadol", "Paracetamol + Caffeine", "6221001000014", "مسكنات", "GSK / Haleon", "Tablet", "500mg / 65mg", "24 Tablets", 52.0, 68.0, 25, "Room temp (<25°C)", False, 2, 12, "exempt"),
        ("Augmentin 1g", "أوجمنتين 1 جم", "Augmentin", "Amoxicillin + Clavulanic Acid", "6221001000021", "مضادات حيوية", "GSK", "Tablet", "1000mg", "14 Tablets", 132.0, 165.0, 20, "Dry place (<25°C)", True, 2, 7, "exempt"),
        ("Cataflam 50mg", "كتافلام 50 مجم", "Cataflam", "Diclofenac Potassium", "6221001000038", "مسكنات", "Novartis", "Tablet", "50mg", "20 Tablets", 62.0, 79.0, 20, "Room temp (<25°C)", False, 2, 10, "exempt"),
        ("Concor 5mg", "كونكور 5 مجم", "Concor", "Bisoprolol Fumarate", "6221001000045", "القلب والأوعية", "Merck", "Tablet", "5mg", "30 Tablets", 74.0, 96.0, 20, "Room temp (<30°C)", True, 3, 10, "exempt"),
        ("Glucophage 1000mg", "جلوكوفاج 1000 مجم", "Glucophage", "Metformin HCl", "6221001000052", "السكري", "Merck", "Tablet", "1000mg", "30 Tablets", 55.0, 72.0, 20, "Room temp (<25°C)", True, 3, 10, "exempt"),
        ("Controloc 40mg", "كونترولوك 40 مجم", "Controloc", "Pantoprazole Sodium", "6221001000069", "الجهاز الهضمي", "Takeda", "Tablet", "40mg", "14 Tablets", 98.0, 126.0, 15, "Room temp (<25°C)", True, 2, 7, "exempt"),
        ("Zithromax 500mg", "زيثروماكس 500 مجم", "Zithromax", "Azithromycin", "6221001000076", "مضادات حيوية", "Pfizer", "Capsule", "500mg", "3 Capsules", 82.0, 108.0, 15, "Room temp (<30°C)", True, 1, 3, "exempt"),
        ("Ventolin Evohaler", "فنتولين بخاخ", "Ventolin", "Salbutamol Sulfate", "6221001000083", "الجهاز التنفسي", "GSK", "Inhaler", "100mcg/dose", "200 Doses", 88.0, 115.0, 12, "Keep away from heat (<30°C)", True, 1, 1, "exempt"),
        ("Clexane 40mg", "كلكسان 40 مجم", "Clexane", "Enoxaparin Sodium", "6221001000090", "مضادات التخثر", "Sanofi", "Injection", "40mg/0.4ml", "2 Prefilled Syringes", 215.0, 268.0, 10, "Store below 25°C, do not freeze", True, 1, 1, "exempt"),
        ("Brufen 400mg", "بروفين 400 مجم", "Brufen", "Ibuprofen", "6221001000106", "مسكنات", "Abbott", "Tablet", "400mg", "30 Tablets", 48.0, 64.0, 20, "Room temp (<25°C)", False, 3, 10, "exempt"),
        ("Oplex-N Syrup", "أوبلكس شراب", "Oplex", "Oxomemazine + Guaifenesin", "6221001000113", "الجهاز التنفسي", "Amoun", "Syrup", "125ml", "1 Bottle", 26.0, 36.0, 18, "Room temp (<25°C)", False, 1, 1, "exempt"),
        ("Hibiotic 1g", "هايبوتيك 1 جم", "Hibiotic", "Amoxicillin + Clavulanic Acid", "6221001000120", "مضادات حيوية", "Amoun", "Tablet", "1000mg", "16 Tablets", 96.0, 124.0, 20, "Dry place (<25°C)", True, 2, 8, "exempt"),
        ("Antinal 200mg", "أنتينال 200 مجم", "Antinal", "Nifuroxazide", "6221001000137", "الجهاز الهضمي", "Amoun", "Capsule", "200mg", "24 Capsules", 34.0, 46.0, 20, "Room temp (<30°C)", False, 2, 12, "exempt"),
        ("Comtrex Maximum", "كومتريكس", "Comtrex", "Paracetamol + Pseudoephedrine", "6221001000144", "البرد والإنفلونزا", "GSK", "Tablet", "500mg", "20 Tablets", 38.0, 52.0, 25, "Room temp (<25°C)", False, 2, 10, "exempt"),
        ("C-Retard 500mg", "سي ريتارد 500 مجم", "C-Retard", "Ascorbic Acid (Vitamin C)", "6221001000151", "فيتامينات ومكملات", "Hikma", "Capsule", "500mg", "10 Capsules", 28.0, 39.0, 20, "Dry place (<25°C)", False, 2, 5, "exempt"),
        ("Lipitor 20mg", "ليبيتور 20 مجم", "Lipitor", "Atorvastatin Calcium", "6221001000168", "القلب والأوعية", "Pfizer", "Tablet", "20mg", "28 Tablets", 172.0, 218.0, 15, "Room temp (<25°C)", True, 4, 7, "exempt"),
        ("Lantus SoloStar", "لانتوس سولوستار", "Lantus", "Insulin Glargine", "6221001000175", "السكري", "Sanofi", "Injection", "100 U/ml", "5 Pens", 760.0, 910.0, 8, "Refrigerate (2-8°C)", True, 1, 1, "exempt"),
        ("Voltaren Emulgel", "فولتارين جيل", "Voltaren", "Diclofenac Diethylamine", "6221001000182", "موضعي", "Haleon", "Gel", "1% / 50g", "50g Tube", 72.0, 95.0, 15, "Room temp (<30°C)", False, 1, 1, "exempt"),
        ("Telfast 180mg", "تلفاست 180 مجم", "Telfast", "Fexofenadine HCl", "6221001000199", "الحساسية", "Sanofi", "Tablet", "180mg", "20 Tablets", 118.0, 148.0, 15, "Room temp (<25°C)", False, 2, 10, "exempt"),
        ("Betadine Antiseptic", "بيتادين مطهر", "Betadine", "Povidone-Iodine 10%", "6221001000205", "إسعافات أولية", "Mundipharma", "Solution", "10% / 120ml", "120ml Bottle", 58.0, 76.0, 15, "Room temp (<25°C)", False, 1, 1, "exempt"),
        # The one product here that is not a medicine: a cosmetic a pharmacy sells off the shelf, and the only item
        # that carries the shop's 14% rate. It is here on purpose - the demo has to show both VAT paths, and every
        # drug above it is exempt (VAT law 67/2016: medicines and the active ingredients in them are exempt), so
        # without it the return would print one rate and prove nothing. Do not read this as a mis-set treatment.
        ("Herbal Shampoo 400ml", "شامبو أعشاب 400 مل", "Herbal Care", "-", "6221001000212", "مستحضرات تجميل", "Local", "Bottle", "400ml", "400ml Bottle", 45.0, 68.0, 10, "Dry place (<25°C)", False, 1, 1, "shop"),
    ]

    medicines = []
    for spec in med_specs:
        medicines.append(
            Medicine(
                name_en=spec[0],
                name_ar=spec[1],
                brand_name=spec[2],
                active_ingredient=spec[3],
                barcode=spec[4],
                category=spec[5],
                manufacturer=spec[6],
                dosage_form=spec[7],
                strength=spec[8],
                package_size=spec[9],
                purchase_price=spec[10],
                selling_price=spec[11],
                min_stock=spec[12],
                storage_requirements=spec[13],
                requires_prescription=spec[14],
                strips_per_box=spec[15],
                tablets_per_strip=spec[16],
                # the VAT treatment of the item itself: a drug is exempt, a shelf product carries the shop rate
                tax_treatment=spec[17],
                # and the reason that belongs to it - a row that says "exempt" while carrying the shop's reason is a
                # document that contradicts itself. The codes are the closed set in vat_treatment_service.REASONS
                # (the same ones #2200's seed writes), never free text.
                tax_reason_code=("vat_exempt_medicine" if spec[17] == "exempt" else "shop_default"),
            )
        )
    db.add_all(medicines)
    db.flush()

    # Customers (list defined here so the sales plan below can draw from it; flushed in section 6)
    customers = [
        Customer(
            name_en="Mahmoud El-Gamal",
            name_ar="محمود الجمل",
            phone="01012349876",
            email="m.elgamal@mail.eg",
            address="Nasr City, Cairo",
            allergies=allergy_text("Penicillin"),
            chronic_conditions=condition_text("Hypertension (Concor 5mg)"),
            notes="Prefers WhatsApp refill reminder",
            loyalty_points=340,
            debt_balance=0.0,
            next_refill_date=today + timedelta(days=5),
        ),
        Customer(
            name_en="Nadia Abdelrahman",
            name_ar="نادية عبدالرحمن",
            phone="01122334455",
            email="nadia.a@mail.eg",
            address="Heliopolis, Cairo",
            allergies=allergy_text("None reported"),
            chronic_conditions=condition_text("Type 2 Diabetes (Glucophage, Lantus)"),
            notes="Monthly insulin refill on 1st of month",
            loyalty_points=620,
            debt_balance=180.0,
            next_refill_date=today + timedelta(days=3),
        ),
        Customer(
            name_en="Mostafa Kamel",
            name_ar="مصطفى كامل",
            phone="01277889900",
            address="Maadi, Cairo",
            allergies=allergy_text("Aspirin / NSAIDs sensitivity"),
            chronic_conditions=condition_text("GERD"),
            loyalty_points=190,
            debt_balance=0.0,
            next_refill_date=today + timedelta(days=12),
        ),
        Customer(
            name_en="Salma Hisham",
            name_ar="سلمى هشام",
            phone="01555667788",
            address="New Cairo",
            allergies=allergy_text("Sulfonamides"),
            chronic_conditions=condition_text("Seasonal Asthma"),
            loyalty_points=410,
            debt_balance=0.0,
            next_refill_date=today + timedelta(days=9),
        ),
        Customer(
            name_en="Hassan El-Shazly",
            name_ar="حسن الشاذلي",
            phone="01099887766",
            address="Sheikh Zayed, Giza",
            allergies=allergy_text("None"),
            chronic_conditions=condition_text("High Cholesterol (Lipitor 20mg)"),
            loyalty_points=275,
            debt_balance=95.0,
            next_refill_date=today + timedelta(days=7),
        ),
    ]

    # 5. Medicine Batches
    batches = []
    for idx, med in enumerate(medicines):
        sup = suppliers[idx % len(suppliers)]
        if idx in (6, 8, 16):
            qty_main = 4 + (idx % 3)
            exp_days = 180 + idx * 15
        elif idx in (2, 10, 14):
            batches.append(
                MedicineBatch(
                    medicine_id=med.id,
                    branch_id=b_main.id,
                    supplier_id=sup.id,
                    batch_number=f"B{2600 + idx}-NEAR",
                    manufacture_date=today - timedelta(days=340),
                    expiry_date=today + timedelta(days=14 + (idx % 3) * 14),
                    quantity=12,
                    initial_quantity=30,
                    purchase_price=med.purchase_price,
                    selling_price=med.selling_price,
                    status="active",
                )
            )
            qty_main = 45
            exp_days = 420
        elif idx in (12, 18):
            batches.append(
                MedicineBatch(
                    medicine_id=med.id,
                    branch_id=b_main.id,
                    supplier_id=sup.id,
                    batch_number=f"B{2400 + idx}-EXP",
                    manufacture_date=today - timedelta(days=750),
                    expiry_date=today - timedelta(days=12 + idx),
                    quantity=7,
                    initial_quantity=25,
                    purchase_price=med.purchase_price,
                    selling_price=med.selling_price,
                    status="expired",
                )
            )
            qty_main = 38
            exp_days = 365
        else:
            qty_main = 42 + (idx * 7) % 55
            exp_days = 240 + (idx * 23) % 400

        batches.append(
            MedicineBatch(
                medicine_id=med.id,
                branch_id=b_main.id,
                supplier_id=sup.id,
                batch_number=f"B{2610 + idx}-M1",
                manufacture_date=today - timedelta(days=120),
                expiry_date=today + timedelta(days=exp_days),
                quantity=qty_main,
                initial_quantity=qty_main + 15,
                purchase_price=med.purchase_price,
                selling_price=med.selling_price,
                status="active",
            )
        )

        if idx < 14:
            batches.append(
                MedicineBatch(
                    medicine_id=med.id,
                    branch_id=b_maadi.id,
                    supplier_id=sup.id,
                    batch_number=f"B{2610 + idx}-M2",
                    manufacture_date=today - timedelta(days=100),
                    expiry_date=today + timedelta(days=exp_days + 30),
                    quantity=18 + (idx * 3) % 25,
                    initial_quantity=35,
                    purchase_price=med.purchase_price,
                    selling_price=med.selling_price,
                    status="active",
                )
            )
        if idx < 10:
            batches.append(
                MedicineBatch(
                    medicine_id=med.id,
                    branch_id=b_zayed.id,
                    supplier_id=sup.id,
                    batch_number=f"B{2610 + idx}-M3",
                    manufacture_date=today - timedelta(days=90),
                    expiry_date=today + timedelta(days=exp_days + 45),
                    quantity=14 + (idx * 5) % 20,
                    initial_quantity=30,
                    purchase_price=med.purchase_price,
                    selling_price=med.selling_price,
                    status="active",
                )
            )

    # Sellable stock per (branch, medicine), FEFO order. The historical sales in section 7 sell
    # from these batches and write the same SALE stock movements a real POS sale writes, so a fresh
    # demo database passes the sale-vs-stock reconciliation the integrity scan enforces instead of
    # flagging its own seed data.
    stock_pools = {}
    for _i, b in sorted(enumerate(batches), key=lambda t: (t[1].expiry_date, t[0])):
        if b.status == "active" and b.expiry_date > today:
            stock_pools.setdefault((b.branch_id, b.medicine_id), []).append(b)

    def _pool_for(branch_id, medicine_id):
        # the medicine's batches on the sale's branch, falling back to the main branch's stock
        return stock_pools.get((branch_id, medicine_id)) or stock_pools.get((b_main.id, medicine_id))

    # The sales plan, drawn here with the exact rng sequence section 7 executes. Each used batch's
    # initial_quantity is raised by what the plan sells, so the batch is inserted once, already at
    # its advertised post-sale quantity: no seeded batch row is updated after insert (an update
    # would move the row under Postgres and scramble unordered reads), and no sale runs a batch dry.
    cashiers = [u_admin, u_pharma, u_cashier]
    rng = random.Random(42)
    payment_methods = ["cash", "cash", "card", "instapay", "wallet"]
    sale_plan = []  # (created_ts, branch, customer_index|None, cashier_index, payment_method, [(medicine_index, qty, pool)])
    for days_ago in range(13, -1, -1):
        sale_day = now - timedelta(days=days_ago)
        num_sales = 5 if days_ago == 0 else rng.randint(3, 6)
        for s_idx in range(num_sales):
            chosen_idx = rng.sample(range(min(18, len(medicines))), rng.randint(1, 3))
            cust_i = rng.choice(range(len(customers))) if rng.random() > 0.35 else None
            cash_i = rng.choice(range(len(cashiers)))
            pm = rng.choice(payment_methods)
            branch_for_sale = b_main if (days_ago == 0 or rng.random() < 0.72) else rng.choice([b_maadi, b_zayed])
            planned = []
            for mi in chosen_idx:
                qty = rng.randint(1, 3)
                pool = _pool_for(branch_for_sale.id, medicines[mi].id)
                if pool:
                    planned.append((mi, qty, pool))
            # fixed daytime hours, never "minutes before now": a database created just after
            # midnight would otherwise backdate today's first sales into yesterday
            created_ts = sale_day.replace(hour=9 + (s_idx * 2) % 12, minute=rng.randint(5, 55), second=0, microsecond=0)
            if planned:
                sale_plan.append((created_ts, branch_for_sale, cust_i, cash_i, pm, planned))

    initial_boost = {}
    for _ts, _br, _ci, _ki, _pm, _lines in sale_plan:
        for _mi, _qty, _pool in _lines:
            b0 = _pool[0]
            initial_boost[id(b0)] = (b0, initial_boost.get(id(b0), (b0, 0))[1] + _qty)
    for b0, boost in initial_boost.values():
        b0.initial_quantity += boost

    db.add_all(batches)
    db.flush()

    # 6. Customers
    db.add_all(customers)
    db.flush()
    # Two of the demo customers open with a debt on their card. It is written as what it is - the balance the shop
    # carried on its first day - so the statement and the ledger can explain it (issue #1484). A balance typed onto
    # the card with no document behind it is exactly what the data-integrity scan now reports.
    for c in customers:
        if (c.debt_balance or 0) > 0:
            db.add(PartyOpeningBalance(kind="customer", party_id=c.id, as_of=today, amount=c.debt_balance))
    db.flush()

    # The identity the shop has while the demo is written. It is defined here, before the sales, because each
    # seeded sale freezes the identity it was rung under (#2630); section 14 writes this same dict into
    # SystemSetting.
    default_settings = {
        "pharmacy_name_en": "PharmaCore Care Pharmacy",
        "pharmacy_name_ar": "صيدلية فارما كور للعناية الدوائية",
        "currency": "EGP",
        "currency_symbol_ar": "ج.م",
        "tax_rate": "0",
        "near_expiry_days": "60",
        "max_price_change_pct": "25",  # a selling price may not move further than this in one edit without approval
        "default_min_stock": "15",
        "auto_logout_minutes": "60",
        "pricing_policy": "default_price",  # default_price only: the batch-price policy was retired (#2347)
        "receipt_footer_en": "Wishing you good health! Keep medicines out of reach of children.",
        "receipt_footer_ar": "نتمنى لكم دوام الصحة والعافية! يُحفظ الدواء بعيداً عن متناول الأطفال.",
        "phone": "19011",
        "tax_number": "EG-774-552-901",
        "default_language": "en",
        # Shared single-device mode (session-based attendance). See docs/shared-device-sessions-contract.md
        "shared_device_mode": "false",        # one computer: login = check-in, logout/switch/idle = check-out
        "session_pin_required": "false",      # ask for the user's PIN on switch/unlock (lane B)
        "session_idle_lock_minutes": "10",    # lock the counted session after this much idle time
        "session_idle_grace_minutes": "2",    # counted up to last activity + grace on idle close
        "session_max_hours": "14",            # longer open session is treated as a forgotten logout
    }

    # 7. Historical Sales (executes the plan drawn above; the batches were inserted already
    # deducted to their advertised quantities, so nothing is updated here - only sales, items and
    # the SALE movements that account for the difference are inserted)
    inv_counter = 1001

    for created_ts, branch_for_sale, cust_i, cash_i, pm, lines in sale_plan:
        cust = customers[cust_i] if cust_i is not None else None
        cashier = cashiers[cash_i]

        subtotal = 0.0
        total_cost = 0.0
        sale_items = []
        sold_from = []  # (medicine, batch, qty) for the stock movements written after the flush
        for mi, qty, pool in lines:
            m = medicines[mi]
            batch = pool[0]
            line_total = round(m.selling_price * qty, 2)
            subtotal += line_total
            total_cost += round(m.purchase_price * qty, 2)
            sale_items.append(
                SaleItem(
                    medicine_id=m.id,
                    batch_id=batch.id,
                    medicine_name_en=m.name_en,
                    medicine_name_ar=m.name_ar,
                    batch_number=batch.batch_number,
                    quantity=qty,
                    unit_price=m.selling_price,
                    unit_cost=m.purchase_price,
                    discount_amount=0.0,
                    line_total=line_total,
                )
            )
            sold_from.append((m, batch, qty))

        discount = round(subtotal * 0.05, 2) if subtotal > 300 else 0.0
        total_amount = round(subtotal - discount, 2)

        sale = Sale(
            invoice_number=f"INV-{today.year}-{inv_counter}",
            branch_id=branch_for_sale.id,
            customer_id=cust.id if cust else None,
            cashier_id=cashier.id,
            subtotal=subtotal,
            discount_amount=discount,
            tax_amount=0.0,
            total_amount=total_amount,
            total_cost=total_cost,
            amount_paid=total_amount,
            change_amount=0.0,
            payment_method=pm,
            status="completed",
            loyalty_points_earned=int(total_amount // 20) if cust else 0,
            created_at=created_ts,
            items=sale_items,
        )
        db.add(sale)
        db.flush()  # movements reference the sale id
        # The identity this sale was rung under, frozen in the transaction that wrote it, the way `create_sale`
        # does: a receipt reprinted after Settings change has to keep the seller it was issued under (#2630). The
        # settings are the demo shop's own, defined above, not whatever the database holds when someone prints.
        freeze_identity(db, SALE_RECEIPT, sale.id, default_settings, branch_for_sale)
        for m, batch, qty in sold_from:
            db.add(
                StockMovement(
                    medicine_id=m.id,
                    batch_id=batch.id,
                    branch_id=branch_for_sale.id,
                    movement_type="sale",
                    **ledger_row(m, -qty),
                    **movement_cost(m.purchase_price, m),
                    reference_type="SALE",
                    reference_id=sale.id,
                    reason=f"POS Sale {sale.invoice_number} (FEFO)",
                    user_id=cashier.id,
                    created_at=created_ts,
                )
            )
        inv_counter += 1

    # Initialize atomic sequence counters above seeded values
    db.add_all(
        [
            SequenceCounter(name="invoice", current_value=inv_counter),
            SequenceCounter(name="po", current_value=105),
            SequenceCounter(name="transfer", current_value=100),
        ]
    )

    # 8. Purchase Orders
    # Each supplier's payable is what its own orders load, never a typed figure (#2082). Every seeded batch already
    # names the supplier that supplied it, so each supplier gets one received order whose lines are exactly those
    # batches: same products, same quantities, at the batch's own cost. The purchases rule books the receipt from the
    # movements those batches produced, so a fresh install's payables aging, account 2000 and account 1200 all come
    # from one set of rows. Typed balances could not do that: the ledger said the shop held two products' worth of
    # stock while it physically held twenty-one, and owed three numbers nothing had ever produced.
    batches_by_supplier: dict = {}
    for b in batches:
        batches_by_supplier.setdefault(b.supplier_id, []).append(b)

    # The receipt is the opening purchase, so it is sized like the opening movement: what the shelf holds now plus
    # what the seeded sales already took off it. Sizing it to the shelf alone made the order and the movement disagree
    # by the sold units, and the two valuations of 1200 then differed by exactly that cost (#2542).
    _sold_for_orders = {id(b): n for b, n in initial_boost.values()}

    def _order_items(rows):
        return [
            PurchaseOrderItem(
                medicine_id=b.medicine_id,
                quantity_ordered=(b.quantity or 0) + _sold_for_orders.get(id(b), 0),
                quantity_received=(b.quantity or 0) + _sold_for_orders.get(id(b), 0),
                unit_cost=b.purchase_price,
                batch_number=b.batch_number,
                expiry_date=b.expiry_date,
            )
            for b in rows
        ]

    def _order_total(items):
        return sum(float(i.quantity_ordered) * float(i.unit_cost) for i in items)

    received_orders: dict = {}
    po_seq = 103
    for sup in suppliers:
        rows = batches_by_supplier.get(sup.id) or []
        if not rows:
            continue
        number = 101 if sup is s_ibn else po_seq
        if sup is not s_ibn:
            po_seq += 1
        items = _order_items(rows)
        _total = _order_total(items)
        # the cash-on-delivery supplier is paid when the goods arrive, so its delivery is dated today: an order dated
        # ten days back would read as overdue on the day the shop opens and raise an alert nobody earned
        _cod = (sup.payment_terms or "").lower().startswith("cash")
        _ordered, _received = (today, today) if _cod else (today - timedelta(days=10), today - timedelta(days=7))
        # one delivery from six weeks ago, partly paid, so the payables aging has more than one bucket to show: a
        # demo whose whole book is "current" cannot demonstrate the report a buyer will ask for
        if sup is s_overseas:
            _ordered, _received = today - timedelta(days=40), today - timedelta(days=38)
        received_orders[sup.id] = PurchaseOrder(
            po_number=f"PO-{today.year}-{number:04d}",
            supplier_id=sup.id,
            branch_id=b_main.id,
            status="received",
            total_amount=_total,
            # cash on delivery means paid at delivery: the goods arrived today and the money went with them
            paid_amount=_total if (sup.payment_terms or "").lower().startswith("cash")
            else (round(_total * 0.4, 2) if sup is s_overseas else (8000.0 if sup is s_ibn else 0.0)),
            order_date=_ordered,
            expected_date=_received,
            received_date=_received,
            notes=f"Restock supplied by {sup.name_en}",
            created_by=u_admin.id,
            items=items,
        )
    db.add_all(list(received_orders.values()))
    db.flush()
    for _sup in suppliers:
        _order = received_orders.get(_sup.id)
        if _order is None:
            continue
        if not (_sup.payment_terms or "").lower().startswith("cash") and _sup is not s_overseas:
            continue
        db.add(SupplierPayment(
            supplier_id=_sup.id,
            purchase_order_id=_order.id,
            amount=(_order.total_amount if (_sup.payment_terms or "").lower().startswith("cash")
                    else _order.paid_amount),
            # settled by transfer rather than out of the drawer: a cash payment outside a shift unbalances the day's
            # slip, and the demo's drawer has to add up
            payment_method="bank_transfer",
            reference_no=f"COD-{_order.po_number}",
            notes=("Paid on delivery for " if (_sup.payment_terms or "").lower().startswith("cash")
                   else "Part payment for ") + _order.po_number,
            paid_by=u_admin.id,
        ))

    # The pending order stays on purpose: a demo that shows only received orders hides half the purchase workflow.
    po2 = PurchaseOrder(
        po_number=f"PO-{today.year}-0102",
        supplier_id=s_ucp.id,
        branch_id=b_main.id,
        status="pending",
        total_amount=12430.0,
        paid_amount=0.0,
        order_date=today - timedelta(days=1),
        expected_date=today + timedelta(days=2),
        notes="Urgent low-stock replenishment for Clexane, Zithromax & Lantus",
        created_by=u_inv.id,
        items=[
            PurchaseOrderItem(medicine_id=medicines[6].id, quantity_ordered=25, quantity_received=0, unit_cost=82.0),
            PurchaseOrderItem(medicine_id=medicines[8].id, quantity_ordered=20, quantity_received=0, unit_cost=215.0),
            PurchaseOrderItem(medicine_id=medicines[16].id, quantity_ordered=8, quantity_received=0, unit_cost=760.0),
        ],
    )
    db.add(po2)
    db.flush()
    db.add(
        SupplierPayment(
            supplier_id=s_ibn.id,
            purchase_order_id=received_orders[s_ibn.id].id,
            amount=8000.0,
            payment_method="bank_transfer",
            reference_no="TRF-IBN-0101",
            notes=f"Partial payment for PO-{today.year}-0101",
            paid_by=u_admin.id,
        )
    )
    # Every supplier's balance is what its received orders load minus what has been paid on them, read off the orders
    # themselves so the statement, the aging and account 2000 cannot disagree.
    from app.modules.finance.ledger import po_received_value, po_tax_share
    for sup in suppliers:
        order = received_orders.get(sup.id)
        if order is None:
            continue
        load = float(po_received_value(order)) + float(po_tax_share(order))
        sup.balance_due = money_float(load - float(order.paid_amount or 0))

    # 9. Operating Expenses
    expenses = [
        Expense(branch_id=b_main.id, category="rent", description=expense_text("Main Branch Monthly Rent - Nasr City"), amount=18500.0, payment_method="bank_transfer", expense_date=today.replace(day=1), reference_no="EXP-RENT-01", recorded_by=u_admin.id),
        Expense(branch_id=b_main.id, category="utilities", description=expense_text("Electricity, Refrigeration & Internet"), amount=3200.0, payment_method="instapay", expense_date=today - timedelta(days=5), reference_no="EXP-UTL-02", recorded_by=u_admin.id),
        Expense(branch_id=b_main.id, category="salaries", description=expense_text("Pharmacists & Staff Payroll Advance"), amount=24000.0, payment_method="bank_transfer", expense_date=today - timedelta(days=3), reference_no="EXP-SAL-03", recorded_by=u_admin.id),
        Expense(branch_id=b_maadi.id, category="maintenance", description=expense_text("Cold-chain Vaccine Fridge Calibration"), amount=1450.0, payment_method="cash", expense_date=today - timedelta(days=2), reference_no="EXP-MNT-04", recorded_by=u_inv.id),
    ]
    db.add_all(expenses)

    # 10. Attendance
    for u in users:
        db.add(
            Attendance(
                user_id=u.id,
                branch_id=u.branch_id or b_main.id,
                work_date=today,
                check_in=now,
                shift_name="Morning" if u.username != "cashier" else "Evening",
                status="present",
            )
        )

    # 11. Initial Stock Movements
    # One opening movement per seeded batch, for every medicine on every branch (#2190). The item card is the sum of
    # the movements alone, so stock written straight onto the batch row read as a card that disagrees with the shelf: on
    # a fresh demo database 20 of 20 medicines disagreed and 12 closed negative, because only six medicines on the main
    # branch ever got a movement. One movement per batch, equal to the quantity that batch is inserted with, ties by
    # construction - and the seeded sales' own SALE movements then take their units back off it.
    _med_by_id = {m.id: m for m in medicines}
    # The opening is written from the SALE, not from the batch row or from the movements: `initial_boost` above
    # accumulated, batch by batch, exactly what the sale plan takes off it, and that is the only independent record of
    # what was sold before the opening. Opening = initial - sold, and the sale's own SALE movements then take the sold
    # units back off it, so the item card and the shelf tie by construction instead of by a tolerance (#2190).
    _sold = {id(b): n for b, n in initial_boost.values()}
    for b in batches:
        med = _med_by_id.get(b.medicine_id) or getattr(b, "medicine", None)
        if med is None:
            continue
        # `initial_quantity` is not the stock: it is the shelf figure plus the headroom each batch was inserted with
        # so no seeded sale could run it dry. The stock that batch holds is `quantity`, and the units the sale plan
        # took off it come from `_sold` - so opening = what the shelf holds + what the sale took, and the sale's own
        # SALE movement then lands the card exactly on the shelf.
        opening = (b.quantity or 0) + _sold.get(id(b), 0)
        if not opening:
            continue
        db.add(
            StockMovement(
                medicine_id=b.medicine_id,
                batch_id=b.id,
                branch_id=b.branch_id,
                movement_type="purchase",
                **ledger_row(med, opening),
                **movement_cost(med.purchase_price, med),
                reference_type="PO",
                reason="Initial opening stock",
                user_id=u_admin.id,
            )
        )

    # 12. Notifications
    db.add_all(
        [
            Notification(
                title_en="Expired Batches Blocked from POS",
                title_ar="تم حظر تشغيلات منتهية الصلاحية من نقاط البيع",
                message_en="2 batches (Antinal 200mg, Telfast 180mg) have passed expiry date and require disposal or supplier return.",
                message_ar="توجد تشكيلتان (أنتينال 200 مجم، تلفاست 180 مجم) منتهيتا الصلاحية وتحتاجان للإعدام أو المرتجع للمورد.",
                category="expired",
                severity="critical",
                branch_id=b_main.id,
            ),
            Notification(
                title_en="Low Stock Alert (3 Critical Medicines)",
                title_ar="تنبيه نقص مخزون (3 أصناف حرجة)",
                message_en="Zithromax 500mg, Clexane 40mg, and Lantus SoloStar are below minimum stock thresholds.",
                message_ar="زيثروماكس 500 مجم، كلكسان 40 مجم، ولانتوس سولوستار أقل من الحد الأدنى للمخزون.",
                category="low_stock",
                severity="warning",
                branch_id=b_main.id,
            ),
            Notification(
                title_en="Pending Purchase Order #PO-0102",
                title_ar="أمر شراء معلق #PO-0102",
                message_en="Order with United Company of Pharmacists (12,250 EGP) is awaiting delivery confirmation.",
                message_ar="طلب الشراء من الشركة المتحدة للصيادلة بقيمة 12,250 ج.م في انتظار الاستلام.",
                category="purchase",
                severity="info",
                branch_id=b_main.id,
            ),
            Notification(
                title_en="Scheduled Backup Reminder",
                title_ar="تذكير النسخ الاحتياطي للبيانات",
                message_en="Recommended daily database backup has not been exported today.",
                message_ar="لم يتم تصدير النسخة الاحتياطية اليومية لقاعدة البيانات اليوم.",
                category="backup",
                severity="info",
            ),
        ]
    )

    # 13. Audit Log
    db.add(
        AuditLog(
            user_id=u_admin.id,
            username="admin",
            action="SYSTEM_INITIALIZED",
            entity_type="system",
            details="PharmaCore v1 database initialized with 3 branches, 20 medicines, FEFO batches, and demo data.",
            severity="info",
        )
    )

    # 14. System Settings
    for k, v in default_settings.items():
        db.add(SystemSetting(key=k, value=v))

    db.commit()
    return {
        "status": "seeded",
        "branches": db.query(Branch).count(),
        "medicines": db.query(Medicine).count(),
        "users": db.query(User).count(),
        "sales": db.query(Sale).count(),
    }


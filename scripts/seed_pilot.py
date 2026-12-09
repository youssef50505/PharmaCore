"""Build a pilot-sized dataset (not the demo one) so pages and endpoints can be measured at the size a real
pharmacy reaches after a year, instead of at the size of the demo fixtures.

Defaults: 5,000 customers, 3,000 medicines, 20,000 sales spread over 12 months, 250 suppliers and 600 purchase
orders. Everything is written with bulk inserts, so the whole thing lands in a few seconds.

The database is written to whatever --database says (or DATABASE_URL). Generated data never belongs in the repo:
point it at a scratch file, for example

    python scripts/seed_pilot.py --database sqlite:////tmp/pilot/app.db --reset

Refuses to touch a database that already holds customers unless --reset is given, so it can never append a
second pilot on top of real work.

This is a development and measurement tool, nothing else. NEVER point it at a real pharmacy database, at
production, or at any database whose data someone would miss: --reset drops the tables it is about to fill.
Run it only against a scratch file on your own machine, and delete that file when you are done.
"""
import argparse
import os
import random
import sys
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Money in this script is Decimal, like the columns it lands in (#2543). The random figures below are
# generated as floats because that is what random.uniform returns; _money takes the two decimals that are
# meant and makes them exact, and every running total is Decimal so no total is ever a binary approximation
# of the sum it claims to be.
CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def _money(value) -> Decimal:
    """The two decimals of a generated figure, as an exact Decimal."""
    return Decimal(str(value)).quantize(CENT, ROUND_HALF_UP)
sys.path.insert(0, str(ROOT / "backend"))


def parse_args():
    p = argparse.ArgumentParser(description="Seed a pilot-sized dataset into a scratch database.")
    p.add_argument("--database", default=os.environ.get("DATABASE_URL", ""),
                   help="SQLAlchemy URL (default: DATABASE_URL)")
    p.add_argument("--customers", type=int, default=5000)
    p.add_argument("--medicines", type=int, default=3000)
    p.add_argument("--sales", type=int, default=20000)
    p.add_argument("--suppliers", type=int, default=250)
    p.add_argument("--purchase-orders", type=int, default=600)
    p.add_argument("--months", type=int, default=12)
    p.add_argument("--seed", type=int, default=20261205)
    p.add_argument("--reset", action="store_true", help="drop every table first")
    p.add_argument("--i-know-this-drops-everything", action="store_true", dest="drops_everything",
                   help="required with --reset: confirms the target really is a scratch database")
    return p.parse_args()


FIRST = ["أحمد", "محمد", "محمود", "مصطفى", "إبراهيم", "يوسف", "عمر", "خالد", "حسن", "علي", "طارق", "سامي",
         "فاطمة", "منى", "هدى", "سارة", "نور", "أمينة", "هبة", "رانيا", "سلمى", "مي", "دعاء", "إيمان"]
FAMILY = ["السيد", "عبد الرحمن", "حسن", "الشريف", "الجندي", "فهمي", "عبده", "سليمان", "منصور", "الطحاوي",
          "الشاذلي", "بدوي", "القاضي", "الحلواني", "رمضان", "زكي", "شعبان", "العشري", "مبارك", "الديب"]
DISTRICTS = ["شارع الجمهورية", "حي الشيخ زايد", "شارع الثلاثيني", "حي الإسماعيلية الأول", "شارع سعد زغلول",
             "ميدان المحطة", "شارع التحرير", "حي السلام", "شارع ٢٣ يوليو", "منطقة الحكر"]
FORMS = ["أقراص", "كبسولات", "شراب", "أمبولات", "مرهم", "قطرة", "لبوس", "فيال"]
DRUGS = ["بنادول", "أوجمنتين", "كونكور", "لوسك", "فولتارين", "أموكسيل", "زنتاك", "كلاريتين", "فنتولين",
         "أسبوسيد", "كتافلام", "موتيليوم", "زاناكس", "سيريتايد", "لانتوس", "نوفاسك", "كابرتون", "ألبيزين"]
STRENGTHS = ["٥ مجم", "١٠ مجم", "٢٥٠ مجم", "٥٠٠ مجم", "١ جم", "٢٠ مجم", "٤٠ مجم", "١٠٠ مجم"]
# The same lists in English, in the same order, so a demo row reads like a medicine in either language instead of
# "Medicine 1" in one column and a real name in the other.
DRUGS_EN = ["Panadol", "Augmentin", "Concor", "Losec", "Voltaren", "Amoxil", "Zantac", "Claritine", "Ventolin",
            "Aspocid", "Cataflam", "Motilium", "Xanax", "Seretide", "Lantus", "Novasc", "Capoten", "Albizin"]
STRENGTHS_EN = ["5 mg", "10 mg", "250 mg", "500 mg", "1 g", "20 mg", "40 mg", "100 mg"]
FORMS_EN = ["Tablets", "Capsules", "Syrup", "Ampoules", "Ointment", "Drops", "Suppositories", "Vials"]
SUPPLIERS = ["شركة النيل للأدوية", "ابن سينا فارما", "مصطفى محمود للتوزيع", "فارما أوفرسيز", "المتحدة للأدوية",
             "الأهرام للمستحضرات", "دلتا فارما", "الشرق للتوريدات الطبية", "سيف للأدوية", "أوباري فارما"]


SCRATCH_HINTS = ("pilot", "dev", "test", "scratch", "local", "tmp")


def looks_scratch(database: str) -> bool:
    """True when the target is obviously a throwaway database: its name says so, or it is a sqlite file inside
    the repo. Anything else - a server URL, a shared database - is treated as real and refused."""
    url = database.lower()
    if any(hint in url for hint in SCRATCH_HINTS):
        return True
    if url.startswith("sqlite"):
        path = url.split("sqlite:///")[-1].split("?")[0]
        try:
            Path(path).resolve().relative_to(ROOT)
            return True
        except ValueError:
            return False
    return False


def main():
    args = parse_args()
    if not args.database:
        raise SystemExit("give --database (or set DATABASE_URL): generated data must not land in the repo")
    if not looks_scratch(args.database):
        raise SystemExit(
            f"refusing to write pilot data into {args.database!r}: it does not look like a scratch database. "
            "Point it at a throwaway file (a name with pilot/dev/test/scratch in it, or a sqlite file inside the repo)."
        )
    if args.reset and not args.drops_everything:
        raise SystemExit(
            "--reset drops every table in that database. Re-run with --i-know-this-drops-everything once you are "
            "sure the target is scratch."
        )
    os.environ["DATABASE_URL"] = args.database
    os.environ.setdefault("PHARMACORE_BACKUP_DIR", "/tmp/pilot/backups")

    from sqlalchemy import insert, text

    from app.core import clock
    from app.core.database import Base, SessionLocal, engine
    from app.core.security import hash_password
    from app.models import (Branch, Customer, CustomerPayment, Medicine, MedicineBatch, PurchaseOrder,
                            PurchaseOrderItem, Register, Sale, SaleItem, SaleReturn, Supplier, SystemSetting, User)

    random.seed(args.seed)
    if args.reset:
        Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        if db.query(Customer.id).first():
            raise SystemExit("this database already holds customers; pass --reset to rebuild it")
        now = clock.now().replace(microsecond=0)
        started = datetime.now()

        # --- pharmacy, branch, drawer, staff -------------------------------------------------
        for k, v in (("pharmacy_name_ar", "صيدلية النور"), ("pharmacy_name_en", "Al Nour Pharmacy"),
                     ("currency", "EGP"), ("currency_symbol_ar", "ج.م"), ("tax_rate", "0"),
                     ("pricing_policy", "default_price")):
            db.add(SystemSetting(key=k, value=v))
        branch = Branch(name_en="Main Branch", name_ar="الفرع الرئيسي", code="BR-PILOT-01", is_main=True, is_active=True)
        db.add(branch)
        db.flush()
        db.add(Register(branch_id=branch.id, name="Main", is_active=True))
        owner = User(username="owner", full_name_en="Owner", full_name_ar="يوسف حسن", role="admin", branch_id=branch.id,
                     password_hash=hash_password("owner12345"), salary=1.0, is_active=True, token_version=0)
        db.add(owner)
        staff = []
        for i in range(6):
            staff.append(User(username=f"pharm{i + 1}", full_name_en=f"Pharmacist {i + 1}", full_name_ar=f"صيدلي {i + 1}",
                              role="pharmacist" if i < 4 else "assistant", branch_id=branch.id,
                              password_hash=hash_password("pharm12345"), salary=_money(6000), is_active=True, token_version=0))
        db.add_all(staff)
        db.commit()
        branch_id, owner_id = branch.id, owner.id
        staff_ids = [s.id for s in staff]

        # --- suppliers ----------------------------------------------------------------------
        sup_rows = []
        for i in range(args.suppliers):
            base = SUPPLIERS[i % len(SUPPLIERS)]
            sup_rows.append(dict(name_en=f"{base} {i // len(SUPPLIERS) + 1}", name_ar=f"{base} {i // len(SUPPLIERS) + 1}",
                                 contact_person=random.choice(FIRST) + " " + random.choice(FAMILY),
                                 phone="010" + f"{random.randint(0, 99999999):08d}", email="", address=random.choice(DISTRICTS),
                                 tax_id=f"{random.randint(100, 999)}-{random.randint(100, 999)}", payment_terms="30 days",
                                 balance_due=_money(random.uniform(0, 40000)), is_active=True, created_at=now - timedelta(days=400)))
        db.execute(insert(Supplier), sup_rows)
        db.commit()
        supplier_ids = [r[0] for r in db.query(Supplier.id).all()]

        # --- medicines and their lots -------------------------------------------------------
        med_rows, batch_rows = [], []
        for i in range(args.medicines):
            j = i % len(DRUGS)
            batch_no = i // len(DRUGS) + 1
            name_ar = f"{DRUGS[j]} {STRENGTHS[j % len(STRENGTHS)]} {FORMS[i % len(FORMS)]} {batch_no}"
            name_en = f"{DRUGS_EN[j]} {STRENGTHS_EN[j % len(STRENGTHS_EN)]} {FORMS_EN[i % len(FORMS_EN)]} {batch_no}"
            buy = _money(random.uniform(5, 300))
            sell = _money(float(buy) * random.uniform(1.2, 1.7))
            med_rows.append(dict(name_en=name_en, name_ar=name_ar, barcode=f"62{200000 + i}", purchase_price=buy,
                                 selling_price=sell, min_stock=5, strips_per_box=1, tablets_per_strip=1, is_active=True))
        db.execute(insert(Medicine), med_rows)
        db.commit()
        meds = db.query(Medicine.id, Medicine.purchase_price, Medicine.selling_price).all()
        for mid, buy, sell in meds:
            for lot in range(random.choice((1, 1, 1, 2))):
                qty = random.choice((20, 40, 60, 100, 200))
                batch_rows.append(dict(medicine_id=mid, branch_id=branch_id, batch_number=f"B{mid}-{lot + 1}",
                                       quantity=qty, initial_quantity=qty, purchase_price=buy, selling_price=sell,
                                       expiry_date=clock.today() + timedelta(days=random.randint(30, 900)),
                                       status="active"))
        db.execute(insert(MedicineBatch), batch_rows)
        db.commit()
        batches = db.query(MedicineBatch.id, MedicineBatch.medicine_id).all()

        # --- customers ----------------------------------------------------------------------
        cust_rows, phones = [], set()
        for i in range(args.customers):
            ph = "01" + f"{random.randint(0, 999999999):09d}"
            while ph in phones:
                ph = "01" + f"{random.randint(0, 999999999):09d}"
            phones.add(ph)
            cust_rows.append(dict(name_ar=f"{random.choice(FIRST)} {random.choice(FAMILY)}", name_en=f"Customer {i + 1}",
                                  phone=ph, email="", address=random.choice(DISTRICTS), allergies="", chronic_conditions="",
                                  notes="", loyalty_points=random.choice((0, 0, 5, 20, 60)), debt_balance=ZERO,
                                  credit_limit=random.choice((None, None, _money(500), _money(1000), _money(3000))),
                                  is_active=True))
        db.execute(insert(Customer), cust_rows)
        db.commit()
        customers = [r[0] for r in db.query(Customer.id).order_by(Customer.id).all()]

        # --- a year of sales ----------------------------------------------------------------
        methods = ["cash"] * 70 + ["card"] * 15 + ["wallet"] * 10 + ["credit"] * 5
        window_start = now - timedelta(days=30 * args.months)
        sale_rows, item_plan = [], []
        for i in range(args.sales):
            when = window_start + timedelta(seconds=int(random.random() * (now - window_start).total_seconds()))
            picks = random.sample(meds, k=random.choice((1, 1, 2, 2, 3)))
            gross = ZERO
            lines = []
            for mid, buy, sell in picks:
                qty = random.choice((1, 1, 2, 3, 5))
                gross += (sell * qty).quantize(CENT, ROUND_HALF_UP)
                lines.append((mid, qty, sell, buy))
            discount = (gross * Decimal(str(random.choice((0, 0, 0, 0.05))))).quantize(CENT, ROUND_HALF_UP)
            total = (gross - discount).quantize(CENT, ROUND_HALF_UP)
            method = random.choice(methods)
            cust = random.choice(customers) if random.random() < 0.65 else None
            sale_rows.append(dict(invoice_number=f"INV-{window_start.year}-{i + 1:06d}", branch_id=branch_id,
                                  customer_id=cust, cashier_id=random.choice(staff_ids), subtotal=gross,
                                  discount_amount=discount, tax_amount=ZERO, total_amount=total,
                                  total_cost=sum((b * q for _m, q, _s, b in lines), ZERO).quantize(CENT, ROUND_HALF_UP),
                                  amount_paid=ZERO if method == "credit" else total, change_amount=ZERO,
                                  payment_method=method, status="completed", delivery_status="none",
                                  delivery_collected=ZERO, cash_at_door=False, created_at=when))
            item_plan.append(lines)
        # a chronic patient buys every month for years: 20 of them carry hundreds of invoices, which is what
        # the statement has to stay fast on (and what the demo data never has)
        for k in range(min(20, len(customers))):
            chronic = customers[k]
            for j in range(300):
                when = window_start + timedelta(seconds=int(random.random() * (now - window_start).total_seconds()))
                picks = random.sample(meds, k=random.choice((1, 2)))
                gross = ZERO
                lines = []
                for mid, buy, sell in picks:
                    qty = random.choice((1, 1, 2, 3))
                    gross += (sell * qty).quantize(CENT, ROUND_HALF_UP)
                    lines.append((mid, qty, sell, buy))
                total = gross.quantize(CENT, ROUND_HALF_UP)
                method = random.choice(("credit", "credit", "cash", "card"))
                sale_rows.append(dict(invoice_number=f"INV-C{k + 1}-{j + 1:04d}", branch_id=branch_id, customer_id=chronic,
                                      cashier_id=random.choice(staff_ids), subtotal=gross, discount_amount=ZERO, tax_amount=ZERO,
                                      total_amount=total, total_cost=sum((b * q for _m, q, _s, b in lines), ZERO).quantize(CENT, ROUND_HALF_UP),
                                      amount_paid=ZERO if method == "credit" else total, change_amount=ZERO,
                                      payment_method=method, status="completed", delivery_status="none",
                                      delivery_collected=ZERO, cash_at_door=False, created_at=when))
                item_plan.append(lines)

        db.execute(insert(Sale), sale_rows)
        db.commit()
        sale_ids = [r[0] for r in db.query(Sale.id).order_by(Sale.id).all()]
        batch_of = {}
        for bid, mid in batches:
            batch_of.setdefault(mid, bid)
        item_rows = []
        med_names = {mid: (en, ar) for mid, en, ar in db.query(Medicine.id, Medicine.name_en, Medicine.name_ar).all()}
        for sale_id, lines in zip(sale_ids, item_plan):
            for mid, qty, sell, buy in lines:
                item_rows.append(dict(sale_id=sale_id, medicine_id=mid, batch_id=batch_of.get(mid), medicine_name_en=med_names.get(mid, ("", ""))[0],
                                      medicine_name_ar=med_names.get(mid, ("", ""))[1], batch_number="", quantity=qty, unit="box", unit_price=sell,
                                      unit_cost=buy, discount_amount=ZERO, line_total=(sell * qty).quantize(CENT, ROUND_HALF_UP)))
        db.execute(insert(SaleItem), item_rows)
        db.commit()

        # --- returns, payments, and the debt they leave behind ------------------------------
        sale_facts = db.query(Sale.id, Sale.customer_id, Sale.total_amount, Sale.payment_method, Sale.created_at).all()
        ret_rows, pay_rows = [], []
        debt = {}
        for sid, cid, total, method, when in sale_facts:
            if cid is None:
                continue
            if method == "credit":
                debt[cid] = debt.get(cid, ZERO) + total
            if random.random() < 0.08:
                refund = (total * Decimal(str(random.choice((1.0, 0.5))))).quantize(CENT, ROUND_HALF_UP)
                ret_rows.append(dict(sale_id=sid, branch_id=branch_id, user_id=random.choice(staff_ids),
                                     refund_method="credit" if method == "credit" else random.choice(("cash", "card")),
                                     refund_amount=refund, company_part=ZERO, debt_part=ZERO, reason="مرتجع",
                                     created_at=min(when + timedelta(days=random.randint(0, 20)), now)))
                if method == "credit":
                    debt[cid] = max(ZERO, debt.get(cid, ZERO) - refund)
        for _ in range(args.customers // 2):
            cid = random.choice(customers)
            amount = _money(random.uniform(20, 400))
            pay_rows.append(dict(customer_id=cid, branch_id=branch_id, user_id=random.choice(staff_ids), amount=amount,
                                 method=random.choice(("cash", "cash", "card")), note="", created_at=now - timedelta(days=random.randint(0, 300))))
            if cid in debt:
                debt[cid] = max(ZERO, debt[cid] - amount)
        db.execute(insert(SaleReturn), ret_rows)
        db.execute(insert(CustomerPayment), pay_rows)
        db.commit()
        for cid, amount in debt.items():
            # through the ORM so the Decimal binds as the column's own type; a raw text() parameter hands the
            # driver a Decimal it refuses, and float() there would put a double back into the balance
            db.query(Customer).filter(Customer.id == cid).update({Customer.debt_balance: amount})
        db.commit()

        # --- purchase orders ----------------------------------------------------------------
        po_rows, po_items = [], []
        for i in range(args.purchase_orders):
            when = min(window_start + timedelta(days=random.randint(0, 30 * args.months)), now)
            picks = random.sample(meds, k=random.randint(3, 10))
            total = sum((buy * random.randint(10, 200) for _m, buy, _s in picks), ZERO).quantize(CENT, ROUND_HALF_UP)
            status = random.choice(("received", "received", "partial", "pending", "pending"))
            po_rows.append(dict(po_number=f"PO-{window_start.year}-{i + 1:05d}", supplier_id=random.choice(supplier_ids),
                                branch_id=branch_id, status=status, approval_status="approved", approved_by=owner_id,
                                approved_at=when, total_amount=total, paid_amount=total if status == "received" else ZERO,
                                tax_amount=ZERO, order_date=when.date(),
                                expected_date=(when + timedelta(days=7)).date(),
                                received_date=min(when + timedelta(days=6), now).date() if status == "received" else None,
                                notes="", created_by=owner_id, created_at=when))
        db.execute(insert(PurchaseOrder), po_rows)
        db.commit()
        pos = db.query(PurchaseOrder.id).all()
        for (pid,) in pos:
            for mid, buy, _sell in random.sample(meds, k=random.randint(3, 10)):
                qty = random.randint(10, 200)
                po_items.append(dict(purchase_order_id=pid, medicine_id=mid, quantity_ordered=qty,
                                     quantity_received=qty, unit_cost=buy, batch_number=f"PO{pid}",
                                     expiry_date=clock.today() + timedelta(days=500)))
        db.execute(insert(PurchaseOrderItem), po_items)
        db.commit()

        counts = {t: db.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar()
                  for t in ("customers", "medicines", "medicine_batches", "sales", "sale_items", "sale_returns",
                            "customer_payments", "suppliers", "purchase_orders", "purchase_order_items")}
        print(f"seeded in {(datetime.now() - started).total_seconds():.1f}s:", counts)
        print("login: owner / owner12345, pharmacist pharm1 / pharm12345")
    finally:
        db.close()
        engine.dispose()


if __name__ == "__main__":
    main()

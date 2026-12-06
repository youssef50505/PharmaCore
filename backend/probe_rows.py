import os, sys, tempfile, datetime as dt
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mktemp(suffix='.db')}"
from fastapi.testclient import TestClient
from app.main import app
from app.core.database import SessionLocal, Base, engine
from app.core.clock import today, now
from app.models import Customer, Medicine, MedicineBatch, Sale, SaleReturn, CustomerPayment, Expense
from app.modules.platform.seed import seed_database
from app.shared.pdf import _sale_receipt_rows, _return_receipt_rows

Base.metadata.drop_all(bind=engine); Base.metadata.create_all(bind=engine)
db = SessionLocal(); seed_database(db)
for model in (Sale, SaleReturn, CustomerPayment, Expense):
    for row in db.query(model).all():
        row.created_at = now() - dt.timedelta(days=10)
db.commit()
med = Medicine(name_en="Panadol", name_ar="بانادول", barcode="ROWS-1", strips_per_box=2, tablets_per_strip=12,
               purchase_price=25, selling_price=36.50)
db.add(med); db.flush()
# batch A: 6 loose tablets only; batch B: 5 boxes
db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="MB-A", quantity=0, loose_units=6,
                     purchase_price=25, selling_price=36.50, expiry_date=today()+dt.timedelta(days=200)))
db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="MB-B", quantity=5, loose_units=0,
                     purchase_price=25, selling_price=36.50, expiry_date=today()+dt.timedelta(days=400)))
db.commit(); med_id = med.id; db.close()

c = TestClient(app)
r = c.post("/api/auth/login", json={"username":"admin","password":"admin123"}); assert r.status_code==200, r.text
h = {"Authorization": f"Bearer {r.json()['access_token']}"}
r = c.post("/api/shifts/open", headers=h, json={"branch_id":1,"opening_cash":500}); assert r.status_code==200, r.text
# 1) a sale spanning two batches: sell 1 strip
r = c.post("/api/sales", headers=h, json={"branch_id":1,"payment_method":"cash","amount_paid":18.25,
    "items":[{"medicine_id":med_id,"quantity":1,"unit":"strip"}]})
print("strip sale:", r.status_code, {k:r.json().get(k) for k in ("total_amount",)} if r.status_code==200 else r.text[:200])
if r.status_code==200:
    db = SessionLocal()
    s = db.query(Sale).filter(Sale.id==r.json()["id"]).first()
    for row in _sale_receipt_rows(s): print("  SALE ROW:", row)
    db.close()
# 2) a box sold, then a strip returned
r = c.post("/api/sales", headers=h, json={"branch_id":1,"payment_method":"cash","amount_paid":36.50,
    "items":[{"medicine_id":med_id,"quantity":1,"unit":"box"}]})
print("box sale:", r.status_code)
sale2 = r.json(); item2 = sale2["items"][0]["id"]
r = c.post(f"/api/sales/{sale2['id']}/returns", headers=h, json={"items":[{"sale_item_id":item2,"quantity":1,"unit":"strip"}],"reason":"probe"})
print("strip return on a box sale:", r.status_code, r.text[:300] if r.status_code!=200 else "")
if r.status_code==200:
    db = SessionLocal()
    ret = db.query(SaleReturn).filter(SaleReturn.id==r.json()["id"]).first()
    print("  refund_amount", ret.refund_amount)
    for row in _return_receipt_rows(ret): print("  RETURN ROW:", row)
    db.close()

import os, signal, subprocess, time, urllib.request
env = dict(os.environ, DATABASE_URL='sqlite:////tmp/qc/fin.db', PHARMACORE_DEMO_DATA='0')
for f in ('/tmp/qc/fin.db',):
    if os.path.exists(f): os.remove(f)
be = subprocess.Popen(['/tmp/venv/bin/python','-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8000'], cwd='/tmp/PharmaCore/backend', env=env, stdout=open('/tmp/qc/be_fin.log','w'), stderr=subprocess.STDOUT, start_new_session=True)
fe = subprocess.Popen(['npm','run','dev'], cwd='/tmp/PharmaCore/frontend', stdout=open('/tmp/qc/fe_fin.log','w'), stderr=subprocess.STDOUT, start_new_session=True)

def seed():
    import json, urllib.request, urllib.error, sqlite3
    def call(path, body=None, tok=None, method=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request('http://127.0.0.1:8000'+path, data=data, method=method or ('POST' if data is not None else 'GET'))
        req.add_header('content-type','application/json')
        if tok: req.add_header('Authorization','Bearer '+tok)
        try:
            with urllib.request.urlopen(req, timeout=20) as r: return r.status, json.loads(r.read().decode() or 'null')
        except urllib.error.HTTPError as e: return e.code, None
    call('/api/setup/bootstrap', dict(pharmacy_name_ar='صيدلية', pharmacy_name_en='P', branch_name_ar='فرع', branch_name_en='B', owner_username='owner', owner_full_name_ar='م', owner_full_name_en='O', owner_password='Str0ngPass!23', tax_rate='14'))
    s,b = call('/api/auth/login', {'username':'owner','password':'Str0ngPass!23'}); tok=b['access_token']
    s,sup = call('/api/suppliers', dict(name_en='S', name_ar='س', phone='01000000002', address='x', contact_person='q'), tok)
    s,med = call('/api/medicines', dict(name_en='B', name_ar='ب', barcode='6221000000028', category='analgesic', purchase_price=50, selling_price=100, min_stock=1, strips_per_box=1, tablets_per_strip=1, branch_id=1), tok)
    s,po = call('/api/purchases', dict(supplier_id=sup['id'], branch_id=1, tax_amount=0, items=[{'medicine_id':med['id'],'quantity_ordered':20,'unit_cost':50}]), tok)
    c=sqlite3.connect('/tmp/qc/fin.db'); iid=c.execute('select id from purchase_order_items where purchase_order_id=?',(po['id'],)).fetchone()[0]; c.close()
    call('/api/purchases/%d/receive'%po['id'], {'items':[{'item_id':iid,'quantity_received':20,'batch_number':'B1','expiry_date':'2029-12-31'}]}, tok)
    call('/api/shifts/open', {'branch_id':1,'opening_cash':500}, tok)
    for qty in (3,5,2):
        call('/api/sales', dict(branch_id=1, items=[{'medicine_id':med['id'],'quantity':qty}], payment_method='cash', amount_paid=qty*114, tax_rate=14), tok)
    call('/api/finance/expenses', dict(branch_id=1, expense_date='2026-12-05', category='rent', description='إيجار', payment_method='cash', amount=250), tok)
    print('seeded', flush=True)

def up(u):
    try:
        with urllib.request.urlopen(u, timeout=2) as r: return r.status < 500
    except Exception: return False
try:
    t0=time.time()
    while time.time()-t0 < 90:
        if up('http://127.0.0.1:8000/api/health') and up('http://127.0.0.1:5173/'): print('up %.0fs'%(time.time()-t0), flush=True); break
        time.sleep(1)
    seed()
    r = subprocess.run(['node','qc-fin-zeros.mjs'], cwd='/tmp/PharmaCore/frontend', timeout=110, capture_output=True, text=True)
    print(r.stdout[-6000:]); print('ERR', r.stderr[-1500:])
finally:
    for p in (be, fe):
        try: os.killpg(os.getpgid(p.pid), signal.SIGTERM)
        except Exception: pass

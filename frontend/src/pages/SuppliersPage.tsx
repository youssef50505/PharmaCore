import React, { useEffect, useState } from 'react';
import { Truck, Plus, PackageCheck, CreditCard, X } from 'lucide-react';
import { apiRequest } from '../api';
import { useApp } from '../context/AppContext';
import { MedicineItem } from '../types';

export const SuppliersPage: React.FC = () => {
  const { lang, pick, money, branches, selectedBranchId, notify } = useApp();
  const [tab, setTab] = useState<'orders' | 'suppliers'>('orders');
  const [suppliers, setSuppliers] = useState<any[]>([]);
  const [orders, setOrders] = useState<any[]>([]);
  const [medicines, setMedicines] = useState<MedicineItem[]>([]);

  const [supModal, setSupModal] = useState(false);
  const [poModal, setPoModal] = useState(false);
  const [paySupplier, setPaySupplier] = useState<any>(null);
  const [receivePO, setReceivePO] = useState<any>(null);

  const [supForm, setSupForm] = useState({ name_en: '', name_ar: '', contact_person: '', phone: '', email: '', address: '', payment_terms: 'Net 30' });
  const [payForm, setPayForm] = useState({ amount: 1000, payment_method: 'bank_transfer', reference_no: '', notes: '' });
  const [poForm, setPoForm] = useState({
    supplier_id: '',
    branch_id: selectedBranchId || branches[0]?.id || 1,
    notes: '',
    items: [{ medicine_id: '', quantity_ordered: 20, unit_cost: 50 }],
  });
  const [receiveLines, setReceiveLines] = useState<any[]>([]);

  const load = async () => {
    const [sups, pos, meds] = await Promise.all([
      apiRequest<any[]>('/api/suppliers'),
      apiRequest<any[]>(`/api/purchases${selectedBranchId ? `?branch_id=${selectedBranchId}` : ''}`),
      apiRequest<MedicineItem[]>('/api/medicines'),
    ]);
    setSuppliers(sups);
    setOrders(pos);
    setMedicines(meds);
  };

  useEffect(() => {
    load();
  }, [selectedBranchId]);

  const handleAddSupplier = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await apiRequest('/api/suppliers', { method: 'POST', body: JSON.stringify(supForm) });
      notify('Supplier added');
      setSupModal(false);
      setSupForm({ name_en: '', name_ar: '', contact_person: '', phone: '', email: '', address: '', payment_terms: 'Net 30' });
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  const handlePaySupplier = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await apiRequest('/api/suppliers/payments', {
        method: 'POST',
        body: JSON.stringify({ supplier_id: paySupplier.id, ...payForm, amount: Number(payForm.amount) }),
      });
      notify('Supplier payment recorded');
      setPaySupplier(null);
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  const handleCreatePO = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const cleanItems = poForm.items
        .filter((i) => i.medicine_id)
        .map((i) => ({
          medicine_id: Number(i.medicine_id),
          quantity_ordered: Number(i.quantity_ordered),
          unit_cost: Number(i.unit_cost),
        }));
      await apiRequest('/api/purchases', {
        method: 'POST',
        body: JSON.stringify({
          supplier_id: Number(poForm.supplier_id),
          branch_id: Number(poForm.branch_id),
          notes: poForm.notes,
          items: cleanItems,
        }),
      });
      notify('Purchase order created');
      setPoModal(false);
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  const openReceive = (po: any) => {
    setReceivePO(po);
    setReceiveLines(
      po.items.map((it: any) => ({
        item_id: it.id,
        name: pick(it.medicine_name_en, it.medicine_name_ar),
        quantity_received: it.quantity_ordered,
        batch_number: `B${new Date().getFullYear()}-${it.medicine_id}${Math.floor(10 + Math.random() * 89)}`,
        expiry_date: new Date(Date.now() + 450 * 86400000).toISOString().slice(0, 10),
      }))
    );
  };

  const handleReceiveSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await apiRequest(`/api/purchases/${receivePO.id}/receive`, {
        method: 'POST',
        body: JSON.stringify({
          items: receiveLines.map((l) => ({
            item_id: l.item_id,
            quantity_received: Number(l.quantity_received),
            batch_number: l.batch_number,
            expiry_date: l.expiry_date,
          })),
        }),
      });
      notify('Purchase order received & stock batches created!');
      setReceivePO(null);
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-xl bg-white border border-slate-200 p-1">
          <button
            onClick={() => setTab('orders')}
            className={`px-4 py-2 rounded-lg text-xs font-bold cursor-pointer ${tab === 'orders' ? 'bg-teal-700 text-white' : 'text-slate-600'}`}
          >
            {lang === 'ar' ? 'أوامر الشراء' : 'Purchase Orders'} ({orders.length})
          </button>
          <button
            onClick={() => setTab('suppliers')}
            className={`px-4 py-2 rounded-lg text-xs font-bold cursor-pointer ${tab === 'suppliers' ? 'bg-teal-700 text-white' : 'text-slate-600'}`}
          >
            {lang === 'ar' ? 'الموردون والمديونيات' : 'Suppliers & Payables'} ({suppliers.length})
          </button>
        </div>

        <div className="flex gap-2">
          <button
            onClick={() => setSupModal(true)}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-bold cursor-pointer"
          >
            <Truck className="w-4 h-4" />
            {lang === 'ar' ? 'مورد جديد' : 'New Supplier'}
          </button>
          <button
            onClick={() => setPoModal(true)}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer"
          >
            <Plus className="w-4 h-4" />
            {lang === 'ar' ? 'أمر شراء جديد' : 'New Purchase Order'}
          </button>
        </div>
      </div>

      {tab === 'orders' ? (
        <div className="space-y-3">
          {orders.map((po) => (
            <div key={po.id} className="bg-white rounded-2xl border border-slate-200 p-5">
              <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-slate-100">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="font-mono font-bold text-teal-700">{po.po_number}</span>
                    <span
                      className={`px-2 py-0.5 rounded-full text-[11px] font-bold uppercase ${
                        po.status === 'received' ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-800'
                      }`}
                    >
                      {po.status}
                    </span>
                  </div>
                  <div className="text-xs text-slate-600 mt-1">
                    {pick(po.supplier_name_en, po.supplier_name_ar)} • {po.branch_name_en} • {po.order_date}
                  </div>
                </div>
                <div className="flex items-center gap-3">
                  <div className="text-end">
                    <div className="text-sm font-extrabold text-slate-900">{money(po.total_amount)}</div>
                    <div className="text-[11px] text-slate-400">Paid: {money(po.paid_amount)}</div>
                  </div>
                  {po.status !== 'received' && (
                    <button
                      onClick={() => openReceive(po)}
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold cursor-pointer"
                    >
                      <PackageCheck className="w-4 h-4" />
                      {lang === 'ar' ? 'استلام وإضافة للمخزون' : 'Receive into Stock'}
                    </button>
                  )}
                </div>
              </div>
              <div className="mt-3 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
                {po.items.map((it: any) => (
                  <div key={it.id} className="p-2.5 rounded-xl bg-slate-50 text-xs flex justify-between">
                    <div>
                      <div className="font-semibold">{pick(it.medicine_name_en, it.medicine_name_ar)}</div>
                      <div className="text-[11px] text-slate-400">Qty: {it.quantity_ordered} × {money(it.unit_cost)}</div>
                    </div>
                    <div className="font-bold">{money(it.line_total)}</div>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {suppliers.map((s) => (
            <div key={s.id} className="bg-white rounded-2xl border border-slate-200 p-5 flex flex-col justify-between gap-3">
              <div>
                <div className="flex items-start justify-between">
                  <div>
                    <h3 className="font-bold text-slate-900">{pick(s.name_en, s.name_ar)}</h3>
                    <div className="text-xs text-slate-500">{s.contact_person} • {s.phone}</div>
                  </div>
                  <span className="px-2.5 py-1 rounded-full bg-slate-100 text-xs font-semibold text-slate-600">{s.payment_terms}</span>
                </div>
                <div className="text-xs text-slate-500 mt-2">{s.address}</div>
              </div>
              <div className="pt-3 border-t border-slate-100 flex items-center justify-between">
                <div>
                  <div className="text-[11px] text-slate-400">{lang === 'ar' ? 'الرصيد المستحق للمورد' : 'Outstanding Payable'}</div>
                  <div className={`text-base font-extrabold ${s.balance_due > 0 ? 'text-rose-600' : 'text-emerald-700'}`}>
                    {money(s.balance_due)}
                  </div>
                </div>
                {s.balance_due > 0 && (
                  <button
                    onClick={() => {
                      setPaySupplier(s);
                      setPayForm({ amount: s.balance_due, payment_method: 'bank_transfer', reference_no: '', notes: '' });
                    }}
                    className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer"
                  >
                    <CreditCard className="w-4 h-4" />
                    {lang === 'ar' ? 'سداد دفعة' : 'Record Payment'}
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* New Supplier Modal */}
      {supModal && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-3xl w-full max-w-lg p-6 shadow-2xl">
            <div className="flex justify-between items-center mb-4">
              <h3 className="font-bold">Add Supplier</h3>
              <button onClick={() => setSupModal(false)}><X className="w-5 h-5" /></button>
            </div>
            <form onSubmit={handleAddSupplier} className="grid grid-cols-2 gap-3 text-sm">
              <input required placeholder="English Name *" value={supForm.name_en} onChange={(e) => setSupForm({ ...supForm, name_en: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input required placeholder="الاسم بالعربية *" value={supForm.name_ar} onChange={(e) => setSupForm({ ...supForm, name_ar: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input placeholder="Contact Person" value={supForm.contact_person} onChange={(e) => setSupForm({ ...supForm, contact_person: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input placeholder="Phone" value={supForm.phone} onChange={(e) => setSupForm({ ...supForm, phone: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input placeholder="Email" value={supForm.email} onChange={(e) => setSupForm({ ...supForm, email: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input placeholder="Payment Terms (e.g. Net 30)" value={supForm.payment_terms} onChange={(e) => setSupForm({ ...supForm, payment_terms: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input placeholder="Address" value={supForm.address} onChange={(e) => setSupForm({ ...supForm, address: e.target.value })} className="col-span-2 px-3 py-2 rounded-xl border border-slate-200" />
              <div className="col-span-2 flex justify-end gap-2 pt-2">
                <button type="button" onClick={() => setSupModal(false)} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold">Cancel</button>
                <button type="submit" className="px-5 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold">Save Supplier</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* New PO Modal */}
      {poModal && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-3xl w-full max-w-2xl max-h-[88vh] overflow-y-auto p-6 shadow-2xl">
            <div className="flex justify-between items-center mb-4">
              <h3 className="font-bold">Create Purchase Order</h3>
              <button onClick={() => setPoModal(false)}><X className="w-5 h-5" /></button>
            </div>
            <form onSubmit={handleCreatePO} className="space-y-4 text-sm">
              <div className="grid grid-cols-2 gap-3">
                <select required value={poForm.supplier_id} onChange={(e) => setPoForm({ ...poForm, supplier_id: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200 bg-white">
                  <option value="">-- Select Supplier --</option>
                  {suppliers.map((s) => <option key={s.id} value={s.id}>{pick(s.name_en, s.name_ar)}</option>)}
                </select>
                <select value={poForm.branch_id} onChange={(e) => setPoForm({ ...poForm, branch_id: Number(e.target.value) })} className="px-3 py-2 rounded-xl border border-slate-200 bg-white">
                  {branches.map((b) => <option key={b.id} value={b.id}>{pick(b.name_en, b.name_ar)}</option>)}
                </select>
              </div>
              <div className="space-y-2">
                {poForm.items.map((item, idx) => (
                  <div key={idx} className="grid grid-cols-12 gap-2 items-center">
                    <select
                      required
                      value={item.medicine_id}
                      onChange={(e) => {
                        const med = medicines.find((m) => m.id === Number(e.target.value));
                        const next = [...poForm.items];
                        next[idx] = { ...next[idx], medicine_id: e.target.value, unit_cost: med ? med.purchase_price : next[idx].unit_cost };
                        setPoForm({ ...poForm, items: next });
                      }}
                      className="col-span-6 px-2.5 py-2 rounded-xl border border-slate-200 bg-white text-xs"
                    >
                      <option value="">-- Medicine --</option>
                      {medicines.map((m) => <option key={m.id} value={m.id}>{pick(m.name_en, m.name_ar)}</option>)}
                    </select>
                    <input
                      type="number"
                      min={1}
                      value={item.quantity_ordered}
                      onChange={(e) => {
                        const next = [...poForm.items];
                        next[idx].quantity_ordered = Number(e.target.value);
                        setPoForm({ ...poForm, items: next });
                      }}
                      placeholder="Qty"
                      className="col-span-3 px-2.5 py-2 rounded-xl border border-slate-200 text-xs"
                    />
                    <input
                      type="number"
                      step="0.01"
                      value={item.unit_cost}
                      onChange={(e) => {
                        const next = [...poForm.items];
                        next[idx].unit_cost = Number(e.target.value);
                        setPoForm({ ...poForm, items: next });
                      }}
                      placeholder="Cost"
                      className="col-span-3 px-2.5 py-2 rounded-xl border border-slate-200 text-xs"
                    />
                  </div>
                ))}
                <button
                  type="button"
                  onClick={() => setPoForm({ ...poForm, items: [...poForm.items, { medicine_id: '', quantity_ordered: 15, unit_cost: 40 }] })}
                  className="text-xs font-bold text-teal-700 hover:underline cursor-pointer"
                >
                  + Add another item
                </button>
              </div>
              <input placeholder="Order Notes" value={poForm.notes} onChange={(e) => setPoForm({ ...poForm, notes: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-slate-200" />
              <div className="flex justify-end gap-2">
                <button type="button" onClick={() => setPoModal(false)} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold">Cancel</button>
                <button type="submit" className="px-5 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold">Create Order</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Receive PO Modal */}
      {receivePO && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-3xl w-full max-w-2xl p-6 shadow-2xl">
            <div className="flex justify-between items-center mb-4">
              <h3 className="font-bold">Receive {receivePO.po_number} into Stock</h3>
              <button onClick={() => setReceivePO(null)}><X className="w-5 h-5" /></button>
            </div>
            <form onSubmit={handleReceiveSubmit} className="space-y-3 text-xs">
              {receiveLines.map((l, idx) => (
                <div key={l.item_id} className="grid grid-cols-12 gap-2 items-center p-3 rounded-xl bg-slate-50">
                  <div className="col-span-4 font-bold">{l.name}</div>
                  <input
                    type="number"
                    min={1}
                    value={l.quantity_received}
                    onChange={(e) => {
                      const next = [...receiveLines];
                      next[idx].quantity_received = Number(e.target.value);
                      setReceiveLines(next);
                    }}
                    className="col-span-2 px-2 py-1.5 rounded-lg border border-slate-200 bg-white"
                  />
                  <input
                    required
                    value={l.batch_number}
                    onChange={(e) => {
                      const next = [...receiveLines];
                      next[idx].batch_number = e.target.value;
                      setReceiveLines(next);
                    }}
                    placeholder="Batch #"
                    className="col-span-3 px-2 py-1.5 rounded-lg border border-slate-200 bg-white font-mono"
                  />
                  <input
                    type="date"
                    required
                    value={l.expiry_date}
                    onChange={(e) => {
                      const next = [...receiveLines];
                      next[idx].expiry_date = e.target.value;
                      setReceiveLines(next);
                    }}
                    className="col-span-3 px-2 py-1.5 rounded-lg border border-slate-200 bg-white"
                  />
                </div>
              ))}
              <div className="flex justify-end gap-2 pt-3">
                <button type="button" onClick={() => setReceivePO(null)} className="px-4 py-2 rounded-xl border border-slate-200 font-bold">Cancel</button>
                <button type="submit" className="px-5 py-2 rounded-xl bg-emerald-600 text-white font-bold">Confirm Receipt & Create Batches</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Supplier Payment Modal */}
      {paySupplier && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-3xl w-full max-w-md p-6 shadow-2xl">
            <div className="flex justify-between items-center mb-4">
              <h3 className="font-bold">Pay {pick(paySupplier.name_en, paySupplier.name_ar)}</h3>
              <button onClick={() => setPaySupplier(null)}><X className="w-5 h-5" /></button>
            </div>
            <form onSubmit={handlePaySupplier} className="space-y-3 text-sm">
              <div>
                <label className="text-xs font-semibold text-slate-600">Amount (EGP)</label>
                <input type="number" step="0.01" required value={payForm.amount} onChange={(e) => setPayForm({ ...payForm, amount: Number(e.target.value) })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">Payment Method</label>
                <select value={payForm.payment_method} onChange={(e) => setPayForm({ ...payForm, payment_method: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200 bg-white">
                  <option value="bank_transfer">Bank Transfer</option>
                  <option value="cash">Cash</option>
                  <option value="cheque">Cheque</option>
                  <option value="instapay">InstaPay</option>
                </select>
              </div>
              <input placeholder="Reference Number" value={payForm.reference_no} onChange={(e) => setPayForm({ ...payForm, reference_no: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-slate-200" />
              <div className="flex justify-end gap-2 pt-2">
                <button type="button" onClick={() => setPaySupplier(null)} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold">Cancel</button>
                <button type="submit" className="px-5 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold">Confirm Payment</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};

import React, { useEffect, useRef, useState } from 'react';
import {
  ScanBarcode,
  Plus,
  Minus,
  Trash2,
  Printer,
  FileDown,
  RotateCcw,
  CheckCircle2,
  ShieldCheck,
  ShoppingCart,
  ReceiptText,
  X,
} from 'lucide-react';
import { apiDownload, apiRequest } from '../api';
import { useApp } from '../context/AppContext';
import { MedicineItem, SaleRecord } from '../types';

interface CartLine {
  medicine: MedicineItem;
  quantity: number;
  discount: number;
}

export const POSPage: React.FC = () => {
  const {
    user,
    lang,
    t,
    pick,
    money,
    branches,
    selectedBranchId,
    notify,
    refreshGlobal,
    posQuickBarcode,
    setPosQuickBarcode,
  } = useApp();

  const activeBranchId = selectedBranchId || user?.branch_id || branches[0]?.id || 1;
  const [tab, setTab] = useState<'register' | 'history'>('register');
  const [medicines, setMedicines] = useState<MedicineItem[]>([]);
  const [customers, setCustomers] = useState<any[]>([]);
  const [salesHistory, setSalesHistory] = useState<SaleRecord[]>([]);
  const [search, setSearch] = useState('');
  const [cart, setCart] = useState<CartLine[]>([]);
  const [customerId, setCustomerId] = useState<number | ''>('');
  const [invoiceDiscount, setInvoiceDiscount] = useState(0);
  const [redeemPoints, setRedeemPoints] = useState(0);
  const [paymentMethod, setPaymentMethod] = useState<'cash' | 'card' | 'instapay' | 'wallet' | 'credit'>('cash');
  const [amountPaid, setAmountPaid] = useState<string>('');
  const [submitting, setSubmitting] = useState(false);
  const [checkoutKey, setCheckoutKey] = useState(() => `pos-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`);
  const [receiptSale, setReceiptSale] = useState<SaleRecord | null>(null);
  const scanInputRef = useRef<HTMLInputElement>(null);

  const loadData = async () => {
    const [meds, custs, sales] = await Promise.all([
      apiRequest<MedicineItem[]>(`/api/medicines?branch_id=${activeBranchId}`),
      apiRequest<any[]>('/api/customers'),
      apiRequest<SaleRecord[]>(`/api/sales?branch_id=${activeBranchId}&limit=40`),
    ]);
    setMedicines(meds);
    setCustomers(custs);
    setSalesHistory(sales);
  };

  useEffect(() => {
    loadData();
  }, [activeBranchId]);

  const addToCart = (med: MedicineItem) => {
    if (med.available_quantity <= 0) {
      notify(lang === 'ar' ? 'هذا الصنف غير متاح (أو منتهي الصلاحية)' : 'Out of non-expired stock in this branch!', 'error');
      return;
    }
    setCart((prev) => {
      const existing = prev.find((l) => l.medicine.id === med.id);
      if (existing) {
        if (existing.quantity + 1 > med.available_quantity) {
          notify(lang === 'ar' ? 'تجاوزت الكمية المتاحة بالمخزون' : 'Exceeds available non-expired stock', 'error');
          return prev;
        }
        return prev.map((l) => (l.medicine.id === med.id ? { ...l, quantity: l.quantity + 1 } : l));
      }
      return [...prev, { medicine: med, quantity: 1, discount: 0 }];
    });
  };

  useEffect(() => {
    if (posQuickBarcode && medicines.length > 0) {
      const found = medicines.find((m) => m.barcode === posQuickBarcode);
      if (found) addToCart(found);
      setPosQuickBarcode(null);
    }
  }, [posQuickBarcode, medicines]);

  const handleBarcodeEnter = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key !== 'Enter' || !search.trim()) return;
    const exact = medicines.find((m) => m.barcode === search.trim());
    if (exact) {
      addToCart(exact);
      setSearch('');
    }
  };

  const selectedCustomer = customers.find((c) => c.id === Number(customerId));
  const subtotal = cart.reduce((acc, l) => acc + Math.max(0, l.medicine.selling_price * l.quantity - l.discount), 0);
  const loyaltyDiscount = redeemPoints * 0.5;
  const totalDue = Math.max(0, Number((subtotal - invoiceDiscount - loyaltyDiscount).toFixed(2)));
  const paidNum = amountPaid === '' ? totalDue : Number(amountPaid);
  const changeDue = Math.max(0, Number((paidNum - totalDue).toFixed(2)));

  const handleCompleteSale = async () => {
    if (cart.length === 0) return;
    setSubmitting(true);
    try {
      const sale = await apiRequest<SaleRecord>('/api/sales', {
        method: 'POST',
        headers: { 'Idempotency-Key': checkoutKey },
        body: JSON.stringify({
          branch_id: activeBranchId,
          customer_id: customerId ? Number(customerId) : null,
          items: cart.map((l) => ({
            medicine_id: l.medicine.id,
            quantity: l.quantity,
            discount_amount: l.discount,
          })),
          discount_amount: invoiceDiscount,
          tax_rate: 0,
          payment_method: paymentMethod,
          amount_paid: paymentMethod === 'credit' ? Number(amountPaid || 0) : paidNum,
          redeem_loyalty_points: redeemPoints,
        }),
      });
      setCheckoutKey(`pos-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`);
      setReceiptSale(sale);
      setCart([]);
      setInvoiceDiscount(0);
      setRedeemPoints(0);
      setAmountPaid('');
      notify(lang === 'ar' ? `تم إصدار الفاتورة ${sale.invoice_number}` : `Sale completed: ${sale.invoice_number}`);
      await Promise.all([loadData(), refreshGlobal()]);
    } catch (err: any) {
      notify(err.message, 'error');
    } finally {
      setSubmitting(false);
    }
  };

  const handleRefund = async (saleId: number) => {
    if (!confirm(lang === 'ar' ? 'تأكيد استرداد الفاتورة وإعادة الكميات للمخزون؟' : 'Refund this invoice and restore stock batches?')) return;
    try {
      await apiRequest(`/api/sales/${saleId}/refund`, { method: 'POST' });
      notify(lang === 'ar' ? 'تم استرداد الفاتورة وإعادة المخزون' : 'Sale refunded and stock restored', 'info');
      loadData();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  const filteredMeds = medicines.filter((m) => {
    if (!search.trim()) return true;
    const q = search.toLowerCase();
    return (
      m.name_en.toLowerCase().includes(q) ||
      m.name_ar.toLowerCase().includes(q) ||
      m.active_ingredient.toLowerCase().includes(q) ||
      m.barcode.includes(q)
    );
  });

  return (
    <div className="space-y-4">
      {/* Header Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-xl bg-white border border-slate-200 p-1">
          <button
            onClick={() => setTab('register')}
            className={`px-4 py-2 rounded-lg text-xs font-bold flex items-center gap-2 cursor-pointer ${
              tab === 'register' ? 'bg-teal-700 text-white' : 'text-slate-600'
            }`}
          >
            <ShoppingCart className="w-4 h-4" />
            {lang === 'ar' ? 'شاشة الكاشير' : 'POS Register'}
          </button>
          <button
            onClick={() => setTab('history')}
            className={`px-4 py-2 rounded-lg text-xs font-bold flex items-center gap-2 cursor-pointer ${
              tab === 'history' ? 'bg-teal-700 text-white' : 'text-slate-600'
            }`}
          >
            <ReceiptText className="w-4 h-4" />
            {lang === 'ar' ? 'سجل الفواتير والمرتجعات' : 'Sales History & Refunds'}
          </button>
        </div>

        <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs font-semibold">
          <ShieldCheck className="w-4 h-4" />
          {t('fefoActive')}
        </div>
      </div>

      {tab === 'register' ? (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          {/* Left: Medicine Grid + Barcode Scanner */}
          <div className="lg:col-span-7 space-y-4">
            <div className="relative">
              <ScanBarcode className="w-5 h-5 text-teal-700 absolute start-3.5 top-1/2 -translate-y-1/2" />
              <input
                ref={scanInputRef}
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                onKeyDown={handleBarcodeEnter}
                placeholder={t('scanOrSearch')}
                className="w-full ps-11 pe-4 py-3 rounded-2xl bg-white border border-slate-200 shadow-sm text-sm focus:border-teal-600 outline-none"
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3 max-h-[68vh] overflow-y-auto pe-1">
              {filteredMeds.map((med) => {
                const out = med.available_quantity <= 0;
                return (
                  <button
                    key={med.id}
                    disabled={out}
                    onClick={() => addToCart(med)}
                    className={`p-3.5 rounded-2xl border text-start transition flex flex-col justify-between ${
                      out
                        ? 'bg-slate-100 border-slate-200 opacity-60 cursor-not-allowed'
                        : 'bg-white border-slate-200 hover:border-teal-500 hover:shadow-md cursor-pointer'
                    }`}
                  >
                    <div>
                      <div className="flex items-start justify-between gap-2">
                        <div className="font-bold text-sm text-slate-900 leading-snug">{pick(med.name_en, med.name_ar)}</div>
                        {med.requires_prescription && (
                          <span className="px-1.5 py-0.5 rounded bg-rose-100 text-rose-700 text-[10px] font-bold shrink-0">Rx</span>
                        )}
                      </div>
                      <div className="text-[11px] text-slate-500 mt-0.5 truncate">{med.active_ingredient}</div>
                      <div className="text-[10px] font-mono text-slate-400 mt-1">{med.barcode}</div>
                    </div>
                    <div className="flex items-center justify-between mt-3 pt-2.5 border-t border-slate-100">
                      <span className="font-extrabold text-teal-700 text-sm">{money(med.selling_price)}</span>
                      <span
                        className={`text-[11px] font-bold px-2 py-0.5 rounded-full ${
                          out
                            ? 'bg-rose-100 text-rose-700'
                            : med.is_low_stock
                            ? 'bg-amber-100 text-amber-800'
                            : 'bg-emerald-50 text-emerald-700'
                        }`}
                      >
                        {out ? (lang === 'ar' ? 'نفد' : 'Out') : `${med.available_quantity} ${lang === 'ar' ? 'متاح' : 'in stock'}`}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Right: Live Cart & Checkout */}
          <div className="lg:col-span-5 bg-white rounded-3xl border border-slate-200 shadow-sm flex flex-col overflow-hidden">
            <div className="p-4 border-b border-slate-100 flex items-center justify-between bg-slate-50/60">
              <h3 className="font-bold text-slate-900 flex items-center gap-2">
                <ShoppingCart className="w-4 h-4 text-teal-700" />
                {t('cart')} ({cart.reduce((s, x) => s + x.quantity, 0)})
              </h3>
              {cart.length > 0 && (
                <button onClick={() => setCart([])} className="text-xs text-rose-600 font-semibold hover:underline cursor-pointer">
                  {lang === 'ar' ? 'تفريغ السلة' : 'Clear'}
                </button>
              )}
            </div>

            {/* Cart Items */}
            <div className="flex-1 p-4 space-y-2.5 max-h-[34vh] overflow-y-auto">
              {cart.length === 0 ? (
                <div className="py-10 text-center text-slate-400 text-xs">{t('emptyCart')}</div>
              ) : (
                cart.map((line) => (
                  <div key={line.medicine.id} className="p-3 rounded-2xl bg-slate-50 border border-slate-100 flex items-center justify-between gap-2">
                    <div className="min-w-0 flex-1">
                      <div className="text-xs font-bold text-slate-900 truncate">{pick(line.medicine.name_en, line.medicine.name_ar)}</div>
                      <div className="text-[11px] text-slate-500">
                        {money(line.medicine.selling_price)} • FEFO: {line.medicine.nearest_batch_number}
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button
                        onClick={() =>
                          setCart((prev) =>
                            prev
                              .map((l) => (l.medicine.id === line.medicine.id ? { ...l, quantity: l.quantity - 1 } : l))
                              .filter((l) => l.quantity > 0)
                          )
                        }
                        className="w-7 h-7 rounded-lg bg-white border border-slate-200 flex items-center justify-center hover:bg-slate-100 cursor-pointer"
                      >
                        <Minus className="w-3.5 h-3.5" />
                      </button>
                      <span className="w-7 text-center text-xs font-bold">{line.quantity}</span>
                      <button
                        onClick={() => addToCart(line.medicine)}
                        className="w-7 h-7 rounded-lg bg-white border border-slate-200 flex items-center justify-center hover:bg-slate-100 cursor-pointer"
                      >
                        <Plus className="w-3.5 h-3.5" />
                      </button>
                    </div>
                    <div className="text-xs font-bold text-teal-700 w-20 text-end">
                      {money(line.medicine.selling_price * line.quantity - line.discount)}
                    </div>
                    <button
                      onClick={() => setCart((prev) => prev.filter((l) => l.medicine.id !== line.medicine.id))}
                      className="p-1 text-slate-400 hover:text-rose-600 cursor-pointer"
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
                  </div>
                ))
              )}
            </div>

            {/* Checkout Controls */}
            <div className="p-4 border-t border-slate-200 bg-slate-50/70 space-y-3">
              {/* Customer + Loyalty */}
              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <label className="text-[11px] font-semibold text-slate-500">{lang === 'ar' ? 'العميل (اختياري)' : 'Customer (Optional)'}</label>
                  <select
                    value={customerId}
                    onChange={(e) => {
                      setCustomerId(e.target.value ? Number(e.target.value) : '');
                      setRedeemPoints(0);
                    }}
                    className="w-full mt-1 px-2.5 py-2 rounded-xl border border-slate-200 bg-white text-xs"
                  >
                    <option value="">{lang === 'ar' ? 'عميل نقدي' : 'Walk-in Customer'}</option>
                    {customers.map((c) => (
                      <option key={c.id} value={c.id}>
                        {pick(c.name_en, c.name_ar)} ({c.loyalty_points} pts)
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="text-[11px] font-semibold text-slate-500">{t('discount')} (EGP)</label>
                  <input
                    type="number"
                    min={0}
                    step="0.5"
                    value={invoiceDiscount}
                    onChange={(e) => setInvoiceDiscount(Math.max(0, Number(e.target.value)))}
                    className="w-full mt-1 px-2.5 py-2 rounded-xl border border-slate-200 bg-white text-xs"
                  />
                </div>
              </div>

              {selectedCustomer && selectedCustomer.loyalty_points > 0 && (
                <div className="flex items-center justify-between px-3 py-2 rounded-xl bg-teal-50 border border-teal-200 text-xs">
                  <span className="text-teal-800 font-semibold">
                    {lang === 'ar' ? `نقاط الولاء المتاحة: ${selectedCustomer.loyalty_points}` : `Available Loyalty: ${selectedCustomer.loyalty_points} pts`}
                  </span>
                  <input
                    type="number"
                    min={0}
                    max={selectedCustomer.loyalty_points}
                    value={redeemPoints}
                    onChange={(e) => setRedeemPoints(Math.min(selectedCustomer.loyalty_points, Math.max(0, Number(e.target.value))))}
                    placeholder="Redeem pts"
                    className="w-24 px-2 py-1 rounded-lg border border-teal-300 bg-white text-xs"
                  />
                </div>
              )}

              {/* Payment Method */}
              <div>
                <label className="text-[11px] font-semibold text-slate-500">{t('paymentMethod')}</label>
                <div className="grid grid-cols-5 gap-1.5 mt-1">
                  {(['cash', 'card', 'instapay', 'wallet', 'credit'] as const).map((pm) => (
                    <button
                      key={pm}
                      type="button"
                      onClick={() => setPaymentMethod(pm)}
                      className={`py-1.5 rounded-lg text-[11px] font-bold uppercase border transition cursor-pointer ${
                        paymentMethod === pm
                          ? 'bg-teal-700 text-white border-teal-700'
                          : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-50'
                      }`}
                    >
                      {pm}
                    </button>
                  ))}
                </div>
              </div>

              {/* Totals */}
              <div className="space-y-1.5 pt-2 border-t border-slate-200 text-xs">
                <div className="flex justify-between text-slate-500">
                  <span>{t('subtotal')}</span>
                  <span>{money(subtotal)}</span>
                </div>
                {(invoiceDiscount + loyaltyDiscount) > 0 && (
                  <div className="flex justify-between text-emerald-700 font-semibold">
                    <span>{t('discount')}</span>
                    <span>-{money(invoiceDiscount + loyaltyDiscount)}</span>
                  </div>
                )}
                <div className="flex justify-between text-base font-extrabold text-slate-900 pt-1">
                  <span>{t('total')}</span>
                  <span className="text-teal-700">{money(totalDue)}</span>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2.5 items-center">
                <div>
                  <label className="text-[11px] font-semibold text-slate-500">{t('amountPaid')}</label>
                  <input
                    type="number"
                    min={0}
                    step="0.5"
                    value={amountPaid}
                    placeholder={String(totalDue)}
                    onChange={(e) => setAmountPaid(e.target.value)}
                    className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-300 bg-white text-sm font-bold"
                  />
                </div>
                <div className="p-2.5 rounded-xl bg-white border border-slate-200 text-end">
                  <div className="text-[11px] text-slate-500">{t('changeDue')}</div>
                  <div className="text-base font-extrabold text-emerald-700">{money(changeDue)}</div>
                </div>
              </div>

              <button
                disabled={cart.length === 0 || submitting}
                onClick={handleCompleteSale}
                className="w-full py-3.5 rounded-2xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white font-bold text-sm flex items-center justify-center gap-2 shadow-md transition cursor-pointer"
              >
                <CheckCircle2 className="w-4 h-4" />
                {submitting ? '...' : t('completeSale')}
              </button>
            </div>
          </div>
        </div>
      ) : (
        /* Sales History & Refunds */
        <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-xs text-slate-500 uppercase border-b border-slate-200">
                <tr>
                  <th className="px-4 py-3 text-start">Invoice</th>
                  <th className="px-4 py-3 text-start">Customer</th>
                  <th className="px-4 py-3 text-start">Cashier</th>
                  <th className="px-4 py-3 text-start">Payment</th>
                  <th className="px-4 py-3 text-end">Total</th>
                  <th className="px-4 py-3 text-center">Status</th>
                  <th className="px-4 py-3 text-end">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {salesHistory.map((s) => (
                  <tr key={s.id} className="hover:bg-slate-50">
                    <td className="px-4 py-3">
                      <div className="font-mono text-xs font-bold text-teal-700">{s.invoice_number}</div>
                      <div className="text-[11px] text-slate-400">{new Date(s.created_at).toLocaleString()}</div>
                    </td>
                    <td className="px-4 py-3 text-xs">{pick(s.customer_name_en, s.customer_name_ar)}</td>
                    <td className="px-4 py-3 text-xs">{pick(s.cashier_name_en, s.cashier_name_ar)}</td>
                    <td className="px-4 py-3 text-xs uppercase font-semibold">{s.payment_method}</td>
                    <td className="px-4 py-3 text-end font-bold">{money(s.total_amount)}</td>
                    <td className="px-4 py-3 text-center">
                      <span
                        className={`px-2 py-0.5 rounded-full text-[11px] font-bold uppercase ${
                          s.status === 'completed' ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-700'
                        }`}
                      >
                        {s.status}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-end">
                      <div className="inline-flex items-center gap-1.5">
                        <button
                          onClick={() => setReceiptSale(s)}
                          className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-600 cursor-pointer"
                          title="View / Print Receipt"
                        >
                          <Printer className="w-4 h-4" />
                        </button>
                        <button
                          onClick={() => apiDownload(`/api/sales/${s.id}/receipt/pdf`, `${s.invoice_number}.pdf`)}
                          className="p-1.5 rounded-lg hover:bg-teal-50 text-teal-700 cursor-pointer"
                          title="Download PDF"
                        >
                          <FileDown className="w-4 h-4" />
                        </button>
                        {s.status === 'completed' && user && ['admin', 'pharmacist'].includes(user.role) && (
                          <button
                            onClick={() => handleRefund(s.id)}
                            className="p-1.5 rounded-lg hover:bg-rose-50 text-rose-600 cursor-pointer"
                            title="Authorized Refund"
                          >
                            <RotateCcw className="w-4 h-4" />
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Printable Receipt Modal */}
      {receiptSale && (
        <div className="fixed inset-0 bg-slate-900/60 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-3xl w-full max-w-md p-6 shadow-2xl">
            <div className="flex items-center justify-between mb-4">
              <h3 className="font-bold text-slate-900">{lang === 'ar' ? 'إيصال البيع' : 'Sales Receipt'}</h3>
              <button onClick={() => setReceiptSale(null)} className="p-1 rounded-lg hover:bg-slate-100"><X className="w-5 h-5" /></button>
            </div>
            <div className="print-area p-4 rounded-2xl border border-dashed border-slate-300 space-y-3 text-xs">
              <div className="text-center border-b border-dashed border-slate-300 pb-3">
                <div className="font-extrabold text-base text-slate-900">PharmaCore Pharmacy • صيدلية فارما كور</div>
                <div className="text-slate-500 mt-0.5">{pick(receiptSale.branch_name_en, receiptSale.branch_name_ar)}</div>
                <div className="font-mono font-bold text-teal-700 mt-1">{receiptSale.invoice_number}</div>
                <div className="text-[11px] text-slate-400">{new Date(receiptSale.created_at).toLocaleString()}</div>
              </div>
              <div className="space-y-1.5">
                {receiptSale.items.map((it) => (
                  <div key={it.id} className="flex justify-between gap-2">
                    <div>
                      <div className="font-semibold">{pick(it.medicine_name_en, it.medicine_name_ar)}</div>
                      <div className="text-[10px] text-slate-400">{it.quantity} × {money(it.unit_price)} (Batch: {it.batch_number})</div>
                    </div>
                    <div className="font-bold">{money(it.line_total)}</div>
                  </div>
                ))}
              </div>
              <div className="border-t border-dashed border-slate-300 pt-2.5 space-y-1">
                <div className="flex justify-between"><span>{t('subtotal')}</span><span>{money(receiptSale.subtotal)}</span></div>
                {receiptSale.discount_amount > 0 && (
                  <div className="flex justify-between text-emerald-700"><span>{t('discount')}</span><span>-{money(receiptSale.discount_amount)}</span></div>
                )}
                <div className="flex justify-between text-sm font-extrabold pt-1"><span>{t('total')}</span><span>{money(receiptSale.total_amount)}</span></div>
                <div className="flex justify-between text-slate-500"><span>Paid ({receiptSale.payment_method})</span><span>{money(receiptSale.amount_paid)}</span></div>
                <div className="flex justify-between text-slate-500"><span>{t('changeDue')}</span><span>{money(receiptSale.change_amount)}</span></div>
              </div>
              <div className="text-center text-[10px] text-slate-400 pt-2 border-t border-dashed border-slate-200">
                {lang === 'ar' ? 'نتمنى لكم دوام الصحة والعافية!' : 'Wishing you good health! Keep medicines out of reach of children.'}
              </div>
            </div>

            <div className="flex gap-2 mt-4">
              <button
                onClick={() => window.print()}
                className="flex-1 py-2.5 rounded-xl bg-teal-700 text-white text-xs font-bold flex items-center justify-center gap-1.5 cursor-pointer"
              >
                <Printer className="w-4 h-4" />
                {t('print')}
              </button>
              <button
                onClick={() => apiDownload(`/api/sales/${receiptSale.id}/receipt/pdf`, `${receiptSale.invoice_number}.pdf`)}
                className="flex-1 py-2.5 rounded-xl border border-slate-200 text-slate-700 text-xs font-bold flex items-center justify-center gap-1.5 cursor-pointer"
              >
                <FileDown className="w-4 h-4" />
                {t('exportPdf')}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

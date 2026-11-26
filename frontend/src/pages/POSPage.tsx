import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ScanBarcode,
  Trash2,
  Printer,
  FileDown,
  RotateCcw,
  CheckCircle2,
  ShieldCheck,
  ShoppingCart,
  ReceiptText,
  X,
  PauseCircle,
  PlayCircle,
  Loader2,
  Keyboard,
  Building2,
} from 'lucide-react';
import { apiDownload, apiRequest } from '../api';
import { useApp } from '../context/AppContext';
import { MedicineItem, SaleRecord } from '../types';
import { MedImage } from '../components/MedImage';

type Unit = 'box' | 'strip' | 'tablet';

interface CartLine {
  medicine: MedicineItem;
  unit: Unit;
  quantity: number;
  discount: number; // EGP on the whole line
}

interface HeldCart {
  id: string;
  at: string;
  cart: CartLine[];
  customerId: number | '';
  invoiceDiscount: number;
}

const WALLET_FEE_PCT = 1; // default 1%, same default as the server (setting wallet_fee_pct)
const tabsPerBox = (m: MedicineItem) => Math.max(1, m.strips_per_box || 1) * Math.max(1, m.tablets_per_strip || 1);
const unitSize = (m: MedicineItem, u: Unit) => (u === 'box' ? tabsPerBox(m) : u === 'strip' ? Math.max(1, m.tablets_per_strip || 1) : 1);
const unitPrice = (m: MedicineItem, u: Unit) => Math.round(((m.selling_price * unitSize(m, u)) / tabsPerBox(m)) * 100) / 100;
const maxQty = (m: MedicineItem, u: Unit) => (u === 'box' ? m.available_quantity : Math.floor((m.available_tablets || 0) / unitSize(m, u)));
const unitsFor = (m: MedicineItem): Unit[] => {
  const out: Unit[] = ['box'];
  if ((m.strips_per_box || 1) > 1) out.push('strip');
  if (tabsPerBox(m) > 1) out.push('tablet');
  return out;
};
const UNIT_LABEL: Record<Unit, { ar: string; en: string }> = {
  box: { ar: 'علبة', en: 'Box' },
  strip: { ar: 'شريط', en: 'Strip' },
  tablet: { ar: 'قرص', en: 'Tablet' },
};

type Pay = 'cash' | 'card' | 'instapay' | 'wallet';
const PAY_LABELS: Record<Pay, { ar: string; en: string }> = {
  cash: { ar: 'نقدي', en: 'Cash' },
  card: { ar: 'فيزا', en: 'Visa' },
  instapay: { ar: 'إنستاباي', en: 'InstaPay' },
  wallet: { ar: 'فودافون / أورانج كاش', en: 'Vodafone / Orange Cash' },
};
// Max combined discount (% of the invoice) by role. Matches the server rule for cashiers (10%).
const DISCOUNT_CAP: Record<string, number> = { cashier: 10, inventory_manager: 10, pharmacist: 20, admin: 100 };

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
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);

  const activeBranchId = selectedBranchId || user?.branch_id || branches[0]?.id || 1;
  const activeBranch = branches.find((b) => b.id === activeBranchId);
  const [tab, setTab] = useState<'register' | 'history'>('register');
  const [medicines, setMedicines] = useState<MedicineItem[]>([]);
  const [customers, setCustomers] = useState<any[]>([]);
  const [salesHistory, setSalesHistory] = useState<SaleRecord[]>([]);
  const [search, setSearch] = useState('');
  const [hi, setHi] = useState(0); // highlighted search result
  const [cart, setCart] = useState<CartLine[]>([]);
  const [customerId, setCustomerId] = useState<number | ''>('');
  const [invoiceDiscount, setInvoiceDiscount] = useState(0);
  const [redeemPoints, setRedeemPoints] = useState(0);
  const [paymentMethod, setPaymentMethod] = useState<Pay>('cash');
  const [amountPaid, setAmountPaid] = useState<string>('');
  const [submitting, setSubmitting] = useState(false);
  const [checkoutKey, setCheckoutKey] = useState(() => `pos-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`);
  const [receiptSale, setReceiptSale] = useState<SaleRecord | null>(null);
  const [held, setHeld] = useState<HeldCart[]>(() => {
    try {
      return JSON.parse(localStorage.getItem('pharmacore_held_carts') || '[]');
    } catch {
      return [];
    }
  });
  const [showHeld, setShowHeld] = useState(false);
  const [showKeys, setShowKeys] = useState(false);
  const [selRow, setSelRow] = useState(-1);
  const scanInputRef = useRef<HTMLInputElement>(null);
  const paidRef = useRef<HTMLInputElement>(null);
  const submittingRef = useRef(false);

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

  useEffect(() => {
    localStorage.setItem('pharmacore_held_carts', JSON.stringify(held));
  }, [held]);

  const addToCart = (med: MedicineItem) => {
    if (med.available_quantity <= 0 && (med.available_tablets || 0) <= 0) {
      notify(L('هذا الصنف غير متاح (أو منتهي الصلاحية)', 'Out of non-expired stock in this branch!'), 'error');
      return;
    }
    setCart((prev) => {
      const existing = prev.find((l) => l.medicine.id === med.id);
      if (existing) {
        if (existing.quantity + 1 > maxQty(med, existing.unit)) {
          notify(L('تجاوزت الكمية المتاحة بالمخزون', 'Exceeds available non-expired stock'), 'error');
          return prev;
        }
        return prev.map((l) => (l.medicine.id === med.id ? { ...l, quantity: l.quantity + 1 } : l));
      }
      const first: Unit = med.available_quantity > 0 ? 'box' : unitsFor(med).includes('strip') && maxQty(med, 'strip') > 0 ? 'strip' : 'tablet';
      return [...prev, { medicine: med, unit: first, quantity: 1, discount: 0 }];
    });
  };

  const setQty = (medId: number, raw: number) => {
    setCart((prev) =>
      prev.map((l) => {
        if (l.medicine.id !== medId) return l;
        let q = Math.max(1, Math.floor(raw || 1));
        const mx = maxQty(l.medicine, l.unit);
        if (q > mx) {
          notify(L('تجاوزت الكمية المتاحة بالمخزون', 'Exceeds available non-expired stock'), 'error');
          q = Math.max(1, mx);
        }
        return { ...l, quantity: q };
      })
    );
  };

  const setLineDiscount = (medId: number, raw: number) => {
    setCart((prev) =>
      prev.map((l) => {
        if (l.medicine.id !== medId) return l;
        const max = unitPrice(l.medicine, l.unit) * l.quantity;
        return { ...l, discount: Math.min(max, Math.max(0, raw || 0)) };
      })
    );
  };

  const setUnit = (medId: number, unit: Unit) =>
    setCart((prev) => prev.map((l) => (l.medicine.id === medId ? { ...l, unit, quantity: 1, discount: 0 } : l)));

  const removeLine = (medId: number) => setCart((prev) => prev.filter((l) => l.medicine.id !== medId));

  useEffect(() => {
    if (posQuickBarcode && medicines.length > 0) {
      const found = medicines.find((m) => m.barcode === posQuickBarcode);
      if (found) addToCart(found);
      setPosQuickBarcode(null);
    }
  }, [posQuickBarcode, medicines]);

  // Search results (also used for the product cards)
  const filteredMeds = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return medicines;
    return medicines.filter(
      (m) =>
        m.name_en.toLowerCase().includes(q) ||
        m.name_ar.toLowerCase().includes(q) ||
        (m.brand_name || '').toLowerCase().includes(q) ||
        m.active_ingredient.toLowerCase().includes(q) ||
        m.barcode.includes(q)
    );
  }, [medicines, search]);

  useEffect(() => setHi(0), [search]);

  const handleSearchKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setHi((h) => Math.min(h + 1, filteredMeds.length - 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setHi((h) => Math.max(h - 1, 0));
    } else if (e.key === 'Escape') {
      setSearch('');
    } else if (e.key === 'Enter' && search.trim()) {
      e.preventDefault();
      const exact = medicines.find((m) => m.barcode === search.trim());
      const pickMed = exact || filteredMeds[hi] || filteredMeds[0];
      if (pickMed) {
        addToCart(pickMed);
        setSearch('');
      } else {
        notify(L('مفيش دواء بالاسم ده', 'No medicine matches'), 'error');
      }
    }
  };

  // ---- Totals ----
  const cap = DISCOUNT_CAP[user?.role || 'cashier'] ?? 10;
  const grossSubtotal = cart.reduce((a, l) => a + unitPrice(l.medicine, l.unit) * l.quantity, 0);
  const lineDiscounts = cart.reduce((a, l) => a + l.discount, 0);
  const netLines = Math.max(0, grossSubtotal - lineDiscounts);
  const selectedCustomer = customers.find((c) => c.id === Number(customerId));
  const loyaltyDiscount = redeemPoints * 0.5;
  const manualDiscount = lineDiscounts + invoiceDiscount;
  const discountPct = grossSubtotal > 0 ? (manualDiscount / grossSubtotal) * 100 : 0;
  const overCap = discountPct > cap + 0.0001;
  const overSubtotal = invoiceDiscount + loyaltyDiscount > netLines + 0.0001;
  const totalDue = Math.max(0, Number((netLines - invoiceDiscount - loyaltyDiscount).toFixed(2)));
  const hasCart = cart.length > 0;
  const walletFee = paymentMethod === 'wallet' && hasCart ? Math.round(totalDue * WALLET_FEE_PCT) / 100 : 0;
  const amountDue = Number((totalDue + walletFee).toFixed(2));
  const paidNum = amountPaid === '' ? amountDue : Number(amountPaid);
  const diff = Number((paidNum - amountDue).toFixed(2));
  const changeDue = hasCart ? Math.max(0, diff) : 0;
  const remaining = 0;
  const underpaid = hasCart && diff < 0;
  const blocked = !hasCart || submitting || overCap || overSubtotal || underpaid;

  const handleCompleteSale = async () => {
    if (blocked || submittingRef.current) return;
    submittingRef.current = true; // blocks a second tap before React re-renders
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
            unit: l.unit,
          })),
          discount_amount: invoiceDiscount,
          tax_rate: 0,
          payment_method: paymentMethod,
          amount_paid: paidNum,
          redeem_loyalty_points: redeemPoints,
        }),
      });
      setCheckoutKey(`pos-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`);
      setReceiptSale(sale);
      setCart([]);
      setInvoiceDiscount(0);
      setRedeemPoints(0);
      setAmountPaid('');
      setCustomerId('');
      notify(L(`تم إصدار الفاتورة ${sale.invoice_number}`, `Sale completed: ${sale.invoice_number}`));
      await Promise.all([loadData(), refreshGlobal()]);
    } catch (err: any) {
      notify(err.message, 'error');
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  };

  const handleRefund = async (saleId: number) => {
    if (!confirm(L('تأكيد استرداد الفاتورة وإعادة الكميات للمخزون؟', 'Refund this invoice and restore stock batches?'))) return;
    try {
      await apiRequest(`/api/sales/${saleId}/refund`, { method: 'POST' });
      notify(L('تم استرداد الفاتورة وإعادة المخزون', 'Sale refunded and stock restored'), 'info');
      loadData();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  // ---- Hold / resume ----
  const holdCart = () => {
    if (!hasCart) return;
    setHeld((h) => [...h, { id: `h-${Date.now()}`, at: new Date().toISOString(), cart, customerId, invoiceDiscount }]);
    setCart([]);
    setInvoiceDiscount(0);
    setAmountPaid('');
    setCustomerId('');
    notify(L('تم تعليق الفاتورة', 'Invoice put on hold'), 'info');
    scanInputRef.current?.focus();
  };
  const resumeCart = (h: HeldCart) => {
    if (hasCart) {
      notify(L('علّق أو أفرغ الفاتورة الحالية أولاً', 'Hold or clear the current invoice first'), 'error');
      return;
    }
    // refresh stock info from the latest medicine list
    const fresh = h.cart
      .map((l) => ({ ...l, unit: (l.unit || 'box') as Unit, medicine: medicines.find((m) => m.id === l.medicine.id) || l.medicine }))
      .map((l) => ({ ...l, quantity: Math.min(l.quantity, Math.max(1, maxQty(l.medicine, l.unit))) }));
    setCart(fresh);
    setCustomerId(h.customerId);
    setInvoiceDiscount(h.invoiceDiscount);
    setHeld((x) => x.filter((y) => y.id !== h.id));
    setShowHeld(false);
  };

  // ---- Keyboard shortcuts ----
  const keyRef = useRef<((e: KeyboardEvent) => void) | undefined>(undefined);
  keyRef.current = (e: KeyboardEvent) => {
    if (tab !== 'register' || receiptSale) return;
    const tag = (e.target as HTMLElement)?.tagName;
    const typing = tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA';
    // "/" or just starting to type jumps to the search box when nothing else is focused
    if (!typing && !e.ctrlKey && !e.metaKey && !e.altKey && (e.key === '/' || (e.key.length === 1 && e.key !== ' '))) {
      if (e.key === '/') e.preventDefault();
      scanInputRef.current?.focus();
      return;
    }
    if (e.key === 'F2') { e.preventDefault(); scanInputRef.current?.focus(); scanInputRef.current?.select(); }
    else if (e.key === 'F4') { e.preventDefault(); paidRef.current?.focus(); paidRef.current?.select(); }
    else if (e.key === 'F6') { e.preventDefault(); holdCart(); }
    else if (e.key === 'F7') { e.preventDefault(); setShowHeld((s) => !s); }
    else if (e.key === 'F8') { e.preventDefault(); setCart([]); setInvoiceDiscount(0); setAmountPaid(''); }
    else if (e.key === 'F9' || (e.ctrlKey && e.key === 'Enter')) { e.preventDefault(); handleCompleteSale(); }
    else if (e.key === 'F1') { e.preventDefault(); setPaymentMethod('cash'); }
    else if (e.key === 'F3') { e.preventDefault(); setPaymentMethod('card'); }
    else if (e.key === 'Delete' && selRow >= 0 && selRow < cart.length && (e.target as HTMLElement).tagName !== 'INPUT') {
      removeLine(cart[selRow].medicine.id);
      setSelRow(-1);
    }
  };
  useEffect(() => {
    const fn = (e: KeyboardEvent) => keyRef.current?.(e);
    window.addEventListener('keydown', fn);
    return () => window.removeEventListener('keydown', fn);
  }, []);

  const expiryText = (m: MedicineItem) => (m.nearest_expiry ? m.nearest_expiry.slice(0, 7) : '-');

  return (
    <div className="space-y-3">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-xl bg-white border border-slate-200 p-1">
          <button
            onClick={() => setTab('register')}
            className={`px-4 py-2 rounded-lg text-xs font-bold flex items-center gap-2 cursor-pointer ${tab === 'register' ? 'bg-teal-700 text-white' : 'text-slate-600'}`}
          >
            <ShoppingCart className="w-4 h-4" />
            {L('شاشة الكاشير', 'POS Register')}
          </button>
          <button
            onClick={() => setTab('history')}
            className={`px-4 py-2 rounded-lg text-xs font-bold flex items-center gap-2 cursor-pointer ${tab === 'history' ? 'bg-teal-700 text-white' : 'text-slate-600'}`}
          >
            <ReceiptText className="w-4 h-4" />
            {L('سجل الفواتير والمرتجعات', 'Sales History & Refunds')}
          </button>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white border border-slate-200 text-slate-700 text-xs font-semibold">
            <Building2 className="w-4 h-4 text-teal-700" />
            {L('الفرع', 'Branch')}: {activeBranch ? pick(activeBranch.name_en, activeBranch.name_ar) : '-'}
          </div>
          <button onClick={() => setShowHeld((s) => !s)} className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-amber-50 border border-amber-200 text-amber-800 text-xs font-semibold cursor-pointer">
            <PlayCircle className="w-4 h-4" />
            {L('فواتير معلّقة', 'Held')} ({held.length}) F7
          </button>
          <button onClick={() => setShowKeys((s) => !s)} className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white border border-slate-200 text-slate-600 text-xs font-semibold cursor-pointer">
            <Keyboard className="w-4 h-4" />
            {L('اختصارات', 'Shortcuts')}
          </button>
          <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs font-semibold">
            <ShieldCheck className="w-4 h-4" />
            {t('fefoActive')}
          </div>
        </div>
      </div>

      {showKeys && (
        <div className="rounded-xl bg-slate-800 text-slate-100 text-xs p-3 flex flex-wrap gap-x-6 gap-y-1">
          <span><b>F2</b> {L('بحث/باركود', 'Search/scan')}</span>
          <span><b>↑ ↓ Enter</b> {L('اختيار وإضافة', 'Pick & add')}</span>
          <span><b>F1</b> {L('نقدي', 'Cash')}</span>
          <span><b>F3</b> {L('كارت', 'Card')}</span>
          <span><b>F4</b> {L('المبلغ المدفوع', 'Amount paid')}</span>
          <span><b>F6</b> {L('تعليق الفاتورة', 'Hold')}</span>
          <span><b>F7</b> {L('الفواتير المعلّقة', 'Held list')}</span>
          <span><b>F8</b> {L('تفريغ', 'Clear')}</span>
          <span><b>F9 / Ctrl+Enter</b> {L('إتمام البيع', 'Complete sale')}</span>
          <span><b>Del</b> {L('حذف الصنف المحدد', 'Delete selected line')}</span>
        </div>
      )}

      {showHeld && (
        <div className="rounded-2xl bg-white border border-amber-200 p-3 space-y-2">
          {held.length === 0 ? (
            <div className="text-xs text-slate-400">{L('مفيش فواتير معلّقة', 'No held invoices')}</div>
          ) : (
            held.map((h) => (
              <div key={h.id} className="flex items-center justify-between gap-2 text-xs p-2 rounded-xl bg-amber-50">
                <span>
                  {new Date(h.at).toLocaleTimeString()} • {h.cart.reduce((s, l) => s + l.quantity, 0)} {L('عبوة', 'items')} •{' '}
                  {h.cart.map((l) => pick(l.medicine.name_en, l.medicine.name_ar)).slice(0, 3).join('، ')}
                </span>
                <span className="flex gap-1.5">
                  <button onClick={() => resumeCart(h)} className="px-2.5 py-1 rounded-lg bg-teal-700 text-white font-bold cursor-pointer">{L('استكمال', 'Resume')}</button>
                  <button onClick={() => setHeld((x) => x.filter((y) => y.id !== h.id))} className="px-2 py-1 rounded-lg bg-white border border-slate-200 text-rose-600 cursor-pointer"><Trash2 className="w-3.5 h-3.5" /></button>
                </span>
              </div>
            ))
          )}
        </div>
      )}

      {tab === 'register' ? (
        <div className="space-y-3">
          {/* Search card: its own panel, apart from the invoice */}
          <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
            <div className="p-3 border-b border-slate-100 relative">
              <ScanBarcode className="w-5 h-5 text-teal-700 absolute start-6 top-6" />
              <input
                ref={scanInputRef}
                autoFocus
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                onKeyDown={handleSearchKey}
                placeholder={`${t('scanOrSearch')}  (F2 / “/”)`}
                className="w-full ps-11 pe-4 py-3 rounded-xl bg-slate-50 border border-slate-200 text-sm focus:border-teal-600 focus:bg-white outline-none"
              />
            </div>
            <div className="p-3 grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5 max-h-[250px] overflow-y-auto">
              {filteredMeds.length === 0 && <div className="col-span-full text-center text-xs text-slate-400 py-6">{L('مفيش نتائج', 'No results')}</div>}
              {filteredMeds.map((med, i) => {
                const out = med.available_quantity <= 0 && (med.available_tablets || 0) <= 0;
                const active = search.trim() !== '' && i === hi;
                return (
                  <button
                    key={med.id}
                    disabled={out}
                    ref={active ? (el) => el?.scrollIntoView({ block: 'nearest' }) : undefined}
                    onClick={() => { addToCart(med); scanInputRef.current?.focus(); }}
                    className={`p-2.5 rounded-2xl border text-start transition flex flex-col gap-1.5 ${active ? 'border-teal-600 ring-2 ring-teal-200' : ''} ${out ? 'bg-slate-100 border-slate-200 opacity-60 cursor-not-allowed' : 'bg-white border-slate-200 hover:border-teal-500 hover:shadow-md cursor-pointer'}`}
                  >
                    <MedImage src={med.image_url} name={med.name_en} size={64} className="self-center" />
                    <div className="font-bold text-xs text-slate-900 leading-snug line-clamp-2">{pick(med.name_en, med.name_ar)}</div>
                    <div className="text-[10px] text-slate-400 truncate">{med.active_ingredient}</div>
                    <div className="flex items-center justify-between">
                      <span className="font-extrabold text-teal-700 text-xs">{money(med.selling_price)}</span>
                      <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded-full ${out ? 'bg-rose-100 text-rose-700' : med.is_low_stock ? 'bg-amber-100 text-amber-800' : 'bg-emerald-50 text-emerald-700'}`}>
                        {out ? L('نفد', 'Out') : med.available_quantity}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Invoice lines grid */}
          <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
            <div className="px-4 py-2.5 bg-slate-700 text-white text-xs font-bold flex items-center justify-between">
              <span>{L('أصناف الفاتورة', 'Invoice items')} ({cart.reduce((s, x) => s + x.quantity, 0)})</span>
              <span className="flex items-center gap-3">
                <button onClick={holdCart} disabled={!hasCart} className="inline-flex items-center gap-1 opacity-90 hover:opacity-100 disabled:opacity-40 cursor-pointer">
                  <PauseCircle className="w-4 h-4" /> {L('تعليق', 'Hold')} F6
                </button>
                {hasCart && (
                  <button onClick={() => { setCart([]); setInvoiceDiscount(0); setAmountPaid(''); }} className="hover:underline cursor-pointer">
                    {L('تفريغ', 'Clear')} F8
                  </button>
                )}
              </span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-xs min-w-[860px]">
                <thead className="bg-slate-100 text-slate-600">
                  <tr>
                    <th className="px-2 py-2 w-8 text-center">#</th>
                    <th className="px-2 py-2 text-start">{L('الكود', 'Code')}</th>
                    <th className="px-2 py-2 text-start">{L('الصنف', 'Item')}</th>
                    <th className="px-2 py-2 text-center">{L('الوحدة', 'Unit')}</th>
                    <th className="px-2 py-2 text-center w-20">{L('الكمية', 'Qty')}</th>
                    <th className="px-2 py-2 text-end">{L('السعر', 'Price')}</th>
                    <th className="px-2 py-2 text-center w-24">{L('خصم', 'Disc.')}</th>
                    <th className="px-2 py-2 text-end">{L('الإجمالي', 'Total')}</th>
                    <th className="px-2 py-2 text-center">{L('تشغيلة / صلاحية', 'Batch / Exp')}</th>
                    <th className="px-2 py-2 text-center">{L('الرصيد', 'Stock')}</th>
                    <th className="px-2 py-2 w-8"></th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {cart.length === 0 && (
                    <tr>
                      <td colSpan={11} className="py-10 text-center text-slate-400">{t('emptyCart')}</td>
                    </tr>
                  )}
                  {cart.map((line, idx) => (
                    <tr
                      key={line.medicine.id}
                      onClick={() => setSelRow(idx)}
                      className={`${selRow === idx ? 'bg-teal-50' : 'hover:bg-slate-50'} cursor-pointer`}
                    >
                      <td className="px-2 py-1.5 text-center text-slate-400">{idx + 1}</td>
                      <td className="px-2 py-1.5 font-mono text-[11px] text-slate-500">{line.medicine.barcode}</td>
                      <td className="px-2 py-1.5">
                        <div className="flex items-center gap-2">
                          <MedImage src={line.medicine.image_url} name={line.medicine.name_en} size={32} />
                          <div className="min-w-0">
                            <div className="font-bold text-slate-900 truncate">{pick(line.medicine.name_en, line.medicine.name_ar)}</div>
                            <div className="text-[10px] text-slate-400 truncate">{line.medicine.strength} {line.medicine.requires_prescription ? '• Rx' : ''}</div>
                          </div>
                        </div>
                      </td>
                      <td className="px-2 py-1.5 text-center">
                        <select
                          value={line.unit}
                          onChange={(e) => setUnit(line.medicine.id, e.target.value as Unit)}
                          className="py-1 px-1 rounded-lg border border-slate-300 bg-white text-xs"
                        >
                          {unitsFor(line.medicine).map((u) => (
                            <option key={u} value={u}>{L(UNIT_LABEL[u].ar, UNIT_LABEL[u].en)}</option>
                          ))}
                        </select>
                      </td>
                      <td className="px-2 py-1.5 text-center">
                        <input
                          type="number"
                          min={1}
                          max={maxQty(line.medicine, line.unit)}
                          value={line.quantity}
                          onFocus={(e) => e.target.select()}
                          onChange={(e) => setQty(line.medicine.id, Number(e.target.value))}
                          onKeyDown={(e) => { if (e.key === 'Enter') { scanInputRef.current?.focus(); } }}
                          className="w-16 text-center py-1 rounded-lg border border-slate-300 font-bold"
                        />
                      </td>
                      <td className="px-2 py-1.5 text-end">{money(unitPrice(line.medicine, line.unit))}</td>
                      <td className="px-2 py-1.5 text-center">
                        <input
                          type="number"
                          min={0}
                          step="0.5"
                          value={line.discount}
                          onFocus={(e) => e.target.select()}
                          onChange={(e) => setLineDiscount(line.medicine.id, Number(e.target.value))}
                          className="w-20 text-center py-1 rounded-lg border border-slate-300"
                        />
                      </td>
                      <td className="px-2 py-1.5 text-end font-extrabold text-teal-700">
                        {money(Math.max(0, unitPrice(line.medicine, line.unit) * line.quantity - line.discount))}
                      </td>
                      <td className="px-2 py-1.5 text-center text-[11px] text-slate-500">
                        {line.medicine.nearest_batch_number} • {expiryText(line.medicine)}
                      </td>
                      <td className="px-2 py-1.5 text-center text-slate-600">{maxQty(line.medicine, line.unit) - line.quantity} {L(UNIT_LABEL[line.unit].ar, UNIT_LABEL[line.unit].en)}</td>
                      <td className="px-2 py-1.5 text-center">
                        <button onClick={(e) => { e.stopPropagation(); removeLine(line.medicine.id); }} className="p-1 text-slate-400 hover:text-rose-600 cursor-pointer">
                          <Trash2 className="w-4 h-4" />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Totals and payment */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-3">
            <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
              <div className="px-4 py-2 bg-slate-100 text-xs font-bold text-slate-700">{L('العميل والخصم', 'Customer & discount')}</div>
              <div className="p-3 space-y-2.5 text-xs">
                <div>
                  <label className="text-[11px] font-semibold text-slate-500">{L('العميل (اختياري)', 'Customer (Optional)')}</label>
                  <select
                    value={customerId}
                    onChange={(e) => { setCustomerId(e.target.value ? Number(e.target.value) : ''); setRedeemPoints(0); }}
                    className="w-full mt-1 px-2.5 py-2 rounded-xl border border-slate-200 bg-white text-xs"
                  >
                    <option value="">{L('عميل نقدي', 'Walk-in Customer')}</option>
                    {customers.map((c) => (
                      <option key={c.id} value={c.id}>{pick(c.name_en, c.name_ar)} ({c.loyalty_points} pts)</option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="text-[11px] font-semibold text-slate-500">{t('discount')} (EGP) — {L('الحد الأقصى', 'max')} {cap}%</label>
                  <input
                    type="number"
                    min={0}
                    step="0.5"
                    value={invoiceDiscount}
                    onFocus={(e) => e.target.select()}
                    onChange={(e) => setInvoiceDiscount(Math.max(0, Number(e.target.value)))}
                    className={`w-full mt-1 px-2.5 py-2 rounded-xl border bg-white text-xs ${overCap || overSubtotal ? 'border-rose-400' : 'border-slate-200'}`}
                  />
                  {(overCap || overSubtotal) && (
                    <div className="mt-1 text-[11px] font-semibold text-rose-600">
                      {overSubtotal
                        ? L('الخصم أكبر من قيمة الفاتورة', 'Discount is bigger than the invoice')
                        : L(`الخصم ${discountPct.toFixed(1)}% أعلى من المسموح (${cap}%). محتاج موافقة صيدلي/مدير.`, `Discount ${discountPct.toFixed(1)}% is above your limit (${cap}%). A pharmacist/manager must approve.`)}
                    </div>
                  )}
                </div>
                {selectedCustomer && selectedCustomer.loyalty_points > 0 && (
                  <div className="flex items-center justify-between px-3 py-2 rounded-xl bg-teal-50 border border-teal-200">
                    <span className="text-teal-800 font-semibold">{L(`نقاط الولاء: ${selectedCustomer.loyalty_points}`, `Loyalty: ${selectedCustomer.loyalty_points} pts`)}</span>
                    <input
                      type="number"
                      min={0}
                      max={selectedCustomer.loyalty_points}
                      value={redeemPoints}
                      onChange={(e) => setRedeemPoints(Math.min(selectedCustomer.loyalty_points, Math.max(0, Number(e.target.value))))}
                      className="w-20 px-2 py-1 rounded-lg border border-teal-300 bg-white text-xs"
                    />
                  </div>
                )}
              </div>
            </div>

            <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
              <div className="px-4 py-2 bg-slate-100 text-xs font-bold text-slate-700">{L('تفاصيل الدفع', 'Payment')}</div>
              <div className="p-3 space-y-2.5">
                <div className="grid grid-cols-4 gap-1.5">
                  {(Object.keys(PAY_LABELS) as Pay[]).map((pm) => (
                    <button
                      key={pm}
                      type="button"
                      onClick={() => setPaymentMethod(pm)}
                      className={`py-2 px-1 leading-tight rounded-lg text-[11px] font-bold border transition cursor-pointer ${paymentMethod === pm ? 'bg-teal-700 text-white border-teal-700' : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-50'}`}
                    >
                      {L(PAY_LABELS[pm].ar, PAY_LABELS[pm].en)}
                    </button>
                  ))}
                </div>
                <div>
                  <label className="text-[11px] font-semibold text-slate-500">{t('amountPaid')} (F4)</label>
                  <input
                    ref={paidRef}
                    type="number"
                    min={0}
                    step="0.5"
                    value={amountPaid}
                    placeholder={hasCart ? String(amountDue) : ''}
                    onChange={(e) => setAmountPaid(e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Enter') handleCompleteSale(); }}
                    className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-300 bg-white text-lg font-extrabold text-emerald-700"
                  />
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <div className="p-2 rounded-xl bg-emerald-50 border border-emerald-200 text-end">
                    <div className="text-[11px] text-slate-500">{t('changeDue')}</div>
                    <div className="text-lg font-extrabold text-emerald-700">{hasCart ? money(changeDue) : '—'}</div>
                  </div>
                  <div className="p-2 rounded-xl bg-rose-50 border border-rose-200 text-end">
                    <div className="text-[11px] text-slate-500">{L('المتبقي', 'Remaining')}</div>
                    <div className="text-lg font-extrabold text-rose-700">{hasCart ? money(underpaid ? -diff : remaining) : '—'}</div>
                  </div>
                </div>
              </div>
            </div>

            <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden flex flex-col">
              <div className="px-4 py-2 bg-slate-100 text-xs font-bold text-slate-700">{L('الإجماليات', 'Totals')}</div>
              <div className="p-3 space-y-1.5 text-xs flex-1">
                <div className="flex justify-between text-slate-600"><span>{L('الإجمالي', 'Gross total')}</span><span>{money(grossSubtotal)}</span></div>
                <div className="flex justify-between text-slate-600"><span>{L('الضريبة', 'Tax')} (0%)</span><span>{money(0)}</span></div>
                <div className="flex justify-between text-emerald-700 font-semibold"><span>{t('discount')}</span><span>-{money(lineDiscounts + invoiceDiscount + loyaltyDiscount)}</span></div>
                {walletFee > 0 && (
                  <div className="flex justify-between text-amber-700 font-semibold"><span>{L(`رسوم المحفظة (${WALLET_FEE_PCT}%)`, `Wallet fee (${WALLET_FEE_PCT}%)`)}</span><span>+{money(walletFee)}</span></div>
                )}
                <div className="flex justify-between text-base font-extrabold text-slate-900 pt-1.5 border-t border-slate-200">
                  <span>{walletFee > 0 ? L('المطلوب من العميل', 'Customer pays') : L('الصافي', 'Net')}</span><span className="text-teal-700">{money(amountDue)}</span>
                </div>
              </div>
              <button
                disabled={blocked}
                onClick={handleCompleteSale}
                className="m-3 mt-0 py-3.5 rounded-2xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white font-bold text-sm flex items-center justify-center gap-2 shadow-md transition cursor-pointer"
              >
                {submitting ? <Loader2 className="w-4 h-4 animate-spin" /> : <CheckCircle2 className="w-4 h-4" />}
                {submitting ? L('جاري الحفظ...', 'Saving...') : `${t('completeSale')} (F9)`}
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
                      <div className="text-[10px] text-slate-400">{it.quantity} {it.unit === 'tablet' ? (lang === 'ar' ? 'قرص' : 'tablets') : '×'} {money(it.unit_price)} (Batch: {it.batch_number})</div>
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
                {(receiptSale.wallet_fee || 0) > 0 && (
                  <div className="flex justify-between text-amber-700"><span>{lang === 'ar' ? 'رسوم المحفظة' : 'Wallet fee'}</span><span>+{money(receiptSale.wallet_fee)}</span></div>
                )}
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


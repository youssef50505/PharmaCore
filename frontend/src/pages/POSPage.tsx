import React, { Fragment, useEffect, useMemo, useRef, useState } from 'react';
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
} from 'lucide-react';
import { apiDownload, apiRequest, fetchAllMedicines } from '../api';
import { useSubmitGuard } from '../useSubmitGuard';
import { useApp } from '../context/AppContext';
import { formatDate, formatPct } from '../i18n';
import { MedicineItem, SaleRecord } from '../types';
import { MedImage } from '../components/MedImage';
import { ReturnInvoice } from '../components/ReturnInvoice';
import { na } from '../na';

type Unit = 'box' | 'strip' | 'tablet';

// The invoice being typed survives navigation and refresh. It is reset after a sale, Clear (F8) or Hold.
const DRAFT_KEY = 'pharmacore_pos_tabs_v2';
const loadDraft = (): any => {
  try { return JSON.parse(localStorage.getItem(DRAFT_KEY) || '{}') || {}; } catch { return {}; }
};

interface CartLine {
  lid: string;
  medicine: MedicineItem;
  boxes: number;
  strips: number;
  tabs: number;
  discount: number; // EGP on the whole line
}

interface HeldCart {
  id: string;
  at: string;
  cart: CartLine[];
  customerId: number | '';
  invoiceDiscount: number;
  notes?: string;
}

const WALLET_FEE_PCT = 1; // default 1%, same default as the server (setting wallet_fee_pct)
const tabsPerBox = (m: MedicineItem) => Math.max(1, m.strips_per_box || 1) * Math.max(1, m.tablets_per_strip || 1);
const unitSize = (m: MedicineItem, u: Unit) => (u === 'box' ? tabsPerBox(m) : u === 'strip' ? Math.max(1, m.tablets_per_strip || 1) : 1);
const unitPrice = (m: MedicineItem, u: Unit) => Math.round(((m.selling_price * unitSize(m, u)) / tabsPerBox(m)) * 100) / 100;
const maxQty = (m: MedicineItem, u: Unit) => (u === 'box' ? m.available_quantity : Math.floor((m.available_tablets || 0) / unitSize(m, u)));
const stripsOk = (m: MedicineItem) => (m.strips_per_box || 1) > 1;
const tabletsOk = (m: MedicineItem) => tabsPerBox(m) > 1;
const lineTabs = (l: { medicine: MedicineItem; boxes: number; strips: number; tabs: number }) =>
  l.boxes * tabsPerBox(l.medicine) + l.strips * unitSize(l.medicine, 'strip') + l.tabs;
const lineGross = (l: { medicine: MedicineItem; boxes: number; strips: number; tabs: number }) =>
  Math.round((unitPrice(l.medicine, 'box') * l.boxes + unitPrice(l.medicine, 'strip') * l.strips + unitPrice(l.medicine, 'tablet') * l.tabs) * 100) / 100;
const lineCount = (l: { boxes: number; strips: number; tabs: number }) => l.boxes + l.strips + l.tabs;
const newLid = () => `l-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
const poolTablets = (m: MedicineItem) => (m.available_tablets ?? m.available_quantity * tabsPerBox(m));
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
const DISCOUNT_CAP: Record<string, number> = { assistant: 10, pharmacist: 20, admin: 100 };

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
  // Several invoices can be open at once. State below is the ACTIVE one; the others sit in `tabs` as snapshots.
  const [boot] = useState(() => loadDraft());
  const [tabs, setTabs] = useState<{ id: string; snap: any }[]>(Array.isArray(boot.tabs) && boot.tabs.length ? boot.tabs : [{ id: 't1', snap: null }]);
  const [activeTab, setActiveTab] = useState<string>(boot.activeTab && (boot.tabs || []).some((x: any) => x.id === boot.activeTab) ? boot.activeTab : (tabs[0]?.id || 't1'));
  const DRAFT0: any = (tabs.find((x) => x.id === activeTab) || tabs[0])?.snap || {};
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);

  const activeBranchId = selectedBranchId || user?.branch_id || branches[0]?.id || 1;
  const activeBranch = branches.find((b) => b.id === activeBranchId);
  const [tab, setTab] = useState<'register' | 'history' | 'return'>('register');
  const [medicines, setMedicines] = useState<MedicineItem[]>([]);
  const [customers, setCustomers] = useState<any[]>([]);
  const [salesHistory, setSalesHistory] = useState<SaleRecord[]>([]);
  const [search, setSearch] = useState('');
  const [hi, setHi] = useState(0); // highlighted search result
  const [searchOpen, setSearchOpen] = useState(false);
  const [cart, setCart] = useState<CartLine[]>(Array.isArray(DRAFT0.cart) ? DRAFT0.cart : []);
  const [customerId, setCustomerId] = useState<number | ''>(DRAFT0.customerId || '');
  const [invoiceDiscount, setInvoiceDiscount] = useState<number>(Number(DRAFT0.invoiceDiscount) || 0);
  const [notes, setNotes] = useState<string>(DRAFT0.notes || '');
  const [copies, setCopies] = useState(1);
  const [custQuery, setCustQuery] = useState('');
  const [custOpen, setCustOpen] = useState(false);
  const [custHi, setCustHi] = useState(0);
  const custRef = useRef<HTMLInputElement>(null);
  const [shop, setShop] = useState<Record<string, string>>({});
  const [walkName, setWalkName] = useState<string>(DRAFT0.walkName || '');
  const [walkPhone, setWalkPhone] = useState<string>(DRAFT0.walkPhone || '');
  const [addr, setAddr] = useState<string>(DRAFT0.addr || '');
  const [orderType, setOrderType] = useState<'pickup' | 'delivery'>(DRAFT0.orderType === 'delivery' ? 'delivery' : 'pickup');
  const [driverId, setDriverId] = useState<number | ''>(DRAFT0.driverId || '');
  const [drivers, setDrivers] = useState<any[]>([]);
  useEffect(() => { apiRequest<any[]>('/api/drivers').then((d) => setDrivers(d.filter((x) => x.is_active))).catch(() => {}); }, []);
  const [redeemPoints, setRedeemPoints] = useState<number>(Number(DRAFT0.redeemPoints) || 0);
  const [paymentMethod, setPaymentMethod] = useState<Pay>(DRAFT0.paymentMethod || 'cash');
  const [amountPaid, setAmountPaid] = useState<string>(DRAFT0.amountPaid || '');
  const [submitting, setSubmitting] = useState(false);
  const [checkoutKey, setCheckoutKey] = useState(() => `pos-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`);
  const [receiptSale, setReceiptSale] = useState<SaleRecord | null>(null);
  const [returnSale, setReturnSale] = useState<SaleRecord | null>(null);
  const [returnQty, setReturnQty] = useState<Record<number, number>>({});
  const [returnReason, setReturnReason] = useState('');
  const [held, setHeld] = useState<HeldCart[]>(() => {
    try {
      return JSON.parse(localStorage.getItem('pharmacore_held_carts') || '[]');
    } catch {
      return [];
    }
  });
  const [showHeld, setShowHeld] = useState(false);
  const snapshot = () => ({ cart, customerId, invoiceDiscount, notes, walkName, walkPhone, addr, orderType, driverId, redeemPoints, paymentMethod, amountPaid });
  const applySnap = (sn: any) => {
    const d = sn || {};
    setCart(Array.isArray(d.cart) ? d.cart : []); setCustomerId(d.customerId || ''); setInvoiceDiscount(Number(d.invoiceDiscount) || 0);
    setNotes(d.notes || ''); setWalkName(d.walkName || ''); setWalkPhone(d.walkPhone || ''); setAddr(d.addr || '');
    setOrderType(d.orderType === 'delivery' ? 'delivery' : 'pickup'); setDriverId(d.driverId || ''); setRedeemPoints(Number(d.redeemPoints) || 0);
    setPaymentMethod(d.paymentMethod || 'cash'); setAmountPaid(d.amountPaid || ''); setCustQuery('');
  };
  const liveTabs = tabs.map((x) => (x.id === activeTab ? { ...x, snap: snapshot() } : x));
  useEffect(() => {
    try {
      localStorage.setItem(DRAFT_KEY, JSON.stringify({ tabs: liveTabs, activeTab }));
    } catch { /* storage full or blocked: drafts just stay in memory */ }
  }); // runs after every change, cheap
  const newTab = () => {
    const id = `t${Date.now()}`;
    setTabs([...liveTabs, { id, snap: null }]);
    setActiveTab(id);
    applySnap(null);
    setTab('register');
  };
  const switchTab = (id: string) => {
    if (id === activeTab) return;
    const target = liveTabs.find((x) => x.id === id);
    if (!target) return;
    setTabs(liveTabs);
    setActiveTab(id);
    applySnap(target.snap);
  };
  const closeTab = (id: string) => {
    if (liveTabs.length <= 1) { applySnap(null); setTabs([{ id: liveTabs[0].id, snap: null }]); return; }
    const idx = liveTabs.findIndex((x) => x.id === id);
    const rest = liveTabs.filter((x) => x.id !== id);
    setTabs(rest);
    if (id === activeTab) {
      const nx = rest[Math.min(idx, rest.length - 1)];
      setActiveTab(nx.id);
      applySnap(nx.snap);
    }
  };
  // tablets of each medicine already taken by the OTHER open invoices (no overselling across tabs)
  const reservedElsewhere = (medId: number) =>
    tabs.filter((x) => x.id !== activeTab).reduce((sum, x) => sum + ((x.snap?.cart || []) as CartLine[]).filter((l) => l.medicine.id === medId).reduce((a, l) => a + lineTabs(l), 0), 0);
  const poolFor = (m: MedicineItem) => Math.max(0, poolTablets(m) - reservedElsewhere(m.id));
  // refresh stock numbers of restored lines once the medicine list is loaded
  useEffect(() => {
    if (!medicines.length) return;
    setCart((c) => (c.length ? c.map((l) => ({ ...l, medicine: medicines.find((m) => m.id === l.medicine.id) || l.medicine })) : c));
  }, [medicines]);
  const resetDraft = () => {
    setCart([]); setInvoiceDiscount(0); setRedeemPoints(0); setAmountPaid(''); setCustomerId(''); setCustQuery('');
    setNotes(''); setWalkName(''); setWalkPhone(''); setAddr(''); setOrderType('pickup'); setDriverId(''); setPaymentMethod('cash');
  };
  const [showKeys, setShowKeys] = useState(false);
  const [selRow, setSelRow] = useState(-1);
  const scanInputRef = useRef<HTMLInputElement>(null);
  const paidRef = useRef<HTMLInputElement>(null);
  const submittingRef = useRef(false);
  const returnGuard = useSubmitGuard();

  const loadData = async () => {
    const [meds, custs, sales] = await Promise.all([
      fetchAllMedicines<MedicineItem>(`branch_id=${activeBranchId}`),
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
    apiRequest<Record<string, string>>('/api/settings').then(setShop).catch(() => {});
  }, [receiptSale]);

  useEffect(() => {
    localStorage.setItem('pharmacore_held_carts', JSON.stringify(held));
  }, [held]);

  const overStock = (l: CartLine) => lineTabs(l) > poolFor(l.medicine);

  const addToCart = (med: MedicineItem, at: number | null = null) => {
    if (med.available_quantity <= 0 && (med.available_tablets || 0) <= 0) {
      notify(L('هذا الصنف غير متاح (أو منتهي الصلاحية)', 'Out of non-expired stock in this branch!'), 'error');
      return;
    }
    setCart((prev) => {
      const existing = prev.find((l) => l.medicine.id === med.id);
      if (existing) {
        if (stripsOk(med) && existing.strips + 1 > Math.max(1, med.strips_per_box || 1)) {
          notify(L('الأشرطة وصلت عدد أشرطة العلبة. زوّد العلبة بدل كده.', 'Strips reached the strips in one box. Add a box instead.'), 'error');
          return prev;
        }
        const next = stripsOk(med) ? { ...existing, strips: existing.strips + 1 } : { ...existing, boxes: existing.boxes + 1 };
        if (overStock(next)) {
          notify(L('تجاوزت الكمية المتاحة بالمخزون', 'Exceeds available non-expired stock'), 'error');
          return prev;
        }
        return prev.map((l) => (l.lid === existing.lid ? next : l));
      }
      // Strip is the default unit. Without strips_per_box the medicine has no strip price, so it falls back to a box.
      const byStrip = stripsOk(med);
      const nl = { lid: newLid(), medicine: med, boxes: byStrip ? 0 : 1, strips: byStrip ? 1 : 0, tabs: 0, discount: 0 };
      if (at !== null && at >= 0 && at <= prev.length) return [...prev.slice(0, at), nl, ...prev.slice(at)];
      return [...prev, nl];
    });
  };

  const setPart = (lid: string, part: 'boxes' | 'strips' | 'tabs', raw: number) => {
    setCart((prev) =>
      prev.map((l) => {
        if (l.lid !== lid) return l;
        let v = Math.max(0, Math.floor(raw || 0));
        // Per-line limits: strips up to one box, tablets up to one strip
        const lim = part === 'strips' ? Math.max(1, l.medicine.strips_per_box || 1) : part === 'tabs' ? Math.max(1, l.medicine.tablets_per_strip || 1) : Infinity;
        if (v > lim) {
          notify(
            part === 'strips'
              ? L(`الأشرطة لا تزيد عن عدد أشرطة العلبة (${lim}). اكتب علبة بدل كده.`, `Strips cannot exceed the strips in one box (${lim}). Use the Box column instead.`)
              : L(`الأقراص لا تزيد عن عدد أقراص الشريط (${lim}). اكتب شريط بدل كده.`, `Tablets cannot exceed the tablets in one strip (${lim}). Use the Strip column instead.`),
            'error'
          );
          v = lim;
        }
        let next = { ...l, [part]: v } as CartLine;
        if (overStock(next)) {
          notify(L('تجاوزت الكمية المتاحة بالمخزون', 'Exceeds available non-expired stock'), 'error');
          const unit = unitSize(l.medicine, part === 'boxes' ? 'box' : part === 'strips' ? 'strip' : 'tablet');
          const others = lineTabs(l) - l[part] * unit;
          v = Math.max(0, Math.floor((poolFor(l.medicine) - others) / unit));
          next = { ...l, [part]: v } as CartLine;
        }
        const maxDisc = lineGross(next);
        return { ...next, discount: Math.min(next.discount, maxDisc) };
      })
    );
  };

  const setLineDiscount = (lid: string, raw: number) => {
    setCart((prev) =>
      prev.map((l) => (l.lid === lid ? { ...l, discount: Math.min(lineGross(l), Math.max(0, raw || 0)) } : l))
    );
  };

  const setLineDiscountPct = (lid: string, pct: number) => {
    setCart((prev) =>
      prev.map((l) => {
        if (l.lid !== lid) return l;
        const p = Math.min(100, Math.max(0, pct || 0));
        return { ...l, discount: Math.round(lineGross(l) * p) / 100 };
      })
    );
  };

  const removeLine = (lid: string) => setCart((prev) => prev.filter((l) => l.lid !== lid));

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

  const custMatches = useMemo(() => {
    const q = custQuery.trim().toLowerCase();
    if (!q) return [] as any[];
    const digits = q.replace(/^#/, '').replace(/^0+/, '');
    return customers
      .filter(
        (c) =>
          (/^#?\d+$/.test(q) && String(c.id) === digits) ||
          (c.name_en || '').toLowerCase().includes(q) ||
          (c.name_ar || '').toLowerCase().includes(q) ||
          (c.phone || '').includes(q)
      )
      .sort((x, y) => (String(y.id) === digits ? 1 : 0) - (String(x.id) === digits ? 1 : 0))
      .slice(0, 8);
  }, [customers, custQuery]);
  const chooseCustomer = (c: any) => {
    setCustomerId(c.id);
    setAddr(c.address || '');
    setCustQuery('');
    setCustOpen(false);
    setRedeemPoints(0);
    custRef.current?.blur();
  };

  const [insertAt, setInsertAt] = useState<number | null>(null);
  const insertBelow = (idx?: number) => {
    const i = idx !== undefined ? idx : selRow >= 0 && selRow < cart.length ? selRow : cart.length - 1;
    setInsertAt(Math.max(0, i + 1));
    setSearch('');
    setSearchOpen(true);
  };
  const navCell = (e: React.KeyboardEvent<HTMLInputElement>, idx: number) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const r = idx + (e.key === 'ArrowDown' ? 1 : -1);
      const c = Number(e.currentTarget.dataset.c);
      const row = (Array.from(document.querySelectorAll(`input[data-r="${r}"]`)) as HTMLInputElement[]).filter((x) => !x.disabled);
      const tgt = row.find((x) => Number(x.dataset.c) === c) || row.reduce((best: HTMLInputElement | null, x) => (!best || Math.abs(Number(x.dataset.c) - c) < Math.abs(Number(best.dataset.c) - c) ? x : best), null);
      if (tgt) { tgt.focus(); tgt.select(); }
      return;
    }
    if (e.key !== 'Enter' || e.shiftKey || e.ctrlKey) return;
    e.preventDefault();
    const all = Array.from(document.querySelectorAll('input[data-r]')) as HTMLInputElement[];
    const cells = all.filter((el) => !el.disabled);
    const at = cells.indexOf(e.currentTarget);
    const next = cells[at + 1];
    if (next) { next.focus(); next.select(); } else insertBelow(idx);
  };
  const openSearch = (seed = '') => {
    setInsertAt(null);
    setSearch(seed);
    setSearchOpen(true);
  };
  const closeSearch = () => {
    setSearchOpen(false);
    setInsertAt(null);
    setSearch('');
    setTimeout(() => { const el = document.querySelector('[data-first-qty]') as HTMLInputElement | null; el?.focus(); el?.select(); }, 60);
  };
  const pickMedicine = (med: MedicineItem) => {
    addToCart(med, insertAt);
    const newPos = insertAt;
    closeSearch();
    if (newPos !== null) setSelRow(newPos);
  };

  const handleSearchKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setHi((h) => Math.min(h + 1, filteredMeds.length - 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setHi((h) => Math.max(h - 1, 0));
    } else if (e.key === 'Escape') {
      e.preventDefault();
      closeSearch();
    } else if (e.key === 'Enter' && search.trim()) {
      e.preventDefault();
      const exact = medicines.find((m) => m.barcode === search.trim());
      const pickMed = exact || filteredMeds[hi] || filteredMeds[0];
      if (pickMed) {
        pickMedicine(pickMed);
      } else {
        notify(L('مفيش دواء بالاسم ده', 'No medicine matches'), 'error');
      }
    }
  };

  // ---- Totals ----
  const cap = DISCOUNT_CAP[user?.role || 'assistant'] ?? 10;
  const grossSubtotal = cart.reduce((a, l) => a + lineGross(l), 0);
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
  const blocked = !hasCart || submitting || overCap || overSubtotal || underpaid || (!!customerId && !addr.trim()) || (orderType === 'delivery' && (!driverId || !addr.trim()));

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
          items: cart.flatMap((l) => {
            // one API row per unit typed on the line; the line discount is split by value
            const parts = (['box', 'strip', 'tablet'] as Unit[])
              .map((u) => ({ u, q: u === 'box' ? l.boxes : u === 'strip' ? l.strips : l.tabs }))
              .filter((x) => x.q > 0);
            const gross = lineGross(l);
            let left = l.discount;
            return parts.map((x, i) => {
              const g = unitPrice(l.medicine, x.u) * x.q;
              const d = i === parts.length - 1 ? left : Math.round((l.discount * g) / (gross || 1) * 100) / 100;
              left = Math.round((left - d) * 100) / 100;
              return { medicine_id: l.medicine.id, quantity: x.q, discount_amount: Math.min(Math.max(0, d), g), unit: x.u };
            });
          }),
          discount_amount: invoiceDiscount,
          tax_rate: 0,
          payment_method: paymentMethod,
          amount_paid: paidNum,
          redeem_loyalty_points: redeemPoints,
          notes: notes.trim(),
          customer_name: customerId ? '' : walkName.trim(),
          customer_phone: customerId ? '' : walkPhone.trim(),
          customer_address: addr.trim(),
          order_type: orderType,
          driver_id: orderType === 'delivery' && driverId ? driverId : null,
        }),
      });
      setCheckoutKey(`pos-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`);
      setReceiptSale(sale);
      closeTab(activeTab);
      notify(L(`تم إصدار الفاتورة ${sale.invoice_number}`, `Sale completed: ${sale.invoice_number}`));
      await Promise.all([loadData(), refreshGlobal()]);
    } catch (err: any) {
      notify(err.message, 'error');
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  };

  // Return invoice: pick how much of each line goes back
  const openReturn = (sale: SaleRecord) => {
    setReturnSale(sale);
    setReturnQty({});
    setReturnReason('');
  };

  const returnRefund = returnSale
    ? (() => {
        // the customer paid total_amount (invoice discount and tax included): each line returns its share of that
        const linesSum = returnSale.items.reduce((a, it) => a + it.line_total, 0);
        return returnSale.items.reduce((sum, it) => {
          const q = returnQty[it.id] || 0;
          return sum + (it.quantity && linesSum ? (returnSale.total_amount * (it.line_total / linesSum) * q) / it.quantity : 0);
        }, 0);
      })()
    : 0;

  const submitReturn = () => {
    if (!returnSale) return;
    const lines = Object.entries(returnQty)
      .filter(([, q]) => q > 0)
      .map(([id, q]) => ({ sale_item_id: Number(id), quantity: q }));
    if (lines.length === 0) {
      notify(L('اختار كمية للمرتجع', 'Pick a quantity to return'), 'error');
      return;
    }
    return returnGuard(async () => {
      try {
        await apiRequest(`/api/sales/${returnSale.id}/returns`, {
          method: 'POST',
          body: JSON.stringify({ items: lines, reason: returnReason }),
        });
        notify(L('تم تسجيل المرتجع وإرجاع الكميات للمخزون', 'Return saved and stock restored'), 'info');
        setReturnSale(null);
        loadData();
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };

  // ---- Hold / resume ----
  const holdCart = () => {
    if (!hasCart) return;
    setHeld((h) => [...h, { id: `h-${Date.now()}`, at: new Date().toISOString(), cart, customerId, invoiceDiscount, notes }]);
    resetDraft();
    notify(L('تم تعليق الفاتورة', 'Invoice put on hold'), 'info');
    openSearch();
  };
  const resumeCart = (h: HeldCart) => {
    if (hasCart) {
      notify(L('علّق أو أفرغ الفاتورة الحالية أولاً', 'Hold or clear the current invoice first'), 'error');
      return;
    }
    // refresh stock info from the latest medicine list
    const fresh = h.cart
          .map((l: any) => ({ lid: l.lid || newLid(), medicine: medicines.find((m) => m.id === l.medicine.id) || l.medicine, boxes: l.boxes ?? l.quantity ?? 1, strips: l.strips || 0, tabs: l.tabs || 0, discount: l.discount || 0 }))
      .filter((l: CartLine) => !overStock(l));
    setNotes(h.notes || '');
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
    if (searchOpen) { if (e.key === 'Escape') closeSearch(); return; }
    const tag = (e.target as HTMLElement)?.tagName;
    const typing = tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA';
    // "/" or just starting to type jumps to the search box when nothing else is focused
    if (!typing && !e.ctrlKey && !e.metaKey && !e.altKey && (e.key === '/' || (e.key.length === 1 && e.key !== ' '))) {
      e.preventDefault();
      openSearch(e.key === '/' ? '' : e.key);
      return;
    }
    if (e.altKey && (e.key === 'n' || e.key === 'N')) { e.preventDefault(); newTab(); return; }
    if (e.altKey && (e.key === 'w' || e.key === 'W')) { e.preventDefault(); closeTab(activeTab); return; }
    if (e.altKey && /^Digit[1-9]$/.test(e.code)) { e.preventDefault(); const t = liveTabs[Number(e.code.slice(5)) - 1]; if (t) switchTab(t.id); return; }
    if (e.altKey && (e.key === 'd' || e.key === 'D')) { e.preventDefault(); setOrderType((o) => (o === 'delivery' ? 'pickup' : 'delivery')); return; }
    if (e.altKey && (e.key === 'c' || e.key === 'C')) { e.preventDefault(); custRef.current?.focus(); return; }
    if (e.key === 'Insert' || (e.shiftKey && e.key === 'Enter')) { e.preventDefault(); insertBelow(); }
    else if (e.key === 'F2') { e.preventDefault(); openSearch(); }
    else if (e.key === 'F4') { e.preventDefault(); paidRef.current?.focus(); paidRef.current?.select(); }
    else if (e.key === 'F6') { e.preventDefault(); holdCart(); }
    else if (e.key === 'F7') { e.preventDefault(); setShowHeld((s) => !s); }
    else if (e.key === 'F8') { e.preventDefault(); resetDraft(); }
    else if (e.key === 'F9' || (e.ctrlKey && e.key === 'Enter')) { e.preventDefault(); handleCompleteSale(); }
    else if (e.key === 'F1') { e.preventDefault(); setPaymentMethod('cash'); }
    else if (e.key === 'F3') { e.preventDefault(); setPaymentMethod('card'); }
    else if (e.key === 'Delete' && selRow >= 0 && selRow < cart.length && (e.target as HTMLElement).tagName !== 'INPUT') {
      removeLine(cart[selRow].lid);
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
          {user && user.role !== 'delivery' && (
            <button
              onClick={() => setTab('return')}
              className={`px-4 py-2 rounded-lg text-xs font-bold flex items-center gap-2 cursor-pointer ${tab === 'return' ? 'bg-rose-600 text-white' : 'text-slate-600'}`}
            >
              <RotateCcw className="w-4 h-4" />
              {L('فاتورة مرتجع', 'New Return')}
            </button>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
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

      {tab === 'register' && (
        <div className="flex items-center gap-1.5 flex-wrap" role="tablist" aria-label="open invoices">
          {liveTabs.map((x, i) => {
            const sn = x.snap || {};
            const c = (customers || []).find((cc: any) => cc.id === Number(sn.customerId));
            const label = (c ? (c.name_en || c.name_ar) : sn.walkName) || `فاتورة ${i + 1}`;
            const count = ((sn.cart || []) as CartLine[]).length;
            const on = x.id === activeTab;
            return (
              <div key={x.id} className={`inline-flex items-center rounded-lg border text-xs font-bold overflow-hidden ${on ? 'bg-teal-700 text-white border-teal-700' : 'bg-white text-slate-600 border-slate-200'}`}>
                <button type="button" role="tab" aria-selected={on} onClick={() => switchTab(x.id)} className="px-3 py-1.5 cursor-pointer max-w-[180px] truncate" title={`Alt+${i + 1}`}>
                  <span className="opacity-60 me-1">{i + 1}</span>{label}{count > 0 && <span className={`ms-1.5 px-1.5 rounded-full ${on ? 'bg-white/20' : 'bg-slate-100'}`}>{count}</span>}
                </button>
                {liveTabs.length > 1 && <button type="button" onClick={() => closeTab(x.id)} className="px-2 py-1.5 opacity-70 hover:opacity-100 cursor-pointer" title="Alt+W">✕</button>}
              </div>
            );
          })}
          <button type="button" onClick={newTab} className="px-3 py-1.5 rounded-lg border border-dashed border-teal-400 text-teal-700 text-xs font-bold cursor-pointer">+ فاتورة جديدة (Alt+N)</button>
        </div>
      )}

      {showKeys && (
        <div className="rounded-xl bg-slate-800 text-slate-100 text-xs p-3 flex flex-wrap gap-x-6 gap-y-1">
          <span><b>F2</b> {L('بحث/باركود', 'Search/scan')}</span>
          <span><b>↑ ↓ Enter</b> {L('اختيار وإضافة', 'Pick & add')}</span>
          <span><b>F1</b> {L('نقدي', 'Cash')}</span>
          <span><b>F3</b> {L('كارت', 'Card')}</span>
          <span><b>F4</b> {L('المبلغ المدفوع', 'Amount paid')}</span>
          <span><b>Alt+N</b> {L('فاتورة جديدة', 'New invoice')}</span>
          <span><b>Alt+1..9</b> {L('تبديل الفاتورة', 'Switch invoice')}</span>
          <span><b>Alt+W</b> {L('إغلاق الفاتورة', 'Close invoice')}</span>
          <span><b>F6</b> {L('تعليق الفاتورة', 'Hold')}</span>
          <span><b>F7</b> {L('الفواتير المعلّقة', 'Held list')}</span>
          <span><b>F8</b> {L('تفريغ', 'Clear')}</span>
          <span><b>F9 / Ctrl+Enter</b> {L('إتمام البيع', 'Complete sale')}</span>
          <span><b>Enter</b> {L('الخانة التالية', 'Next cell')}</span>
          <span><b>↑ ↓</b> {L('خانة فوق/تحت', 'Cell above/below')}</span>
          <span><b>Insert / Shift+Enter</b> {L('سطر جديد تحت الحالي', 'New row below')}</span>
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
                  {formatDate(h.at, lang, true)} • {h.cart.reduce((s, l) => s + lineCount(l), 0)} {L('عبوة', 'items')} •{' '}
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

      {tab === 'return' ? (
        <ReturnInvoice branchId={activeBranchId} onDone={loadData} />
      ) : tab === 'register' ? (
        <div className="space-y-3">
          {/* Invoice header block: one compact row (customer, invoice data, notes) */}
          <div className="bg-white rounded-xl border border-slate-200 shadow-sm px-3 py-2 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[11px]">
            <div className="relative">
              <input
                ref={custRef}
                value={selectedCustomer ? `${selectedCustomer.code || ''} • ${(selectedCustomer.name_en || selectedCustomer.name_ar)}` : custQuery}
                onFocus={(e) => { setCustOpen(true); if (selectedCustomer) e.target.select(); }}
                onBlur={() => setTimeout(() => setCustOpen(false), 150)}
                onChange={(e) => {
                  if (customerId) { setCustomerId(''); setRedeemPoints(0); }
                  setCustQuery(e.target.value);
                  setCustHi(0);
                  setCustOpen(true);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'ArrowDown') { e.preventDefault(); setCustHi((h) => Math.min(h + 1, custMatches.length - 1)); }
                  else if (e.key === 'ArrowUp') { e.preventDefault(); setCustHi((h) => Math.max(h - 1, 0)); }
                  else if (e.key === 'Enter') { e.preventDefault(); if (custMatches[custHi]) chooseCustomer(custMatches[custHi]); }
                  else if (e.key === 'Escape') { setCustOpen(false); (e.target as HTMLInputElement).blur(); }
                }}
                placeholder={L('عميل: رقم / اسم / تليفون (Alt+C)', 'Customer: no. / name / phone (Alt+C)')}
                className="w-56 px-2 py-1 rounded-lg border border-slate-200 bg-white text-xs"
              />
              {selectedCustomer && (
                <button type="button" onMouseDown={(e) => e.preventDefault()} onClick={() => { setCustomerId(''); setCustQuery(''); setRedeemPoints(0); setAddr(''); }} className="absolute end-1.5 top-1 text-slate-400 hover:text-rose-600 cursor-pointer text-xs">✕</button>
              )}
              {custOpen && !selectedCustomer && custQuery.trim() !== '' && (
                <div className="absolute z-40 mt-1 w-72 max-h-64 overflow-y-auto bg-white rounded-xl border border-slate-200 shadow-xl">
                  {custMatches.length === 0 && <div className="px-3 py-2 text-slate-400">{L('مفيش عميل بالبيانات دي (هيتسجل كعميل نقدي)', 'No match (kept as walk-in)')}</div>}
                  {custMatches.map((c, i) => (
                    <button
                      key={c.id}
                      type="button"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => chooseCustomer(c)}
                      className={`w-full text-start px-3 py-1.5 flex items-center gap-2 cursor-pointer ${i === custHi ? 'bg-teal-50' : 'hover:bg-slate-50'}`}
                    >
                      <span className="px-1.5 py-0.5 rounded bg-teal-50 text-teal-700 font-bold">{c.code}</span>
                      <span className="flex-1 truncate font-semibold text-slate-800">{(c.name_en || c.name_ar)}</span>
                      <span className="text-slate-400" dir="ltr">{c.phone}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
            <input
              value={selectedCustomer ? (selectedCustomer.name_en || selectedCustomer.name_ar) : walkName}
              readOnly={!!selectedCustomer}
              onChange={(e) => setWalkName(e.target.value)}
              dir="auto" placeholder="اسم العميل"
              className="w-36 px-2 py-1 rounded-lg border border-slate-200 bg-white text-xs read-only:bg-slate-50"
            />
            <input
              dir="ltr"
              value={selectedCustomer ? selectedCustomer.phone || '' : walkPhone}
              readOnly={!!selectedCustomer}
              onChange={(e) => setWalkPhone(e.target.value)}
              placeholder={L('التليفون', 'Phone')}
              className="w-32 px-2 py-1 rounded-lg border border-slate-200 bg-white text-xs read-only:bg-slate-50"
            />
            <input
              value={addr}
              maxLength={250}
              onChange={(e) => setAddr(e.target.value)}
              dir="auto"
              placeholder="العنوان (إلزامي للعميل المسجل)"
              className={`w-72 px-2 py-1 rounded-lg border bg-white text-xs ${selectedCustomer && !addr.trim() ? 'border-rose-400' : 'border-slate-200'}`}
            />
            <div className="inline-flex rounded-lg border border-slate-200 overflow-hidden text-xs font-bold" role="group" aria-label="order type">
              <button type="button" onClick={() => setOrderType('pickup')} className={`px-2.5 py-1 cursor-pointer ${orderType === 'pickup' ? 'bg-teal-700 text-white' : 'bg-white text-slate-600'}`}>استلام من الصيدلية</button>
              <button type="button" onClick={() => setOrderType('delivery')} className={`px-2.5 py-1 cursor-pointer ${orderType === 'delivery' ? 'bg-amber-600 text-white' : 'bg-white text-slate-600'}`}>توصيل (Alt+D)</button>
            </div>
            {orderType === 'delivery' && (
              <select
                value={driverId}
                onChange={(e) => setDriverId(e.target.value ? Number(e.target.value) : '')}
                className={`px-2 py-1 rounded-lg border bg-white text-xs ${driverId ? 'border-slate-200' : 'border-rose-400'}`}
              >
                <option value="">اختر السائق *</option>
                {drivers.map((d) => <option key={d.id} value={d.id}>{d.name}{d.phone ? ` • ${d.phone}` : ''}</option>)}
              </select>
            )}
            <span className="text-slate-600"><b className="text-slate-400 font-semibold">{L('نقاط', 'Points')}</b> {selectedCustomer ? selectedCustomer.loyalty_points : '-'}</span>
            <span className="text-slate-600"><b className="text-slate-400 font-semibold">{L('فاتورة', 'Inv.')}</b> {L('تلقائي', 'Auto')}</span>
            <span className="text-slate-600"><b className="text-slate-400 font-semibold">{L('التاريخ', 'Date')}</b> {new Date().toLocaleDateString(lang === 'ar' ? 'ar-EG' : 'en-GB')}</span>
            <span className="text-slate-600"><b className="text-slate-400 font-semibold">{L('الكاشير', 'Cashier')}</b> {(lang === 'ar' ? user?.full_name_ar : user?.full_name_en) || user?.username || '-'}</span>
            <input
              value={notes}
              maxLength={200}
              onChange={(e) => setNotes(e.target.value)}
              placeholder={L('ملاحظات', 'Notes')}
              className="flex-1 min-w-[140px] px-2 py-1 rounded-lg border border-slate-200 bg-white text-xs"
            />
          </div>

          {/* Search opens as its own dialog (F2 or "/"), closes with Esc */}
          {searchOpen && (
            <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-start justify-center p-4 pt-16" onMouseDown={(e) => { if (e.target === e.currentTarget) closeSearch(); }}>
              <div className="w-full max-w-3xl bg-white rounded-2xl shadow-2xl border border-slate-200 overflow-hidden">
                <div className="p-3 border-b border-slate-100 relative">
                  <ScanBarcode className="w-5 h-5 text-teal-700 absolute start-6 top-6" />
                  <input
                    ref={scanInputRef}
                    autoFocus
                    type="text"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    onKeyDown={handleSearchKey}
                    placeholder={t('scanOrSearch')}
                    className="w-full ps-11 pe-4 py-3 rounded-xl bg-slate-50 border border-slate-200 text-sm focus:border-teal-600 focus:bg-white outline-none"
                  />
                </div>
                <div className="max-h-[55vh] overflow-y-auto divide-y divide-slate-100">
                  {search.trim() === '' && <div className="text-center text-xs text-slate-400 py-8">{L('اكتب اسم الدواء أو الباركود. ↑ ↓ للتنقل، Enter للإضافة، Esc للإغلاق', 'Type a name or barcode. Arrows to move, Enter to add, Esc to close')}</div>}
                  {search.trim() !== '' && filteredMeds.length === 0 && <div className="text-center text-xs text-slate-400 py-8">{L('مفيش نتائج', 'No results')}</div>}
                  {search.trim() !== '' && filteredMeds.slice(0, 30).map((med, i) => {
                    const out = med.available_quantity <= 0 && (med.available_tablets || 0) <= 0;
                    const active = i === hi;
                    return (
                      <button
                        key={med.id}
                        disabled={out}
                        ref={active ? (el) => el?.scrollIntoView({ block: 'nearest' }) : undefined}
                        onClick={() => pickMedicine(med)}
                        className={`w-full flex items-center gap-3 px-3 py-2 text-start ${active ? 'bg-teal-50' : 'bg-white hover:bg-slate-50'} ${out ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'}`}
                      >
                        <MedImage src={med.image_url} name={med.name_en} size={44} />
                        <div className="flex-1 min-w-0">
                          <div className="font-bold text-sm text-slate-900 truncate">{pick(med.name_en, med.name_ar)} <span className="font-normal text-slate-500 text-xs">{med.strength}</span></div>
                          <div className="text-[11px] text-slate-400 truncate">{med.active_ingredient} • {med.nearest_batch_number || '-'} • {expiryText(med)}</div>
                        </div>
                        <div className="text-end">
                          <div className="font-extrabold text-teal-700 text-sm">{money(med.selling_price)}</div>
                          <div className={`text-[11px] font-bold ${out ? 'text-rose-600' : med.is_low_stock ? 'text-amber-700' : 'text-emerald-700'}`}>{out ? L('نفد', 'Out') : `${med.available_quantity} ${L('علبة', 'box')}`}</div>
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>
          )}

          {/* Invoice lines grid */}
          <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
            <div className="px-4 py-2.5 bg-slate-700 text-white text-xs font-bold flex items-center justify-between">
              <span>{L('أصناف الفاتورة', 'Invoice items')} ({cart.reduce((s, x) => s + lineCount(x), 0)})</span>
              <span className="flex items-center gap-3">
                <button onClick={() => openSearch()} className="inline-flex items-center gap-1 bg-teal-600 hover:bg-teal-500 px-2 py-0.5 rounded-lg cursor-pointer">
                  <ScanBarcode className="w-4 h-4" /> {L('بحث', 'Search')} F2
                </button>
                <button onClick={holdCart} disabled={!hasCart} className="inline-flex items-center gap-1 opacity-90 hover:opacity-100 disabled:opacity-40 cursor-pointer">
                  <PauseCircle className="w-4 h-4" /> {L('تعليق', 'Hold')} F6
                </button>
                {hasCart && (
                  <button onClick={() => resetDraft()} className="hover:underline cursor-pointer">
                    {L('تفريغ', 'Clear')} F8
                  </button>
                )}
              </span>
            </div>
            <div className="overflow-x-auto min-h-[46vh]">
              <table className="w-full text-xs min-w-[980px]">
                <thead className="bg-slate-100 text-slate-600">
                  <tr>
                    <th className="px-2 py-2 w-8 text-center">#</th>
                    <th className="px-2 py-2 text-start">{L('الكود', 'Code')}</th>
                    <th className="px-2 py-2 text-start">{L('الصنف', 'Item')}</th>
                    <th className="px-2 py-2 text-center w-20">{L('علبة', 'Box')}</th>
                    <th className="px-2 py-2 text-center w-20">{L('شريط', 'Strip')}</th>
                    <th className="px-2 py-2 text-center w-20">{L('قرص', 'Tablet')}</th>
                    <th className="px-2 py-2 text-end">{L('السعر', 'Price')}</th>
                    <th className="px-2 py-2 text-center w-36">{L('خصم (قيمة / %)', 'Disc. (EGP / %)')}</th>
                    <th className="px-2 py-2 text-end">{L('الإجمالي', 'Total')}</th>
                    <th className="px-2 py-2 text-center">{L('تشغيلة / صلاحية', 'Batch / Exp')}</th>
                    <th className="px-2 py-2 text-center">{L('الرصيد', 'Stock')}</th>
                    <th className="px-2 py-2 w-8"></th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {cart.length === 0 && (
                    <tr>
                      <td colSpan={12} className="py-10 text-center text-slate-400">{t('emptyCart')}</td>
                    </tr>
                  )}
                  {insertAt === 0 && searchOpen && (<tr className="bg-amber-50"><td colSpan={12} className="px-3 py-2 text-xs text-amber-700">{L('اختار الصنف الجديد...', 'Pick the new item...')}</td></tr>)}
                  {cart.map((line, idx) => (
                    <Fragment key={line.lid}>
                    <tr
                      onClick={() => setSelRow(idx)}
                      onFocus={() => setSelRow(idx)}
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
                        <input
                          type="number"
                          min={0}
                          
                          value={line.boxes}
                          onFocus={(e) => e.target.select()}
                          onChange={(e) => setPart(line.lid, 'boxes', Number(e.target.value))}
                          {...(idx === cart.length - 1 && !stripsOk(line.medicine) ? { 'data-first-qty': '1' } : {})}
                          data-r={idx} data-c={0} onKeyDown={(e) => navCell(e, idx)}
                          className="w-16 text-center py-1 rounded-lg border border-slate-300 font-bold disabled:bg-slate-100 disabled:text-slate-300"
                        />
                      </td>
                      <td className="px-2 py-1.5 text-center">
                        <input
                          type="number"
                          min={0}
                          max={Math.max(1, line.medicine.strips_per_box || 1)}
                          disabled={!stripsOk(line.medicine)}
                          value={line.strips}
                          onFocus={(e) => e.target.select()}
                          onChange={(e) => setPart(line.lid, 'strips', Number(e.target.value))}
                          {...(idx === cart.length - 1 && stripsOk(line.medicine) ? { 'data-first-qty': '1' } : {})}
                          data-r={idx} data-c={1} onKeyDown={(e) => navCell(e, idx)}
                          className="w-16 text-center py-1 rounded-lg border border-slate-300 font-bold disabled:bg-slate-100 disabled:text-slate-300"
                        />
                      </td>
                      <td className="px-2 py-1.5 text-center">
                        <input
                          type="number"
                          min={0}
                          disabled={!tabletsOk(line.medicine)}
                          value={line.tabs}
                          onFocus={(e) => e.target.select()}
                          onChange={(e) => setPart(line.lid, 'tabs', Number(e.target.value))}
                          data-r={idx} data-c={2} onKeyDown={(e) => navCell(e, idx)}
                          className="w-16 text-center py-1 rounded-lg border border-slate-300 font-bold disabled:bg-slate-100 disabled:text-slate-300"
                        />
                      </td>
                      <td className="px-2 py-1.5 text-end">{money(unitPrice(line.medicine, 'box'))}{stripsOk(line.medicine) && <div className="text-[10px] text-slate-400">{L('شريط', 'Strip')} {money(unitPrice(line.medicine, 'strip'))}</div>}</td>
                      <td className="px-2 py-1.5 text-center">
                        <div className="flex items-center justify-center gap-1">
                          <input
                            type="number"
                            min={0}
                            step="0.5"
                            title={L('خصم بالقيمة', 'Discount (EGP)')}
                            value={line.discount}
                            onFocus={(e) => e.target.select()}
                            onChange={(e) => setLineDiscount(line.lid, Number(e.target.value))}
                            data-r={idx} data-c={3} onKeyDown={(e) => navCell(e, idx)}
                            className="w-16 text-center py-1 rounded-lg border border-slate-300"
                          />
                          <input
                            type="number"
                            min={0}
                            max={100}
                            step="0.5"
                            title={L('خصم %', 'Discount %')}
                            value={lineGross(line) > 0 ? Number(((line.discount / lineGross(line)) * 100).toFixed(1)) : 0}
                            onFocus={(e) => e.target.select()}
                            onChange={(e) => setLineDiscountPct(line.lid, Number(e.target.value))}
                            data-r={idx} data-c={4} onKeyDown={(e) => navCell(e, idx)}
                            className="w-14 text-center py-1 rounded-lg border border-slate-300"
                          />
                          <span className="text-slate-400">%</span>
                        </div>
                      </td>
                      <td className="px-2 py-1.5 text-end font-extrabold text-teal-700">
                        {money(Math.max(0, lineGross(line) - line.discount))}
                      </td>
                      <td className="px-2 py-1.5 text-center text-[11px] text-slate-500">
                        {line.medicine.nearest_batch_number} • {expiryText(line.medicine)}
                      </td>
                      <td className="px-2 py-1.5 text-center text-slate-600">{Math.floor((poolTablets(line.medicine) - lineTabs(line)) / tabsPerBox(line.medicine))} {L('علبة', 'Box')}{tabsPerBox(line.medicine) > 1 && (poolTablets(line.medicine) - lineTabs(line)) % tabsPerBox(line.medicine) > 0 ? ` +${(poolTablets(line.medicine) - lineTabs(line)) % tabsPerBox(line.medicine)} ${L('قرص', 'tab')}` : ''}</td>
                      <td className="px-2 py-1.5 text-center">
                        <button onClick={(e) => { e.stopPropagation(); removeLine(line.lid); }} className="p-1 text-slate-400 hover:text-rose-600 cursor-pointer">
                          <Trash2 className="w-4 h-4" />
                        </button>
                      </td>
                    </tr>
                    {insertAt === idx + 1 && searchOpen && (<tr className="bg-amber-50"><td colSpan={12} className="px-3 py-2 text-xs text-amber-700">{L('اختار الصنف الجديد...', 'Pick the new item...')}</td></tr>)}
                    </Fragment>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Totals and payment */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-3">
            <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
              <div className="px-4 py-2 bg-slate-100 text-xs font-bold text-slate-700">{L('الخصم', 'Discount')}</div>
              <div className="p-3 space-y-2.5 text-xs">
                <div>
                  <label className="text-[11px] font-semibold text-slate-500">{t('discount')} (EGP) — {L('الحد الأقصى', 'max')} {formatPct(cap, lang)}</label>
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
                        : L(`الخصم ${formatPct(discountPct, lang)} أعلى من المسموح (${formatPct(cap, lang)}). محتاج موافقة صيدلي/مدير.`, `Discount ${formatPct(discountPct, lang)} is above your limit (${formatPct(cap, lang)}). A pharmacist/manager must approve.`)}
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
                  <div className="flex justify-between text-amber-700 font-semibold"><span>{L(`رسوم المحفظة (${formatPct(WALLET_FEE_PCT, lang)})`, `Wallet fee (${formatPct(WALLET_FEE_PCT, lang)})`)}</span><span>+{money(walletFee)}</span></div>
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
                      <div className="text-[11px] text-slate-400">{formatDate(s.created_at, lang, true)}</div>
                    </td>
                    <td className="px-4 py-3 text-xs">{s.customer_name || (s.customer_name_en || s.customer_name_ar)}{s.order_type === 'delivery' && <span className="ms-1.5 px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 font-bold">توصيل{s.driver_name ? ` • ${s.driver_name}` : ''}</span>}</td>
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
                          onClick={() => setReceiptSale(s)}
                          className="p-1.5 rounded-lg hover:bg-teal-50 text-teal-700 cursor-pointer"
                          title="Download PDF"
                        >
                          <FileDown className="w-4 h-4" />
                        </button>
                        {s.status === 'completed' && user && ['admin', 'shift_manager', 'pharmacist', 'assistant'].includes(user.role) && (
                          <button
                            onClick={() => openReturn(s)}
                            className="p-1.5 rounded-lg hover:bg-rose-50 text-rose-600 cursor-pointer"
                            title={L('مرتجع', 'Return items')}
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

      {/* Return invoice dialog */}
      {returnSale && (
        <div className="fixed inset-0 bg-slate-900/60 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-3xl w-full max-w-lg p-6 shadow-2xl">
            <div className="flex items-center justify-between mb-1">
              <h3 className="font-bold text-slate-900">{L('مرتجع فاتورة', 'Return items')} {returnSale.invoice_number}</h3>
              <button onClick={() => setReturnSale(null)} className="p-1 rounded-lg hover:bg-slate-100"><X className="w-4 h-4" /></button>
            </div>
            <p className="text-xs text-slate-500 mb-4">{L('اختار الكمية اللي هترجع من كل صنف.', 'Choose how much of each item comes back.')}</p>
            <div className="space-y-2 max-h-72 overflow-y-auto">
              {returnSale.items.map((it) => {
                const left = it.quantity - (it.returned_quantity || 0);
                return (
                  <div key={it.id} className="flex items-center justify-between gap-3 border border-slate-200 rounded-xl px-3 py-2">
                    <div className="min-w-0">
                      <div className="text-sm font-semibold truncate">{pick(it.medicine_name_en, it.medicine_name_ar)}</div>
                      <div className="text-[11px] text-slate-400">
                        {L('اتباع', 'Sold')} {it.quantity} {it.unit === 'tablet' ? L('قرص', 'tabs') : L('علبة', 'box')}
                        {!!it.returned_quantity && ` - ${L('مرتجع قبل كده', 'returned before')} ${it.returned_quantity}`}
                      </div>
                    </div>
                    <input
                      type="number"
                      min={0}
                      max={left}
                      disabled={left === 0}
                      value={returnQty[it.id] || 0}
                      onChange={(e) => {
                        const v = Math.max(0, Math.min(left, Number(e.target.value) || 0));
                        setReturnQty({ ...returnQty, [it.id]: v });
                      }}
                      className="w-20 border border-slate-300 rounded-lg px-2 py-1 text-center text-sm"
                    />
                  </div>
                );
              })}
            </div>
            <input
              value={returnReason}
              onChange={(e) => setReturnReason(e.target.value)}
              placeholder={L('سبب المرتجع (اختياري)', 'Reason (optional)')}
              className="mt-3 w-full border border-slate-300 rounded-xl px-3 py-2 text-sm"
            />
            <div className="mt-4 flex items-center justify-between">
              <div className="text-sm">
                {L('المبلغ المسترد', 'Refund')}: <b>{money(returnRefund)}</b>
              </div>
              <div className="flex gap-2">
                <button onClick={() => setReturnSale(null)} className="px-4 py-2 rounded-xl text-sm text-slate-600 hover:bg-slate-100 cursor-pointer">{L('إلغاء', 'Cancel')}</button>
                <button onClick={submitReturn} className="px-4 py-2 rounded-xl text-sm font-semibold bg-rose-600 text-white hover:bg-rose-700 cursor-pointer">{L('تأكيد المرتجع', 'Confirm return')}</button>
              </div>
            </div>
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
            <div className="print-area">
            {Array.from({ length: copies }).map((_, ci) => (
            <div
              key={ci}
              className={`p-4 rounded-2xl border border-dashed border-slate-300 space-y-3 text-xs ${ci === 0 ? '' : 'hidden print:block'}`}
              style={ci < copies - 1 ? { breakAfter: 'page' } : undefined}
            >
              <div className="text-center border-b border-dashed border-slate-300 pb-3">
                {shop.pharmacy_logo && <img src={shop.pharmacy_logo} alt="" className="mx-auto mb-1.5 max-h-16 max-w-[160px] object-contain" />}
                <div className="font-extrabold text-base text-slate-900">{shop.pharmacy_name_en || 'PharmaCore Pharmacy'}{shop.pharmacy_name_ar ? ` • ${shop.pharmacy_name_ar}` : ' • صيدلية فارما كور'}</div>
                <div className="text-slate-500 mt-0.5">{pick(receiptSale.branch_name_en, receiptSale.branch_name_ar)}</div>
                <div className="font-mono font-bold text-teal-700 mt-1">{receiptSale.invoice_number}</div>
                <div className="text-[11px] text-slate-400">{formatDate(receiptSale.created_at, lang, true)}</div>
              </div>
              <div className="text-center text-[11px] font-bold border-b border-dashed border-slate-300 pb-2" dir="auto">
                {receiptSale.order_type === 'delivery' ? `نوع الطلب: توصيل${receiptSale.driver_name ? ` • السائق: ${receiptSale.driver_name}` : ''}` : 'نوع الطلب: استلام من الصيدلية'}
              </div>
              {true && (
                <div className="space-y-0.5 text-[11px] border-b border-dashed border-slate-300 pb-2" dir="auto">
                  <div><b>{L('كود العميل', 'Customer code')}:</b> {na(receiptSale.customer_code)}</div>
                  <div><b>{L('العميل', 'Customer')}:</b> {na(receiptSale.customer_name)}</div>
                  <div><b>{L('التليفون', 'Phone')}:</b> <span dir="ltr">{na(receiptSale.customer_phone)}</span></div>
                  <div><b>{L('العنوان', 'Address')}:</b> {na(receiptSale.customer_address)}</div>
                </div>
              )}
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
            ))}
            </div>

            <div className="flex items-center gap-2 mt-4">
              <label className="flex items-center gap-1.5 text-xs font-semibold text-slate-600 shrink-0">
                {lang === 'ar' ? 'عدد النسخ' : 'Copies'}
                <input
                  type="number"
                  min={1}
                  max={10}
                  value={copies}
                  onFocus={(e) => e.target.select()}
                  onChange={(e) => setCopies(Math.min(10, Math.max(1, Math.floor(Number(e.target.value) || 1))))}
                  className="w-14 text-center py-1.5 rounded-lg border border-slate-300 font-bold"
                />
              </label>
              <button
                onClick={() => window.print()}
                className="flex-1 py-2.5 rounded-xl bg-teal-700 text-white text-xs font-bold flex items-center justify-center gap-1.5 cursor-pointer"
              >
                <Printer className="w-4 h-4" />
                {t('print')}
              </button>
              <button
                onClick={() => { notify(L('اختر "حفظ كـ PDF" من نافذة الطباعة', 'Choose "Save as PDF" in the print window'), 'info' as any); window.print(); }}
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



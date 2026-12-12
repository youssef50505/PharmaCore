import React, { useEffect, useRef, useState } from 'react';
import { formatDate, formatNum } from '@/shared/i18n/i18n';
import { countErrorText, parseCount, parseMoney } from '@/shared/lib/countInput';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { DialogBox } from '@/shared/ui/DialogBox';
import { parseGs1Barcode } from '@/shared/lib/gs1Parser';
import { Truck, Plus, PackageCheck, CreditCard, Upload, X, Pencil, FileText, Ban, RotateCcw, XCircle, Clock, ScanBarcode, Printer } from 'lucide-react';
import { ContactsImportDialog } from '@/shared/ui/ContactsImportDialog';
import { canImportContacts } from '@/shared/lib/contactsImport';
import { apiRequest, fetchAllMedicines, retryKeyFor } from '@/shared/api/api';
import { IdempotencyBanner, refusalOf, IdempotencyRefusalKind } from '@/shared/ui/IdempotencyBanner';
import { useApp } from '@/shared/state/AppContext';
import { MedicineItem } from '@/shared/types';
import { SupplierPricesPanel, QuoteHint } from '@/modules/purchasing/components/SupplierPricesPanel';
import { digitsToAscii } from '@/shared/lib/countInput';
import { hasAnyRole, isOwnerRole } from '@/shared/lib/roles';
import { printPage } from '@/shared/lib/print';

const PAY_METHOD_LABEL: Record<string, [string, string]> = {
  bank_transfer: ['Bank Transfer', 'تحويل بنكي'],
  cash: ['Cash', 'نقدي'],
  cheque: ['Cheque', 'شيك'],
  instapay: ['InstaPay', 'إنستاباي'],
};

const PO_STATUS_AR: Record<string, string> = { pending: 'معلق', ordered: 'مطلوب', partial: 'استلام جزئي', received: 'مستلم', cancelled: 'ملغي' };

// The receipts have to add up to the line they came on, and the comparison is in whole tablets: a lot of 7 tablets
// out of a 10-tablet box is 7, never 0.7 of anything. Dividing into boxes made a false alarm on every pack that does
// not divide evenly, and a warning that cries wolf is one people learn to ignore (#1784).
const lotsTablets = (lots: any[]) => (lots || []).reduce(
  (t: number, l: any) => t + Number(l.boxes || 0) * Math.max(1, Number(l.units_per_box || 1)) + Number(l.loose_units || 0), 0);
const lotsBoxes = (lots: any[]) => (lots || []).reduce((t: number, l: any) => t + Number(l.boxes || 0), 0);
const lotsLoose = (lots: any[]) => (lots || []).reduce((t: number, l: any) => t + Number(l.loose_units || 0), 0);
// the line counts boxes; the tablets it stands for are whole tablets too, whatever the multiplication rounds to
const lineTablets = (it: any, lots: any[]) => {
  const upb = Math.max(1, Number((lots || [])[0]?.units_per_box || 1));
  return Math.round(Number(it.quantity_received || 0) * upb);
};

export const SuppliersPage: React.FC = () => {
  const { user, lang, pick, money, branches, selectedBranchId, notify } = useApp();
  const guard = useSubmitGuard();
  const writeKeys = useRef<Record<string, string>>({}); // Idempotency-Key per distinct money write, kept until the server confirms it
  const [tab, setTab] = useState<'orders' | 'suppliers' | 'aging' | 'prices'>('orders');
  const [suppliers, setSuppliers] = useState<any[]>([]);
  const [suppliersTotal, setSuppliersTotal] = useState(0);
  const [payables, setPayables] = useState<{ suppliers_with_balance: number; total_outstanding: number } | null>(null);
  const canSeeBookPayables = hasAnyRole(user?.role, ['admin']);
  const [supQuery, setSupQuery] = useState('');
  const [orders, setOrders] = useState<any[]>([]);
  const [ordersTotal, setOrdersTotal] = useState(0);
  const [openOrders, setOpenOrders] = useState<any[]>([]);
  const [loadingMore, setLoadingMore] = useState(false);
  const [medicines, setMedicines] = useState<MedicineItem[]>([]);
  // The first load is not the same thing as an empty supplier book: a slow or failed engine used to look
  // like "no suppliers", which invites a pharmacist to add a duplicate supplier.
  const [loadingSuppliers, setLoadingSuppliers] = useState(true);
  const [suppliersLoadError, setSuppliersLoadError] = useState<string | null>(null);

  const [supModal, setSupModal] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [poModal, setPoModal] = useState(false);
  const [paySupplier, setPaySupplier] = useState<any>(null);
  const [receivePO, setReceivePO] = useState<any>(null);
  const [editSupplierId, setEditSupplierId] = useState<number | null>(null);
  const [statement, setStatement] = useState<any>(null);
  const [printing, setPrinting] = useState(false);
  const [aging, setAging] = useState<any>(null);
  const [returnForm, setReturnForm] = useState({ batch_id: '', quantity: '1', unit: 'box' as 'box' | 'tablet', reason: '' });
  const canManage = hasAnyRole(user?.role, ['admin', 'pharmacist', 'inventory_manager']);

  const [supForm, setSupForm] = useState({ name_en: '', name_ar: '', contact_person: '', phone: '', email: '', address: '', payment_terms: 'Net 30' });
  // An idempotency refusal on any money write from this page: the first call is still running, its key already
  // belongs to a recorded document, or nobody knows whether it was saved. Shown at the top of the page, above
  // whichever dialog sent it, and every dialog's own submit waits while it is up.
  const [idemRefusal, setIdemRefusal] = useState<{ kind: IdempotencyRefusalKind; message: string } | null>(null);
  const [payForm, setPayForm] = useState({ amount: '1000', payment_method: 'bank_transfer', reference_no: '', notes: '' });
  const blankPoForm = {
    supplier_id: '',
    branch_id: (selectedBranchId || branches[0]?.id || 1) as number,
    notes: '',
    tax_amount: '',
    items: [{ medicine_id: '', quantity_ordered: '20', unit_cost: '50' }],
  };
  const [poForm, setPoForm] = useState(blankPoForm);
  const [receiveLines, setReceiveLines] = useState<any[]>([]);
  const [receiveScan, setReceiveScan] = useState('');
  const [receiveScanFeedback, setReceiveScanFeedback] = useState<{ kind: 'ok' | 'error'; text: string } | null>(null);

  const branchQs = selectedBranchId ? `branch_id=${selectedBranchId}&` : '';
  const load = async () => {
    const poMeta: { total?: number } = {};
    const supMeta: { total?: number } = {};
    const supQs = supQuery.trim() ? `&q=${encodeURIComponent(supQuery.trim())}` : '';
    setLoadingSuppliers(true);
    setSuppliersLoadError(null);
    try {
      const [sups, pos, open, meds, agingData] = await Promise.all([
        // one page, and the server says how many suppliers match so the page can say when it is not showing all of them
        apiRequest<any[]>(`/api/suppliers?include_inactive=true&limit=1000${supQs}`, {}, supMeta),
        // newest orders, one page at a time; "load more" below the list fetches the rest
        apiRequest<any[]>(`/api/purchases?${branchQs}limit=200`, {}, poMeta),
        // every order that is still open, so the pending KPI is exact even when the list is paged
        apiRequest<any[]>(`/api/purchases?${branchQs}status=pending,partial&limit=1000`),
        fetchAllMedicines<MedicineItem>(),
        canManage ? apiRequest<any>('/api/purchases/payables-aging').catch(() => null) : Promise.resolve(null),
      ]);
      setSuppliers(sups);
      setSuppliersTotal(supMeta.total ?? sups.length);
      setOrders(pos);
      setOrdersTotal(poMeta.total ?? pos.length);
      setOpenOrders(open);
      setMedicines(meds);
      if (agingData) setAging(agingData);
    } catch (err: any) {
      // Any of the page's requests failing leaves the screen without its data; say so and offer a retry
      // instead of showing the empty-supplier-book message.
      setSuppliersLoadError(err?.message || pick('The engine did not answer.', 'المحرك لم يستجب.'));
    } finally {
      setLoadingSuppliers(false);
    }
  };

  const loadMoreOrders = async () => {
    setLoadingMore(true);
    try {
      const more = await apiRequest<any[]>(`/api/purchases?${branchQs}limit=200&offset=${orders.length}`);
      setOrders((prev) => {
        const seen = new Set(prev.map((o) => o.id));
        return [...prev, ...more.filter((o) => !seen.has(o.id))];
      });
    } catch (err: any) {
      notify(err.message, 'error'); noteRefusal(err);
    } finally {
      setLoadingMore(false);
    }
  };

  useEffect(() => {
    load();
  }, [selectedBranchId]);

  // Supplier money is owner-only, so only an owner asks for the book-wide payables figure; everyone else keeps
  // summing the page, as before.
  useEffect(() => {
    if (!canSeeBookPayables) { setPayables(null); return; }
    apiRequest<any>('/api/suppliers/payables-summary').then(setPayables).catch(() => setPayables(null));
  }, [canSeeBookPayables]);

  // The search asks the server, so it is how a pharmacy with more suppliers than one page reaches the rest;
  // the short pause keeps it to one request per word.
  const firstSupQuery = useRef(true);
  useEffect(() => {
    if (firstSupQuery.current) { firstSupQuery.current = false; return; }
    const t = setTimeout(() => { load(); }, 300);
    return () => clearTimeout(t);
  }, [supQuery]);

  const blankSupForm = { name_en: '', name_ar: '', contact_person: '', phone: '', email: '', address: '', payment_terms: 'Net 30' };

  const handleSaveSupplier = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      setIdemRefusal(null); // a fresh attempt answers the last refusal
      try {
        if (editSupplierId) {
          await apiRequest(`/api/suppliers/${editSupplierId}`, { method: 'PUT', body: JSON.stringify(supForm) });
          notify(lang === 'ar' ? 'تم تحديث المورد' : 'Supplier updated');
        } else {
          await apiRequest('/api/suppliers', { method: 'POST', body: JSON.stringify(supForm) });
          notify(lang === 'ar' ? 'تمت إضافة المورد' : 'Supplier added');
        }
        setSupModal(false);
        setEditSupplierId(null);
        setSupForm(blankSupForm);
        load();
      } catch (err: any) {
        notify(err.message, 'error'); noteRefusal(err);
      }
    });
  };

  const openEditSupplier = (sup: any) => {
    setEditSupplierId(sup.id);
    setSupForm({
      name_en: sup.name_en, name_ar: sup.name_ar, contact_person: sup.contact_person || '',
      phone: sup.phone || '', email: sup.email || '', address: sup.address || '',
      payment_terms: sup.payment_terms || 'Net 30',
    });
    setSupModal(true);
  };

  const handleDeactivate = async (sup: any) => {
    if (!window.confirm(lang === 'ar' ? `إيقاف ${pick(sup.name_en, sup.name_ar)}؟` : `Deactivate ${pick(sup.name_en, sup.name_ar)}?`)) return;
    try {
      await apiRequest(`/api/suppliers/${sup.id}/deactivate`, { method: 'POST' });
      notify(lang === 'ar' ? 'تم إيقاف المورد' : 'Supplier deactivated');
      load();
    } catch (err: any) { notify(err.message, 'error'); noteRefusal(err); }
  };

  const handleReactivate = async (sup: any) => {
    try {
      await apiRequest(`/api/suppliers/${sup.id}/reactivate`, { method: 'POST' });
      notify(lang === 'ar' ? 'تم إعادة تفعيل المورد' : 'Supplier reactivated');
      load();
    } catch (err: any) { notify(err.message, 'error'); noteRefusal(err); }
  };

  const openStatement = async (sup: any) => {
    try {
      const [st, prices] = await Promise.all([
        apiRequest<any>(`/api/suppliers/${sup.id}/statement`),
        apiRequest<any[]>(`/api/suppliers/${sup.id}/price-history`),
      ]);
      const [notes, batches] = canManage
        ? await Promise.all([
            apiRequest<any[]>(`/api/suppliers/${sup.id}/credit-notes`),
            apiRequest<any[]>(`/api/suppliers/${sup.id}/returnable-batches`),
          ])
        : [[], []];
      setStatement({ ...st, price_history: prices.slice(0, 12), credit_notes: notes, batches });
      setPrinting(false);
      setReturnForm({ batch_id: '', quantity: '1', unit: 'box', reason: '' });
    } catch (err: any) { notify(err.message, 'error'); noteRefusal(err); }
  };

  const handleReturn = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      setIdemRefusal(null); // a fresh attempt answers the last refusal
      try {
        const q = parseCount(returnForm.quantity);
        if (!('value' in q) || q.value < 1) { notify('error' in q ? countErrorText(q.error, pick) : pick('Type the quantity.', 'اكتب الكمية.'), 'error'); return; }
        const body = JSON.stringify({ batch_id: Number(returnForm.batch_id), quantity: q.value, unit: returnForm.unit, reason: returnForm.reason });
        const sig = `ret:${statement.supplier_id}:${body}`;
        const r: any = await apiRequest(`/api/suppliers/${statement.supplier_id}/returns`, { method: 'POST', headers: { 'Idempotency-Key': retryKeyFor(writeKeys.current, sig) }, body });
        delete writeKeys.current[sig];
        notify(lang === 'ar' ? `إشعار دائن ${r.credit_number}: ${money(r.amount)}` : `${r.credit_number}: ${money(r.amount)}`);
        await openStatement({ id: statement.supplier_id });
        load();
      } catch (err: any) { notify(err.message, 'error'); noteRefusal(err); }
    });
  };

  const handleCancelPO = async (po: any) => {
    if (!window.confirm(lang === 'ar'
      ? `إلغاء أمر الشراء \u2066${po.po_number}\u2069؟ سيتم إرجاع التشغيلات المستلمة التي لم تُستخدم.`
      : `Cancel purchase order ${po.po_number}? Untouched received batches will be returned.`)) return;
    try {
      await apiRequest(`/api/purchases/${po.id}/cancel`, { method: 'POST' });
      notify(lang === 'ar' ? 'تم إلغاء أمر الشراء' : 'Purchase order cancelled');
      load();
    } catch (err: any) { notify(err.message, 'error'); noteRefusal(err); }
  };

  const handleApprovePO = async (po: any) => {
    try {
      await apiRequest(`/api/purchases/${po.id}/approve`, { method: 'POST' });
      notify(lang === 'ar' ? `تمت الموافقة على \u2066${po.po_number}\u2069` : `${po.po_number} approved`);
      load();
    } catch (err: any) { notify(err.message, 'error'); noteRefusal(err); }
  };

  /** Keep the refusal on screen instead of a toast that disappears while the dialog is still open. */
  const noteRefusal = (err: any) => {
    const r = refusalOf(err);
    if (r) setIdemRefusal({ kind: r.kind, message: r.message });
  };

  const handlePaySupplier = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      setIdemRefusal(null); // a fresh attempt answers the last refusal
      try {
        const amt = parseMoney(payForm.amount);
        if (amt === null || amt <= 0) { notify(pick('Type the amount.', 'اكتب المبلغ.'), 'error'); return; }
        const body = JSON.stringify({ supplier_id: paySupplier.id, ...payForm, amount: amt });
        const sig = `pay:${body}`;
        await apiRequest('/api/suppliers/payments', { method: 'POST', headers: { 'Idempotency-Key': retryKeyFor(writeKeys.current, sig) }, body });
        delete writeKeys.current[sig];
        notify(lang === 'ar' ? 'تم تسجيل دفعة المورد' : 'Supplier payment recorded');
        setPaySupplier(null);
        load();
      } catch (err: any) {
        notify(err.message, 'error'); noteRefusal(err);
      }
    });
  };

  const handleCreatePO = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      setIdemRefusal(null); // a fresh attempt answers the last refusal
      try {
        const cleanItems: { medicine_id: number; quantity_ordered: number; unit_cost: number }[] = [];
        for (const i of poForm.items.filter((x) => x.medicine_id)) {
          const q = parseCount(String(i.quantity_ordered));
          if (!('value' in q) || q.value < 1) { notify('error' in q ? countErrorText(q.error, pick) : pick('Type the quantity.', 'اكتب الكمية.'), 'error'); return; }
          const c = parseMoney(String(i.unit_cost));
          if (c === null || c < 0) { notify(pick('Type the unit cost.', 'اكتب التكلفة.'), 'error'); return; }
          cleanItems.push({ medicine_id: Number(i.medicine_id), quantity_ordered: q.value, unit_cost: c });
        }
        const taxRaw = poForm.tax_amount.trim();
        const tax = taxRaw === '' ? null : parseMoney(taxRaw);
        if (taxRaw !== '' && (tax === null || tax < 0)) { notify(pick('Type the invoice VAT.', 'اكتب ضريبة الفاتورة.'), 'error'); return; }
        const body = JSON.stringify({
          supplier_id: Number(poForm.supplier_id),
          branch_id: Number(poForm.branch_id),
          notes: poForm.notes,
          ...(tax !== null ? { tax_amount: tax } : {}),  // input VAT from the supplier invoice; unit costs are net of it
          items: cleanItems,
        });
        const sig = `po:${body}`;
        await apiRequest('/api/purchases', { method: 'POST', headers: { 'Idempotency-Key': retryKeyFor(writeKeys.current, sig) }, body });
        delete writeKeys.current[sig];
        notify(lang === 'ar' ? 'تم إنشاء أمر الشراء' : 'Purchase order created');
        setPoModal(false);
        load();
      } catch (err: any) {
        notify(err.message, 'error'); noteRefusal(err);
      }
    });
  };

  const updateReceiveLine = (idx: number, patch: Record<string, unknown>) =>
    setReceiveLines((lines) => lines.map((l, i) => (i === idx ? { ...l, ...patch } : l)));
  // a line with 0 (or blank) quantity is one the supplier did not deliver this time: it is left out of the receipt
  const receivingLine = (l: any): boolean => {
    const raw = String(l.quantity_received ?? '').trim();
    if (raw === '') return false;
    const q = parseCount(raw);
    return 'value' in q && q.value > 0;
  };
  const updatePoItem = (idx: number, patch: Record<string, unknown>) =>
    setPoForm((f) => ({ ...f, items: f.items.map((it, i) => (i === idx ? { ...it, ...patch } : it)) }));

  const openReceive = (po: any) => {
    setReceivePO(po);
    setReceiveScan('');
    setReceiveScanFeedback(null);
    // only what is still outstanding: a partly received order must not offer the full ordered quantity again
    const remainingOf = (it: any): number =>
      Math.max(0, Number(it.quantity_remaining ?? (Number(it.quantity_ordered) - Number(it.quantity_received || 0))));
    setReceiveLines(
      po.items.filter((it: any) => remainingOf(it) > 0).map((it: any) => {
        const med = medicines.find((m) => m.id === it.medicine_id);
        return {
          item_id: it.id,
          medicine_id: it.medicine_id,
          barcode: String(it.barcode || med?.barcode || '').trim(),
          name: pick(it.medicine_name_en, it.medicine_name_ar),
          quantity_received: String(remainingOf(it)),
          // never generated: the lot printed on the pack is what a recall looks up (#1462)
          batch_number: '',
          // left empty on purpose: the date printed on the pack must be typed or scanned via GS1, never guessed
          expiry_date: '',
        };
      })
    );
  };

  const applyReceiveGs1Scan = () => {
    const raw = receiveScan.trim();
    if (!raw) return;
    const parsed = parseGs1Barcode(raw);
    if (!parsed.isGs1 && !parsed.ean13) {
      setReceiveScanFeedback({
        kind: 'error',
        text: lang === 'ar' ? 'تعذر قراءة باركود GS1. تأكد من المسح أو أدخل البيانات يدوياً.' : 'Could not parse GS1 barcode. Scan again or enter batch/expiry manually.',
      });
      return;
    }
    if (parsed.isExpired) {
      setReceiveScanFeedback({
        kind: 'error',
        text: lang === 'ar'
          ? `تحذير: العبوة منتهية الصلاحية (\u2066${formatDate(parsed.expiryDate, lang)}\u2069) — تم حظر التعبئة التلقائية.`
          : `Blocked: scanned pack is expired (${formatDate(parsed.expiryDate, lang)}) — cannot receive expired stock.`,
      });
      setReceiveScan('');
      return;
    }
    const candidates = [parsed.gtin, parsed.ean13, raw].filter(Boolean);
    let idx = receiveLines.findIndex((l) => {
      const bc = String(l.barcode || '').trim();
      if (!bc) return false;
      const padded = bc.length === 13 ? `0${bc}` : bc;
      return candidates.includes(bc) || candidates.includes(padded);
    });
    if (idx === -1 && receiveLines.length === 1 && parsed.isGs1 && (parsed.batchNumber || parsed.expiryDate)) {
      idx = 0;
    }
    if (idx === -1) {
      setReceiveScanFeedback({
        kind: 'error',
        text: lang === 'ar' ? 'هذا الباركود غير مطابق لأي صنف في أمر الشراء الحالي.' : 'Scanned barcode does not match any item in this purchase order.',
      });
      setReceiveScan('');
      return;
    }
    const patch: Record<string, unknown> = {};
    if (parsed.batchNumber) patch.batch_number = parsed.batchNumber;
    if (parsed.expiryDate) patch.expiry_date = parsed.expiryDate;
    if (Object.keys(patch).length > 0) {
      updateReceiveLine(idx, patch);
    }
    const matchedName = receiveLines[idx].name;
    setReceiveScanFeedback({
      kind: 'ok',
      text: lang === 'ar'
        ? `تم تطبيق GS1 على ${matchedName}${parsed.batchNumber ? ` • تشغيلة \u2066${parsed.batchNumber}\u2069` : ''}${parsed.expiryDate ? ` • صلاحية \u2066${formatDate(parsed.expiryDate, lang)}\u2069` : ''}`
        : `GS1 applied to ${matchedName}${parsed.batchNumber ? ` • batch ${parsed.batchNumber}` : ''}${parsed.expiryDate ? ` • exp ${parsed.expiryDate}` : ''}`,
    });
    setReceiveScan('');
  };

  const handleReceiveSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      setIdemRefusal(null); // a fresh attempt answers the last refusal
      try {
        const items: { item_id: number; quantity_received: number; batch_number: string; expiry_date: string }[] = [];
        for (const l of receiveLines) {
          const raw = String(l.quantity_received ?? '').trim();
          if (raw === '') continue;  // left blank: this line did not arrive
          const q = parseCount(raw);
          if (!('value' in q) || q.value < 0) { notify('error' in q ? countErrorText(q.error, pick) : pick('Type the quantity received.', 'اكتب الكمية المستلمة.'), 'error'); return; }
          if (q.value === 0) continue;  // 0 = the supplier did not deliver this line
          if (!String(l.batch_number || '').trim() || !l.expiry_date) {
            notify(pick(`Enter the batch number and expiry date for ${l.name}.`, `اكتب رقم التشغيلة وتاريخ الصلاحية لـ ${l.name}.`), 'error');
            return;
          }
          items.push({ item_id: l.item_id, quantity_received: q.value, batch_number: l.batch_number, expiry_date: l.expiry_date });
        }
        if (items.length === 0) {
          notify(pick('Nothing to receive: type a quantity for at least one line.', 'لا يوجد شيء للاستلام: اكتب كمية لسطر واحد على الأقل.'), 'error');
          return;
        }
        const body = JSON.stringify({ items });
        const sig = `rcv:${receivePO.id}:${body}`;
        await apiRequest(`/api/purchases/${receivePO.id}/receive`, { method: 'POST', headers: { 'Idempotency-Key': retryKeyFor(writeKeys.current, sig) }, body });
        delete writeKeys.current[sig];
        notify(lang === 'ar' ? 'تم استلام أمر الشراء وإنشاء تشغيلات المخزون!' : 'Purchase order received & stock batches created!');
        setReceivePO(null);
        load();
      } catch (err: any) {
        notify(err.message, 'error'); noteRefusal(err);
      }
    });
  };

  const bucketLabel = (k: string) => {
    if (k === 'current') return pick('Current', 'غير مستحق');
    if (k === '90+') return `${formatNum(90, lang)}+`;
    const [a, b] = k.split('-').map(Number);
    return `${formatNum(a, lang)}-${formatNum(b, lang)}`;
  };
  // The payables figure covers every supplier, not the page that happens to be loaded. A non-owner gets no figure at
  // all rather than a page sum that is knowingly short: a wrong money number is worse than none.
  const totalPayables = payables ? payables.total_outstanding : null;
  const suppliersWithBalance = payables ? payables.suppliers_with_balance : null;
  const pendingOrdersCount = openOrders.length;
  const pendingOrdersValue = openOrders.reduce((sum, o) => sum + Number(o.total_amount || 0), 0);

  return (
    <div className="space-y-5">
      {idemRefusal && (
        <IdempotencyBanner kind={idemRefusal.kind} message={idemRefusal.message} disableSubmit={idemRefusal.kind === 'in-progress'} />
      )}
      {/* Purchasing KPI Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <div className="bg-white p-4 rounded-2xl border border-slate-200 min-w-0">
          <div className="text-xs font-semibold text-slate-500">
            {lang === 'ar' ? 'إجمالي مديونية الموردين' : 'Total Supplier Payables'}
          </div>
          <div
            data-testid="total-payables"
            className={`text-xl xl:text-2xl font-extrabold mt-1 tabular-nums whitespace-nowrap ${totalPayables && totalPayables > 0 ? 'text-rose-600' : 'text-emerald-700'}`}
          >
            {totalPayables === null ? '—' : money(totalPayables)}
          </div>
          <div className="text-[11px] text-slate-400 mt-0.5">
            {suppliersWithBalance === null
              ? ''
              : lang === 'ar'
                ? `على ${formatNum(suppliersWithBalance, lang)} مورد عليهم مديونية`
                : `Across ${formatNum(suppliersWithBalance, lang)} suppliers with a balance`}
          </div>
        </div>
        <div className="bg-white p-4 rounded-2xl border border-slate-200 min-w-0">
          <div className="text-xs font-semibold text-slate-500">
            {lang === 'ar' ? 'أوامر شراء قيد الانتظار' : 'Pending Purchase Orders'}
          </div>
          <div className="text-xl xl:text-2xl font-extrabold text-amber-700 mt-1 tabular-nums">
            {formatNum(pendingOrdersCount, lang)}
          </div>
          <div className="text-[11px] text-slate-400 mt-0.5 tabular-nums whitespace-nowrap">
            {lang === 'ar' ? 'القيمة:' : 'Value:'} {money(pendingOrdersValue)}
          </div>
        </div>
        <div className="bg-white p-4 rounded-2xl border border-slate-200 min-w-0">
          <div className="text-xs font-semibold text-slate-500">
            {lang === 'ar' ? 'الموردون' : 'Suppliers'}
          </div>
          <div className="text-xl xl:text-2xl font-extrabold text-teal-700 mt-1 tabular-nums">
            {/* a dash until the supplier page lands: the count starts at 0, and a card that says "0 suppliers" for a
                second on a shop with forty of them is a number the owner reads and believes */}
            {loadingSuppliers ? '—' : formatNum(Math.max(suppliersTotal, suppliers.length), lang)}
          </div>
          <div className="text-[11px] text-slate-400 mt-0.5">
            {lang === 'ar' ? `${formatNum(ordersTotal, lang)} أمر شراء مسجل` : `${formatNum(ordersTotal, lang)} total orders`}
          </div>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-xl bg-white border border-slate-200 p-1">
          <button
            onClick={() => setTab('orders')}
            className={`px-4 py-2 rounded-lg text-xs font-bold cursor-pointer ${tab === 'orders' ? 'bg-teal-700 text-white' : 'text-slate-600'}`}
          >
            {lang === 'ar' ? 'أوامر الشراء' : 'Purchase Orders'} ({formatNum(ordersTotal, lang)})
          </button>
          <button
            onClick={() => setTab('suppliers')}
            className={`px-4 py-2 rounded-lg text-xs font-bold cursor-pointer ${tab === 'suppliers' ? 'bg-teal-700 text-white' : 'text-slate-600'}`}
          >
            {lang === 'ar' ? 'الموردون والمديونيات' : 'Suppliers & Payables'} ({loadingSuppliers ? '—' : formatNum(Math.max(suppliersTotal, suppliers.length), lang)})
          </button>
          <button
            onClick={() => setTab('prices')}
            className={`px-4 py-2 rounded-lg text-xs font-bold cursor-pointer ${tab === 'prices' ? 'bg-teal-700 text-white' : 'text-slate-600'}`}
          >
            {lang === 'ar' ? 'أسعار الموردين' : 'Price Lists'}
          </button>
          {canManage && (
            <button
              onClick={() => setTab('aging')}
              className={`px-4 py-2 rounded-lg text-xs font-bold cursor-pointer ${tab === 'aging' ? 'bg-teal-700 text-white' : 'text-slate-600'}`}
            >
              {lang === 'ar' ? 'أعمار المديونية' : 'Payables Aging'}
              {aging && aging.overdue_total > 0 && (
                <span className="ms-1.5 px-1.5 py-0.5 rounded-full bg-rose-100 text-rose-700 text-[10px]">{money(aging.overdue_total)}</span>
              )}
            </button>
          )}
        </div>

        <div className="flex gap-2">
          {canImportContacts(user?.role) && (
            <button
              onClick={() => setImportOpen(true)}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-bold cursor-pointer"
              data-testid="suppliers-import-open"
            >
              <Upload className="w-4 h-4" />
              {lang === 'ar' ? 'استيراد' : 'Import'}
            </button>
          )}
          <button
            onClick={() => { setEditSupplierId(null); setSupForm(blankSupForm); setSupModal(true); }}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-bold cursor-pointer"
          >
            <Truck className="w-4 h-4" />
            {lang === 'ar' ? 'مورد جديد' : 'New Supplier'}
          </button>
          <button
            onClick={() => {
              setPoForm({
                ...blankPoForm,
                branch_id: selectedBranchId || branches.find((b) => b.is_main)?.id || branches[0]?.id || 1,
              });
              setPoModal(true);
            }}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer"
          >
            <Plus className="w-4 h-4" />
            {lang === 'ar' ? 'أمر شراء جديد' : 'New Purchase Order'}
          </button>
        </div>
      </div>

      {/* The first load is not an empty book: while it is in flight, or after it failed, the page says so
          instead of showing an empty orders or suppliers list. */}
      {loadingSuppliers && suppliers.length === 0 && orders.length === 0 ? (
        <div
          role="status"
          aria-busy="true"
          data-testid="suppliers-loading"
          className="bg-white rounded-2xl border border-slate-200 p-6 flex items-center justify-center gap-2 text-sm text-slate-500"
        >
          <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-slate-300 border-t-teal-600" />
          <span>{pick('Loading suppliers and purchase orders…', 'جارٍ تحميل الموردين وأوامر الشراء…')}</span>
        </div>
      ) : suppliersLoadError && suppliers.length === 0 && orders.length === 0 ? (
        <div
          data-testid="suppliers-load-error"
          className="bg-white rounded-2xl border border-rose-200 p-6 text-center text-sm text-rose-700 space-y-2"
        >
          <div>{pick('Could not load suppliers and purchase orders', 'تعذّر تحميل الموردين وأوامر الشراء')}: {suppliersLoadError}</div>
          <button
            type="button"
            data-testid="suppliers-retry"
            onClick={() => { void load(); }}
            className="px-3 py-1.5 rounded-lg border border-rose-200 hover:bg-rose-50 text-[11px] font-bold text-rose-700 cursor-pointer"
          >
            {pick('Try again', 'جرّب تاني')}
          </button>
        </div>
      ) : tab === 'orders' ? (
        <div className="space-y-3">
          {orders.length === 0 && (
            <div className="bg-white rounded-2xl border border-slate-200 p-6 text-center text-sm text-slate-400">
              {lang === 'ar' ? 'لا توجد أوامر شراء بعد' : 'No purchase orders yet'}
            </div>
          )}
          {orders.map((po) => (
            <div key={po.id} className="bg-white rounded-2xl border border-slate-200 p-5">
              <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-slate-100">
                <div>
                  <div className="flex items-center gap-2">
                    <bdi dir="ltr" className="font-mono font-bold text-teal-700">{po.po_number}</bdi>
                    <span
                      className={`px-2 py-0.5 rounded-full text-[11px] font-bold uppercase ${
                        po.status === 'received' ? 'bg-emerald-100 text-emerald-800' : po.status === 'cancelled' ? 'bg-slate-200 text-slate-500' : 'bg-amber-100 text-amber-800'
                      }`}
                    >
                      {lang === 'ar' ? (PO_STATUS_AR[po.status] || po.status) : po.status}
                    </span>
                    {po.approval_status === 'awaiting_approval' && po.status !== 'cancelled' && (
                      <span className="px-2 py-0.5 rounded-full text-[11px] font-bold bg-rose-100 text-rose-800">{lang === 'ar' ? 'في انتظار الموافقة' : 'Awaiting approval'}</span>
                    )}
                  </div>
                  <div className="text-xs text-slate-600 mt-1">
                    {pick(po.supplier_name_en, po.supplier_name_ar)} • {pick(po.branch_name_en, po.branch_name_ar || po.branch_name_en)} • {formatDate(po.order_date, lang)}
                  </div>
                </div>
                <div className="flex items-center gap-3">
                  <div className="text-end">
                    <div className="text-sm whitespace-nowrap font-extrabold text-slate-900">{money(po.total_amount)}</div>
                    <div className="text-[11px] whitespace-nowrap text-slate-400">{lang === 'ar' ? 'مدفوع' : 'Paid'}: {money(po.paid_amount)}</div>
                    {po.tax_amount != null && (
                      <div className="text-[11px] whitespace-nowrap text-slate-400">{lang === 'ar' ? 'ضريبة' : 'VAT'}: {money(po.tax_amount)}</div>
                    )}
                  </div>
                  {po.approval_status === 'awaiting_approval' && po.status !== 'cancelled' && isOwnerRole(user?.role) && (
                    <button
                      onClick={() => handleApprovePO(po)}
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer"
                    >
                      {lang === 'ar' ? 'موافقة' : 'Approve'}
                    </button>
                  )}
                  {po.status !== 'received' && po.status !== 'cancelled' && (
                    <button
                      disabled={po.approval_status === 'awaiting_approval'}
                      title={po.approval_status === 'awaiting_approval' ? (lang === 'ar' ? 'محتاج موافقة الأدمن الأول' : 'Needs admin approval first') : undefined}
                      onClick={() => openReceive(po)}
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 disabled:cursor-not-allowed text-white text-xs font-bold cursor-pointer"
                    >
                      <PackageCheck className="w-4 h-4" />
                      {lang === 'ar' ? 'استلام وإضافة للمخزون' : 'Receive into Stock'}
                    </button>
                  )}
                  {po.status !== 'received' && po.status !== 'cancelled' && canManage && (
                    <button
                      onClick={() => handleCancelPO(po)}
                      className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-rose-200 text-rose-600 hover:bg-rose-50 text-xs font-bold cursor-pointer"
                    >
                      <XCircle className="w-4 h-4" />
                      {lang === 'ar' ? 'إلغاء الأمر' : 'Cancel PO'}
                    </button>
                  )}
                </div>
              </div>
              <div className="mt-3 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
                {po.items.map((it: any) => (
                  <div key={it.id} className="p-2.5 rounded-xl bg-slate-50 text-xs flex justify-between">
                    <div>
                      <div className="font-semibold">{pick(it.medicine_name_en, it.medicine_name_ar)}</div>
                      <div className="text-[11px] text-slate-400">{lang === 'ar' ? 'الكمية' : 'Qty'}: {formatNum(it.quantity_ordered, lang)} {it.unit === 'strip' ? (lang === 'ar' ? 'شريط' : 'strips') : (lang === 'ar' ? 'علبة' : 'boxes')} × {money(it.unit_cost)}</div>
                      {/* a line keeps only the last lot it received; the lots that actually came in are listed here (#1784) */}
                      {/* a line that says it received stock but has no receipt movement is a contradiction: the lots
                          cannot be shown, and silence would read as "this screen does not do that" (#1784) */}
                      {Number(it.quantity_received || 0) > 0 && !(Array.isArray(it.receipt_lots) && it.receipt_lots.length > 0) && (
                        <div className="mt-1 text-[11px] text-amber-700" data-testid={`po-no-lots-${po.id}-${it.id}`}>
                          {pick('Received, but no receipts are recorded in the ledger.',
                                'مستلم، بس مفيش استلامات مسجلة في الليدجر.')}
                        </div>
                      )}
                      {Array.isArray(it.receipt_lots) && it.receipt_lots.length > 0 && (
                        <div className="mt-1" data-testid={`po-lots-${po.id}-${it.id}`}>
                          <div className="text-[10px] font-semibold text-slate-500">
                            {pick('Lots received', 'التشغيلات المستلمة')}: {formatNum(it.receipt_lots.length, lang)}
                            {' · '}
                            {lotsBoxes(it.receipt_lots) > 0 && <>{formatNum(lotsBoxes(it.receipt_lots), lang)} {lang === 'ar' ? 'علبة' : 'boxes'}</>}
                            {lotsBoxes(it.receipt_lots) > 0 && lotsLoose(it.receipt_lots) > 0 && ' + '}
                            {lotsLoose(it.receipt_lots) > 0 && <>{formatNum(lotsLoose(it.receipt_lots), lang)} {lang === 'ar' ? 'قرص' : 'tablets'}</>}
                          </div>
                          {/* the lots are the receipts: if they do not add up to the line, the movements disagree
                              with the line and that has to be seen, not smoothed over */}
                          {lotsTablets(it.receipt_lots) !== lineTablets(it, it.receipt_lots) && (
                            <div className="text-[11px] text-rose-700 font-semibold" role="alert">
                              {pick(
                                `The lots add up to ${formatNum(lotsTablets(it.receipt_lots), lang)} tablets but the line stands for ${formatNum(lineTablets(it, it.receipt_lots), lang)}.`,
                                `الـlots مجموعها ${formatNum(lotsTablets(it.receipt_lots), lang)} قرص والسطر بيمثل ${formatNum(lineTablets(it, it.receipt_lots), lang)}.`,
                              )}
                            </div>
                          )}
                          {it.receipt_lots.map((lot: any, i: number) => (
                            <div key={`${lot.batch_number}-${i}`} className="text-[11px] text-slate-500">
                              <bdi dir="ltr" className="font-mono">{lot.batch_number}</bdi>
                              {' · '}{formatNum(lot.boxes, lang)} {lang === 'ar' ? 'علبة' : 'boxes'}
                              {lot.loose_units > 0 && <>{' + '}{formatNum(lot.loose_units, lang)} {lang === 'ar' ? 'قرص' : 'tablets'}</>}
                              {lot.expiry_date && <>{' · '}{lang === 'ar' ? 'صلاحية' : 'exp'} <bdi dir="ltr">{formatDate(lot.expiry_date, lang)}</bdi></>}
                              {lot.received_at && <>{' · '}<bdi dir="ltr">{formatDate(lot.received_at, lang)}</bdi></>}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                    <div className="font-bold">{money(it.line_total)}</div>
                  </div>
                ))}
              </div>
            </div>
          ))}
          {ordersTotal > orders.length && (
            <div className="flex items-center justify-between gap-3 bg-white rounded-2xl border border-slate-200 p-3 text-xs text-slate-600">
              <span>
                {lang === 'ar'
                  ? `عرض ${formatNum(orders.length, lang)} من ${formatNum(ordersTotal, lang)} أمر شراء`
                  : `Showing ${formatNum(orders.length, lang)} of ${formatNum(ordersTotal, lang)} orders`}
              </span>
              <button
                type="button"
                disabled={loadingMore}
                onClick={loadMoreOrders}
                className="px-3 py-1.5 rounded-xl bg-teal-700 text-white font-semibold cursor-pointer disabled:opacity-60"
              >
                {lang === 'ar' ? 'عرض المزيد' : 'Load more'}
              </button>
            </div>
          )}
        </div>
      ) : tab === 'prices' ? (
        <SupplierPricesPanel suppliers={suppliers} medicines={medicines} />
      ) : tab === 'aging' ? (
        <div className="space-y-3">
          {(!aging || aging.suppliers.length === 0) && (
            <div className="bg-white rounded-2xl border border-slate-200 p-6 text-center text-sm text-slate-400">
              {lang === 'ar' ? 'لا توجد مديونيات مستحقة للموردين' : 'No outstanding supplier payables'}
            </div>
          )}
          {aging?.suppliers.map((e: any) => (
            <div key={e.supplier_id} className="bg-white rounded-2xl border border-slate-200 p-5">
              <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-slate-100">
                <div>
                  <span className="font-bold text-slate-900">{pick(e.name_en, e.name_ar)}</span>
                  <span className="ms-2 text-xs text-slate-400">{e.payment_terms}</span>
                </div>
                <div className="text-end">
                  <div className="text-sm font-extrabold text-slate-900">{money(e.balance_due)}</div>
                  {e.overdue_total > 0 && (
                    <div className="text-[11px] font-bold text-rose-600">
                      {lang === 'ar' ? 'متأخر' : 'Overdue'}: {money(e.overdue_total)} ({formatNum(e.max_days_overdue, lang)} {lang === 'ar' ? 'يوم' : 'days'})
                    </div>
                  )}
                </div>
              </div>
              <div className="flex flex-wrap gap-2 mt-3 text-[11px] font-bold">
                {[
                  ['current', 'bg-emerald-50 text-emerald-700'],
                  ['1-30', 'bg-amber-50 text-amber-700'],
                  ['31-60', 'bg-orange-50 text-orange-700'],
                  ['61-90', 'bg-rose-50 text-rose-700'],
                  ['90+', 'bg-rose-100 text-rose-800'],
                ].map(([k, cls]: any) => (
                  <span key={k} className={`px-2.5 py-1.5 rounded-lg ${cls}`}>
                    <bdi dir="ltr">{bucketLabel(k)}</bdi>: {money(e.buckets[k] || 0)}
                  </span>
                ))}
              </div>
              {e.overdue_pos.length > 0 && (
                <div className="mt-3 space-y-1.5">
                  {e.overdue_pos.map((p: any) => (
                    <div key={p.po_number} className="flex flex-wrap justify-between gap-2 p-2.5 rounded-xl bg-rose-50/60 text-xs">
                      <span className="font-mono font-bold text-teal-700">{p.po_number}</span>
                      <span className="text-slate-500">{lang === 'ar' ? 'استحقاق' : 'Due'}: {p.due_date}</span>
                      <span className="font-bold text-rose-600">{formatNum(p.days_overdue, lang)} {lang === 'ar' ? 'يوم تأخير' : 'days overdue'}</span>
                      <span className="font-bold">{money(p.outstanding)}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="md:col-span-2 bg-white rounded-2xl border border-slate-200 p-3 flex flex-wrap items-center gap-3">
            <input
              value={supQuery}
              onChange={(e) => setSupQuery(e.target.value)}
              placeholder={pick('Search suppliers by name or phone', 'ابحث عن مورد بالاسم أو التليفون')}
              aria-label={pick('Search suppliers', 'بحث في الموردين')}
              className="flex-1 min-w-[220px] px-3 py-2 rounded-xl border border-slate-200 text-sm bg-white"
              dir="auto"
            />
            {suppliersTotal > suppliers.length && (
              <span className="text-xs font-bold text-amber-700" data-testid="suppliers-cap-note">
                {pick(
                  `Showing ${formatNum(suppliers.length, lang)} of ${formatNum(suppliersTotal, lang)} — search to reach the rest`,
                  `المعروض ${formatNum(suppliers.length, lang)} من ${formatNum(suppliersTotal, lang)} — استخدم البحث للوصول للباقي`,
                )}
              </span>
            )}
          </div>
          {suppliers.length === 0 && (
            <div className="md:col-span-2 bg-white rounded-2xl border border-slate-200 p-6 text-center text-sm text-slate-400">
              {supQuery.trim() ? (
                <div className="space-y-2" data-testid="suppliers-search-empty">
                  <div>
                    {lang === 'ar'
                      ? `مفيش موردين مطابقين لـ «${supQuery.trim()}»`
                      : `No suppliers match "${supQuery.trim()}"`}
                  </div>
                  <button
                    type="button"
                    onClick={() => setSupQuery('')}
                    className="px-3 py-1.5 rounded-lg border border-slate-200 hover:bg-slate-50 text-[11px] font-bold text-slate-600 cursor-pointer"
                  >
                    {lang === 'ar' ? 'امسح البحث' : 'Clear search'}
                  </button>
                </div>
              ) : (
                <>{lang === 'ar' ? 'لا يوجد موردون بعد' : 'No suppliers yet'}</>
              )}
            </div>
          )}
          {suppliers.map((s) => (
            <div key={s.id} className={`bg-white rounded-2xl border border-slate-200 p-5 flex flex-col justify-between gap-3 ${s.is_active === false ? 'opacity-60' : ''}`}>
              <div>
                <div className="flex items-start justify-between">
                  <div>
                    <h3 className="font-bold text-slate-900">{pick(s.name_en, s.name_ar)}</h3>
                    <div className="text-xs text-slate-500">{s.contact_person} • {s.phone}</div>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {s.is_active === false && (
                      <span className="px-2 py-0.5 rounded-full bg-slate-200 text-slate-600 text-[11px] font-bold">{lang === 'ar' ? 'موقوف' : 'Inactive'}</span>
                    )}
                    <span className="px-2.5 py-1 rounded-full bg-slate-100 text-xs font-semibold text-slate-600">{s.payment_terms}</span>
                  </div>
                </div>
                <div className="text-xs text-slate-500 mt-2">{s.address}</div>
                <div className="flex flex-wrap gap-2 mt-3">
                  <button
                    onClick={() => openStatement(s)}
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-200 hover:bg-slate-50 text-[11px] font-bold text-slate-600 cursor-pointer"
                  >
                    <FileText className="w-3.5 h-3.5" />
                    {lang === 'ar' ? 'كشف حساب' : 'Statement'}
                  </button>
                  {canManage && s.is_active !== false && (
                    <>
                      <button
                        onClick={() => openEditSupplier(s)}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-200 hover:bg-slate-50 text-[11px] font-bold text-slate-600 cursor-pointer"
                      >
                        <Pencil className="w-3.5 h-3.5" />
                        {lang === 'ar' ? 'تعديل' : 'Edit'}
                      </button>
                      <button
                        onClick={() => handleDeactivate(s)}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-rose-200 hover:bg-rose-50 text-[11px] font-bold text-rose-600 cursor-pointer"
                      >
                        <Ban className="w-3.5 h-3.5" />
                        {lang === 'ar' ? 'إيقاف' : 'Deactivate'}
                      </button>
                    </>
                  )}
                  {canManage && s.is_active === false && (
                    <button
                      onClick={() => handleReactivate(s)}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-emerald-200 hover:bg-emerald-50 text-[11px] font-bold text-emerald-700 cursor-pointer"
                    >
                      <RotateCcw className="w-3.5 h-3.5" />
                      {lang === 'ar' ? 'إعادة تفعيل' : 'Reactivate'}
                    </button>
                  )}
                </div>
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
                      setPayForm({ amount: String(s.balance_due), payment_method: 'bank_transfer', reference_no: '', notes: '' });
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
      {importOpen && (
        <ContactsImportDialog kind="suppliers" onClose={() => setImportOpen(false)} onApplied={() => { setImportOpen(false); load(); }} />
      )}
      {supModal && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <DialogBox onClose={() => { setSupModal(false); setEditSupplierId(null); }} labelledBy="sup-dlg-1" className="bg-white rounded-3xl w-full max-w-lg p-6 shadow-2xl">
            <div className="flex justify-between items-center mb-4">
              <h3 id="sup-dlg-1" className="font-bold">{editSupplierId ? (lang === 'ar' ? 'تعديل مورد' : 'Edit Supplier') : (lang === 'ar' ? 'مورد جديد' : 'Add Supplier')}</h3>
              <button type="button" aria-label={lang === 'ar' ? 'إغلاق' : 'Close'} onClick={() => { setSupModal(false); setEditSupplierId(null); }}><X className="w-5 h-5" /></button>
            </div>
            <form onSubmit={handleSaveSupplier} className="grid grid-cols-2 gap-3 text-sm">
              <input aria-label={lang === 'ar' ? 'الاسم بالإنجليزية' : 'English Name'} required placeholder={lang === 'ar' ? 'الاسم بالإنجليزية *' : 'English Name *'} value={supForm.name_en} onChange={(e) => setSupForm({ ...supForm, name_en: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input aria-label={lang === 'ar' ? 'الاسم بالعربية' : 'Arabic Name'} required placeholder={lang === 'ar' ? 'الاسم بالعربية *' : 'Arabic Name *'} value={supForm.name_ar} onChange={(e) => setSupForm({ ...supForm, name_ar: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input aria-label={lang === 'ar' ? 'جهة الاتصال' : 'Contact Person'} placeholder={lang === 'ar' ? 'جهة الاتصال' : 'Contact Person'} value={supForm.contact_person} onChange={(e) => setSupForm({ ...supForm, contact_person: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input inputMode="tel" dir="ltr" aria-label={lang === 'ar' ? 'التليفون' : 'Phone'} placeholder={lang === 'ar' ? 'التليفون' : 'Phone'} value={supForm.phone} onChange={(e) => setSupForm({ ...supForm, phone: digitsToAscii(e.target.value) })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input aria-label={lang === 'ar' ? 'البريد الإلكتروني' : 'Email'} placeholder={lang === 'ar' ? 'البريد الإلكتروني' : 'Email'} value={supForm.email} onChange={(e) => setSupForm({ ...supForm, email: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input aria-label={lang === 'ar' ? 'شروط الدفع (مثال: صافي 30 يوم)' : 'Payment Terms (e.g. Net 30)'} placeholder={lang === 'ar' ? 'شروط الدفع (مثال: صافي 30 يوم)' : 'Payment Terms (e.g. Net 30)'} value={supForm.payment_terms} onChange={(e) => setSupForm({ ...supForm, payment_terms: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input aria-label={lang === 'ar' ? 'العنوان' : 'Address'} placeholder={lang === 'ar' ? 'العنوان' : 'Address'} value={supForm.address} onChange={(e) => setSupForm({ ...supForm, address: e.target.value })} className="col-span-2 px-3 py-2 rounded-xl border border-slate-200" />
              <div className="col-span-2 flex justify-end gap-2 pt-2">
                <button type="button" onClick={() => { setSupModal(false); setEditSupplierId(null); }} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold">{lang === 'ar' ? 'إلغاء' : 'Cancel'}</button>
                <button type="submit" className="px-5 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold">{lang === 'ar' ? 'حفظ المورد' : 'Save Supplier'}</button>
              </div>
            </form>
          </DialogBox>
        </div>
      )}

      {/* New PO Modal */}
      {poModal && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <DialogBox onClose={() => setPoModal(false)} labelledBy="sup-dlg-2" className="bg-white rounded-3xl w-full max-w-2xl max-h-[88vh] overflow-y-auto p-6 shadow-2xl">
            <div className="flex justify-between items-center mb-4">
              <h3 id="sup-dlg-2" className="font-bold">{lang === 'ar' ? 'إنشاء أمر شراء' : 'Create Purchase Order'}</h3>
              <button type="button" aria-label={lang === 'ar' ? 'إغلاق' : 'Close'} onClick={() => setPoModal(false)}><X className="w-5 h-5" /></button>
            </div>
            <form onSubmit={handleCreatePO} className="space-y-4 text-sm">
              <div className="grid grid-cols-2 gap-3">
                <select aria-label={lang === 'ar' ? 'المورد' : 'Supplier'} required value={poForm.supplier_id} onChange={(e) => setPoForm({ ...poForm, supplier_id: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200 bg-white">
                  <option value="">{lang === 'ar' ? '-- اختر المورد --' : '-- Select Supplier --'}</option>
                  {suppliers.map((s) => <option key={s.id} value={s.id}>{pick(s.name_en, s.name_ar)}</option>)}
                </select>
                <select aria-label={lang === 'ar' ? 'الفرع' : 'Branch'} value={poForm.branch_id} onChange={(e) => setPoForm({ ...poForm, branch_id: Number(e.target.value) })} className="px-3 py-2 rounded-xl border border-slate-200 bg-white">
                  {branches.map((b) => <option key={b.id} value={b.id}>{pick(b.name_en, b.name_ar)}</option>)}
                </select>
              </div>
              <div className="space-y-2">
                {poForm.items.map((item, idx) => (
                  <div key={idx} className="grid grid-cols-12 gap-2 items-center">
                    <select aria-label={lang === 'ar' ? 'الدواء' : 'Medicine'}
                      required
                      value={item.medicine_id}
                      onChange={(e) => {
                        const med = medicines.find((m) => m.id === Number(e.target.value));
                        const next = [...poForm.items];
                        next[idx] = { ...next[idx], medicine_id: e.target.value, unit_cost: med ? String(med.purchase_price) : next[idx].unit_cost };
                        setPoForm({ ...poForm, items: next });
                      }}
                      className="col-span-6 px-2.5 py-2 rounded-xl border border-slate-200 bg-white text-xs"
                    >
                      <option value="">{lang === 'ar' ? '-- الدواء --' : '-- Medicine --'}</option>
                      {medicines.map((m) => <option key={m.id} value={m.id}>{pick(m.name_en, m.name_ar)}</option>)}
                    </select>
                    <input aria-label={lang === 'ar' ? 'الكمية' : 'Quantity'}
                      type="text"
                      inputMode="numeric"
                      value={item.quantity_ordered}
                      onChange={(e) => updatePoItem(idx, { quantity_ordered: e.target.value })}
                      placeholder={lang === 'ar' ? 'الكمية (علبة)' : 'Qty (boxes)'}
                      className="col-span-3 px-2.5 py-2 rounded-xl border border-slate-200 text-xs"
                    />
                    <input aria-label={lang === 'ar' ? 'التكلفة' : 'Unit cost'}
                      type="text"
                      inputMode="decimal"
                      value={item.unit_cost}
                      onChange={(e) => updatePoItem(idx, { unit_cost: e.target.value })}
                      placeholder={lang === 'ar' ? 'التكلفة' : 'Cost'}
                      className="col-span-3 px-2.5 py-2 rounded-xl border border-slate-200 text-xs"
                    />
                    <QuoteHint medicineId={String(item.medicine_id)} onUse={(price) => updatePoItem(idx, { unit_cost: String(price) })} />
                  </div>
                ))}
                <button
                  type="button"
                  onClick={() => setPoForm({ ...poForm, items: [...poForm.items, { medicine_id: '', quantity_ordered: '15', unit_cost: '40' }] })}
                  className="text-xs font-bold text-teal-700 hover:underline cursor-pointer"
                >
                  {lang === 'ar' ? '+ إضافة صنف آخر' : '+ Add another item'}
                </button>
              </div>
              <input aria-label={lang === 'ar' ? 'ضريبة الفاتورة' : 'Invoice VAT'} placeholder={lang === 'ar' ? 'ضريبة القيمة المضافة على الفاتورة (اختياري، الأسعار بدونها)' : 'Invoice VAT (optional; prices are net of it)'}
                type="text" inputMode="decimal" value={poForm.tax_amount} onChange={(e) => setPoForm({ ...poForm, tax_amount: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-slate-200" />
              <input aria-label={lang === 'ar' ? 'ملاحظات الأمر' : 'Order Notes'} placeholder={lang === 'ar' ? 'ملاحظات الأمر' : 'Order Notes'} value={poForm.notes} onChange={(e) => setPoForm({ ...poForm, notes: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-slate-200" />
              <div className="flex justify-end gap-2">
                <button type="button" onClick={() => setPoModal(false)} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold">{lang === 'ar' ? 'إلغاء' : 'Cancel'}</button>
                <button type="submit" disabled={!!idemRefusal} className="px-5 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold disabled:opacity-50">{lang === 'ar' ? 'إنشاء الأمر' : 'Create Order'}</button>
              </div>
            </form>
          </DialogBox>
        </div>
      )}

      {/* Receive PO Modal */}
      {receivePO && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <DialogBox onClose={() => setReceivePO(null)} labelledBy="sup-dlg-3" className="bg-white rounded-3xl w-full max-w-2xl p-6 shadow-2xl">
            <div className="flex justify-between items-center mb-4">
              <h3 id="sup-dlg-3" className="font-bold">{lang === 'ar' ? `استلام ${receivePO.po_number} وإضافته للمخزون` : `Receive ${receivePO.po_number} into Stock`}</h3>
              <button type="button" aria-label={lang === 'ar' ? 'إغلاق' : 'Close'} onClick={() => setReceivePO(null)}><X className="w-5 h-5" /></button>
            </div>
            <form onSubmit={handleReceiveSubmit} className="space-y-3 text-xs">
              <div className="p-3 rounded-xl bg-teal-50/70 border border-teal-200/70 space-y-2">
                <div className="flex items-center gap-2">
                  <ScanBarcode className="w-4 h-4 text-teal-700 shrink-0" />
                  <input
                    aria-label={lang === 'ar' ? 'مسح باركود GS1 2D للعبوة' : 'Scan GS1 2D pack barcode'}
                    value={receiveScan}
                    onChange={(e) => setReceiveScan(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        e.preventDefault();
                        applyReceiveGs1Scan();
                      }
                    }}
                    placeholder={lang === 'ar' ? 'امسح باركود GS1 2D (GTIN + الصلاحية + التشغيلة) واضغط Enter...' : 'Scan GS1 2D barcode (GTIN + expiry + batch) and press Enter...'}
                    className="flex-1 px-2.5 py-1.5 rounded-lg border border-teal-200 bg-white font-mono text-xs"
                  />
                  <button
                    type="button"
                    onClick={applyReceiveGs1Scan}
                    className="px-3 py-1.5 rounded-lg bg-teal-700 hover:bg-teal-800 text-white font-bold shrink-0 cursor-pointer"
                  >
                    {lang === 'ar' ? 'تطبيق GS1' : 'Apply GS1'}
                  </button>
                </div>
                {receiveScanFeedback && (
                  <div
                    role="status"
                    className={`px-2.5 py-1.5 rounded-lg text-[11px] font-semibold ${
                      receiveScanFeedback.kind === 'error'
                        ? 'bg-rose-50 text-rose-700 border border-rose-200'
                        : 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                    }`}
                  >
                    {receiveScanFeedback.text}
                  </div>
                )}
              </div>
              {receiveLines.map((l, idx) => (
                <div key={l.item_id} className="grid grid-cols-12 gap-2 items-center p-3 rounded-xl bg-slate-50">
                  <div className="col-span-4 font-bold">{l.name}</div>
                  <input aria-label={lang === 'ar' ? 'الكمية المستلمة' : 'Quantity received'}
                    type="text"
                    inputMode="numeric"
                    value={l.quantity_received}
                    onChange={(e) => updateReceiveLine(idx, { quantity_received: e.target.value })}
                    className="col-span-2 px-2 py-1.5 rounded-lg border border-slate-200 bg-white"
                  />
                  <input aria-label={lang === 'ar' ? 'رقم التشغيلة' : 'Batch number'}
                    required={receivingLine(l)}
                    onInvalid={(e) => e.currentTarget.setCustomValidity(pick('Type the batch number.', 'اكتب رقم التشغيلة.'))}
                    onInput={(e) => e.currentTarget.setCustomValidity('')}
                    value={l.batch_number}
                    onChange={(e) => updateReceiveLine(idx, { batch_number: e.target.value })}
                    placeholder={lang === 'ar' ? 'رقم التشغيلة' : 'Batch #'}
                    className="col-span-3 px-2 py-1.5 rounded-lg border border-slate-200 bg-white font-mono"
                  />
                  <input aria-label={lang === 'ar' ? 'تاريخ الانتهاء' : 'Expiry date'}
                    type="date"
                    required={receivingLine(l)}
                    onInvalid={(e) => e.currentTarget.setCustomValidity(pick('Type the expiry date printed on the pack.', 'اكتب تاريخ الصلاحية المكتوب على العبوة.'))}
                    onInput={(e) => e.currentTarget.setCustomValidity('')}
                    value={l.expiry_date}
                    onChange={(e) => updateReceiveLine(idx, { expiry_date: e.target.value })}
                    className="col-span-3 px-2 py-1.5 rounded-lg border border-slate-200 bg-white"
                  />
                </div>
              ))}
              <p className="text-[11px] text-slate-500">{lang === 'ar' ? 'رقم التشغيلة هو الرقم المطبوع على العبوة، وهو اللي بيتم عليه الاستدعاء. مسح باركود GS1 بيجيب الرقم والصلاحية مع بعض.' : 'The batch number is the one printed on the pack, the lot a recall looks up. A GS1 scan fills it with the expiry.'}</p>
              <p className="text-[11px] text-slate-500">{lang === 'ar' ? 'اكتب 0 في السطر اللي مجاش مع الاستلام ده، وهيتسجل الباقي بس.' : 'Type 0 on a line the supplier did not deliver this time: only the rest is received.'}</p>
              <div className="flex justify-end gap-2 pt-3">
                <button type="button" onClick={() => setReceivePO(null)} className="px-4 py-2 rounded-xl border border-slate-200 font-bold">{lang === 'ar' ? 'إلغاء' : 'Cancel'}</button>
                <button type="submit" disabled={!!idemRefusal} className="px-5 py-2 rounded-xl bg-emerald-600 text-white font-bold disabled:opacity-50">{lang === 'ar' ? 'تأكيد الاستلام وإنشاء التشغيلات' : 'Confirm Receipt & Create Batches'}</button>
              </div>
            </form>
          </DialogBox>
        </div>
      )}

      {/* Supplier Payment Modal */}
      {paySupplier && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <DialogBox onClose={() => setPaySupplier(null)} labelledBy="sup-dlg-4" className="bg-white rounded-3xl w-full max-w-md p-6 shadow-2xl">
            <div className="flex justify-between items-center mb-4">
              <h3 id="sup-dlg-4" className="font-bold">{lang === 'ar' ? `سداد دفعة: ${pick(paySupplier.name_en, paySupplier.name_ar)}` : `Pay ${pick(paySupplier.name_en, paySupplier.name_ar)}`}</h3>
              <button type="button" aria-label={lang === 'ar' ? 'إغلاق' : 'Close'} onClick={() => setPaySupplier(null)}><X className="w-5 h-5" /></button>
            </div>
            <form onSubmit={handlePaySupplier} className="space-y-3 text-sm">
              <div>
                <label className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'المبلغ (ج.م)' : 'Amount (EGP)'}</label>
                <input aria-label={lang === 'ar' ? 'المبلغ' : 'Amount'} type="text" inputMode="decimal" required value={payForm.amount} onChange={(e) => setPayForm({ ...payForm, amount: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'طريقة الدفع' : 'Payment Method'}</label>
                <select aria-label={lang === 'ar' ? 'طريقة الدفع' : 'Payment method'} value={payForm.payment_method} onChange={(e) => setPayForm({ ...payForm, payment_method: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200 bg-white">
                  <option value="bank_transfer">{lang === 'ar' ? 'تحويل بنكي' : 'Bank Transfer'}</option>
                  <option value="cash">{lang === 'ar' ? 'نقدي' : 'Cash'}</option>
                  <option value="cheque">{lang === 'ar' ? 'شيك' : 'Cheque'}</option>
                  <option value="instapay">{lang === 'ar' ? 'إنستاباي' : 'InstaPay'}</option>
                </select>
              </div>
              <input aria-label={lang === 'ar' ? 'الرقم المرجعي' : 'Reference Number'} placeholder={lang === 'ar' ? 'الرقم المرجعي' : 'Reference Number'} value={payForm.reference_no} onChange={(e) => setPayForm({ ...payForm, reference_no: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-slate-200" />
              <div className="flex justify-end gap-2 pt-2">
                <button type="button" onClick={() => setPaySupplier(null)} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold">{lang === 'ar' ? 'إلغاء' : 'Cancel'}</button>
                <button type="submit" disabled={!!idemRefusal} className="px-5 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold disabled:opacity-50">{lang === 'ar' ? 'تأكيد الدفع' : 'Confirm Payment'}</button>
              </div>
            </form>
          </DialogBox>
        </div>
      )}

      {/* Supplier Statement Modal */}
      {statement && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <DialogBox onClose={() => setStatement(null)} labelledBy="sup-dlg-5" className="bg-white rounded-3xl w-full max-w-2xl max-h-[88vh] overflow-y-auto p-6 shadow-2xl">
            <div className="flex justify-between items-center mb-4">
              <h3 id="sup-dlg-5" className="font-bold">{lang === 'ar' ? 'كشف حساب' : 'Statement'}: {pick(statement.name_en, statement.name_ar)}</h3>
              <div className="flex items-center gap-2">
                <button type="button" onClick={() => setPrinting(true)} className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-teal-700 text-white text-[11px] font-bold cursor-pointer" data-testid="print-statement">
                  <Printer className="w-3.5 h-3.5" />{lang === 'ar' ? 'طباعة كشف الحساب' : 'Print statement'}
                </button>
                <button type="button" aria-label={lang === 'ar' ? 'إغلاق' : 'Close'} onClick={() => setStatement(null)}><X className="w-5 h-5" /></button>
              </div>
            </div>
            {printing && (
              <div className="space-y-3 mb-4" data-testid="statement-print-view">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="font-bold text-sm text-emerald-700">{lang === 'ar' ? 'كشف الحساب جاهز للطباعة' : 'Statement ready to print'}</div>
                  <div className="flex gap-2">
                    <button type="button" onClick={() => printPage(lang)} className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-teal-700 text-white text-xs font-bold cursor-pointer"><Printer className="w-3.5 h-3.5" />{lang === 'ar' ? 'طباعة' : 'Print'}</button>
                    <button type="button" onClick={() => setPrinting(false)} className="px-3 py-1.5 rounded-lg border border-slate-200 text-xs font-bold cursor-pointer">{lang === 'ar' ? 'رجوع' : 'Back'}</button>
                  </div>
                </div>
                <div className="print-area print-sheet a4-slip mx-auto w-full max-w-3xl bg-white border border-dashed border-slate-300 rounded-lg p-5 text-xs space-y-3 text-slate-800" dir={lang === 'ar' ? 'rtl' : 'ltr'} data-testid="statement-print">
                  <div className="text-center font-extrabold text-sm">{lang === 'ar' ? 'كشف حساب مورد' : 'Supplier statement'}</div>
                  <div className="text-center font-bold text-slate-600">{pick(statement.name_en, statement.name_ar)}</div>
                  <div className="text-center text-slate-500">{statement.payment_terms || ''}</div>
                  <div className="text-center text-slate-400">{lang === 'ar' ? 'طُبع' : 'Printed'}: {formatDate(new Date().toISOString(), lang)}</div>
                  {/* the route to the balance, line by line and in order: a supplier holding this sheet has to be able
                      to add it up. Every figure printed here is one of the four that make the closing number. */}
                  <div className="border-t border-dashed border-slate-300 pt-2 space-y-1" data-testid="statement-waterfall">
                    <div className="flex justify-between"><span>{lang === 'ar' ? 'رصيد افتتاحي (الرصيد قبل أول مستند مطبوع تحت)' : 'Opening balance (before the first document below)'}</span><span className="tabular-nums" data-testid="statement-opening"><span className="amount">{money(statement.opening_balance)}</span></span></div>
                    <div className="flex justify-between"><span>{lang === 'ar' ? '+ مشتريات مستلمة (شاملة الضريبة)' : '+ Received purchases (VAT included)'}</span><span className="tabular-nums" data-testid="statement-purchases"><span className="amount">{money(statement.total_purchased)}</span></span></div>
                    <div className="flex justify-between"><span>{lang === 'ar' ? '- إشعارات دائن مطبقة' : '- Credit notes applied'}</span><span className="tabular-nums" data-testid="statement-credits"><span className="amount">{money(Number(statement.credits_applied || 0))}</span></span></div>
                    {(statement.credit_notes || []).map((c: any) => (
                      <div key={c.id} className="flex justify-between text-slate-600 ps-4" data-testid={`statement-credit-${c.credit_number}`}>
                        <span className="font-mono">{c.credit_number}{c.created_at ? ` • ${formatDate(c.created_at, lang)}` : ''}</span>
                        <span className="tabular-nums"><span className="amount">{money(c.applied_amount)}</span></span>
                      </div>
                    ))}
                    <div className="flex justify-between"><span>{lang === 'ar' ? '- مدفوعات' : '- Payments'}</span><span className="tabular-nums" data-testid="statement-payments"><span className="amount">{money(statement.total_paid)}</span></span></div>
                    {Math.abs(Number(statement.other_adjustments) || 0) > 0.004 && (
                      <div className="flex justify-between"><span>{lang === 'ar' ? '+/- رصيد مرحّل على حساب المورد (مش شراء ولا دفع)' : '+/- Balance carried on the supplier account (not a purchase or a payment)'}</span><span className="tabular-nums" data-testid="statement-adjustments"><span className="amount">{money(statement.other_adjustments)}</span></span></div>
                    )}
                    <div className="flex justify-between font-extrabold text-sm border-t border-dashed border-slate-300 pt-1"><span>{lang === 'ar' ? '= الرصيد المستحق' : '= Balance due'}</span><span className="tabular-nums" data-testid="statement-due"><span className="amount">{money(statement.balance_due)}</span></span></div>
                    {/* the same five figures written as one sum, so the reader can check the sheet without a calculator:
                        the numbers are the ones printed above, digits and sign, and nothing else is in them */}
                    {/* dir="ltr" because the line is a sum, not a sentence: in an RTL paragraph bidi reorders the
                        runs and the reader sees "19,720 = 8,200 + 500 - 410 - 12,430 + 0", the sum backwards */}
                    <div className="text-slate-500 tabular-nums" dir="ltr" data-testid="statement-arith">
                      {money(statement.opening_balance)} + {money(statement.total_purchased)} - {money(Number(statement.credits_applied || 0))} - {money(statement.total_paid)}
                      {Math.abs(Number(statement.other_adjustments) || 0) > 0.004
                        ? ` ${Number(statement.other_adjustments) < 0 ? '-' : '+'} ${money(Math.abs(Number(statement.other_adjustments)))}`
                        : ''}
                      {' = '}{money(statement.balance_due)}
                    </div>
                  </div>
                  <table className="w-full border-t border-dashed border-slate-300">
                    <thead><tr>
                      <th className="text-start py-1">{lang === 'ar' ? 'أمر الشراء' : 'PO'}</th>
                      <th className="text-start py-1">{lang === 'ar' ? 'التاريخ' : 'Date'}</th>
                      <th className="text-start py-1">{lang === 'ar' ? 'الحالة' : 'Status'}</th>
                      <th className="text-start py-1">{lang === 'ar' ? 'الإجمالي' : 'Total'}</th>
                      <th className="text-start py-1">{lang === 'ar' ? 'المدفوع' : 'Paid'}</th>
                    </tr></thead>
                    <tbody className="divide-y divide-slate-100">
                      {statement.purchase_orders.map((p: any) => (
                        <tr key={p.id}>
                          <td className="py-1 font-mono">{p.po_number}</td>
                          <td className="py-1 whitespace-nowrap">{p.order_date ? formatDate(p.order_date, lang) : ''}</td>
                          <td className="py-1">{lang === 'ar' ? (PO_STATUS_AR[p.status] || p.status) : p.status}</td>
                          <td className="py-1 tabular-nums"><span className="amount">{money(p.total_amount)}</span></td>
                          <td className="py-1 tabular-nums"><span className="amount">{money(p.paid_amount)}</span></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {statement.payments.length > 0 && (
                    <table className="w-full border-t border-dashed border-slate-300">
                      <thead><tr>
                        <th className="text-start py-1">{lang === 'ar' ? 'تاريخ الدفع' : 'Paid on'}</th>
                        <th className="text-start py-1">{lang === 'ar' ? 'الطريقة' : 'Method'}</th>
                        <th className="text-start py-1">{lang === 'ar' ? 'المرجع' : 'Reference'}</th>
                        <th className="text-start py-1">{lang === 'ar' ? 'المبلغ' : 'Amount'}</th>
                      </tr></thead>
                      <tbody className="divide-y divide-slate-100">
                        {statement.payments.map((p: any) => (
                          <tr key={p.id}>
                            <td className="py-1 whitespace-nowrap">{p.paid_at ? formatDate(p.paid_at, lang) : ''}</td>
                            <td className="py-1">{PAY_METHOD_LABEL[p.payment_method] ? PAY_METHOD_LABEL[p.payment_method][lang === 'ar' ? 1 : 0] : p.payment_method}</td>
                            <td className="py-1 font-mono">{p.reference_no}</td>
                            <td className="py-1 tabular-nums"><span className="amount">{money(p.amount)}</span></td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                  <div className="text-slate-400 border-t border-dashed border-slate-300 pt-2">
                    {lang === 'ar' ? 'المستحق = افتتاحي + مشتريات مستلمة − إشعارات دائن − مدفوعات + رصيد مرحّل على الحساب' : 'Due = opening + received purchases - credit notes - payments + balance carried on the account'}
                  </div>
                  <div className="border-t border-dashed border-slate-300 pt-6 flex justify-between text-slate-500">
                    <span>{lang === 'ar' ? 'توقيع المورد' : 'Supplier signature'}: ................</span>
                    <span>{lang === 'ar' ? 'الصيدلي' : 'Pharmacist'}: ................</span>
                  </div>
                </div>
              </div>
            )}
            <div className="grid grid-cols-3 gap-2 text-center text-xs">
              <div className="p-3 rounded-xl bg-slate-50">
                <div className="text-slate-400">{lang === 'ar' ? 'إجمالي المشتريات' : 'Total Purchased'}</div>
                <div className="font-extrabold text-sm mt-1"><span className="amount">{money(statement.total_purchased)}</span></div>
              </div>
              <div className="p-3 rounded-xl bg-slate-50">
                <div className="text-slate-400">{lang === 'ar' ? 'إجمالي المدفوع' : 'Total Paid'}</div>
                <div className="font-extrabold text-sm mt-1"><span className="amount">{money(statement.total_paid)}</span></div>
              </div>
              <div className="p-3 rounded-xl bg-slate-50">
                <div className="text-slate-400">{lang === 'ar' ? 'الرصيد المستحق' : 'Balance Due'}</div>
                <div className={`font-extrabold text-sm mt-1 ${statement.balance_due > 0 ? 'text-rose-600' : 'text-emerald-700'}`}>{money(statement.balance_due)}</div>
              </div>
            </div>
            {(Number(statement.opening_balance) > 0 || Math.abs(Number(statement.other_adjustments) || 0) > 0.004) && (
              <div role="note" aria-label={lang === 'ar' ? 'تفصيل الرصيد' : 'Balance breakdown'} className="mt-2 p-3 rounded-xl bg-slate-50 text-[11px] text-slate-600 space-y-1">
                {Number(statement.opening_balance) > 0 && (
                  <div className="flex flex-wrap justify-between gap-2">
                    <span>{lang === 'ar' ? 'رصيد افتتاحي (قبل بداية الدفاتر)' : 'Opening balance (before the books start)'}</span>
                    <span className="font-bold">{money(statement.opening_balance)}</span>
                  </div>
                )}
                {Math.abs(Number(statement.other_adjustments) || 0) > 0.004 && (
                  <div className="flex flex-wrap justify-between gap-2">
                    <span>{lang === 'ar' ? 'رصيد مرحّل على حساب المورد (مش شراء ولا دفع)' : 'Balance carried on the supplier account (not a purchase or a payment)'}</span>
                    <span className="font-bold">{money(statement.other_adjustments)}</span>
                  </div>
                )}
                <div className="text-slate-400">
                  {lang === 'ar' ? 'المستحق = افتتاحي + مشتريات مستلمة − مدفوعات + رصيد مرحّل على الحساب' : 'Due = opening + received purchases - payments + balance carried on the account'}
                </div>
              </div>
            )}
            {statement.credit_available > 0 && (
              <div className="mt-2 p-3 rounded-xl bg-emerald-50 text-emerald-800 text-xs font-bold">
                {lang === 'ar' ? 'رصيد دائن لدى المورد (يُخصم من الفاتورة القادمة)' : 'Credit with this supplier (used on the next receipt)'}: {money(statement.credit_available)}
              </div>
            )}
            <h4 className="font-bold text-xs mt-4 mb-2">{lang === 'ar' ? 'أوامر الشراء' : 'Purchase Orders'} ({formatNum(statement.purchase_orders.length, lang)})</h4>
            <div className="space-y-1.5">
              {statement.purchase_orders.map((p: any) => (
                <div key={p.id} className="flex flex-wrap justify-between items-center gap-2 p-2.5 rounded-xl bg-slate-50 text-xs">
                  <span className="font-mono font-bold text-teal-700">{p.po_number}</span>
                  <span className="text-slate-500">{formatDate(p.order_date, lang)}</span>
                  <span className="uppercase font-bold text-[11px]">{lang === 'ar' ? (PO_STATUS_AR[p.status] || p.status) : p.status}</span>
                  <span className="font-bold">{money(p.total_with_tax ?? p.total_amount)}</span>
                  <span className="text-slate-500">{lang === 'ar' ? 'مدفوع' : 'Paid'}: {money(p.paid_amount)}</span>
                </div>
              ))}
              {statement.purchase_orders.length === 0 && (
                <div className="text-xs text-slate-400">{lang === 'ar' ? 'لا توجد أوامر شراء' : 'No purchase orders'}</div>
              )}
            </div>
            <h4 className="font-bold text-xs mt-4 mb-2">{lang === 'ar' ? 'المدفوعات' : 'Payments'} ({formatNum(statement.payments.length, lang)})</h4>
            <div className="space-y-1.5">
              {statement.payments.map((p: any) => (
                <div key={p.id} className="flex flex-wrap justify-between items-center gap-2 p-2.5 rounded-xl bg-slate-50 text-xs">
                  <span className="text-slate-500">{p.paid_at ? formatDate(p.paid_at, lang) : ''}</span>
                  <span>{PAY_METHOD_LABEL[p.payment_method] ? PAY_METHOD_LABEL[p.payment_method][lang === 'ar' ? 1 : 0] : p.payment_method}</span>
                  <span className="font-mono">{p.reference_no}</span>
                  <span className="font-bold text-emerald-700">{money(p.amount)}</span>
                </div>
              ))}
              {statement.payments.length === 0 && (
                <div className="text-xs text-slate-400">{lang === 'ar' ? 'لا توجد مدفوعات' : 'No payments yet'}</div>
              )}
            </div>
            {canManage && (
              <>
                <h4 className="font-bold text-xs mt-4 mb-2">{lang === 'ar' ? 'مرتجع للمورد (إشعار دائن)' : 'Return to Supplier (Credit Note)'}</h4>
                {statement.batches && statement.batches.length > 0 ? (
                  <form onSubmit={handleReturn} className="grid grid-cols-12 gap-2 text-xs">
                    <select aria-label={lang === 'ar' ? 'التشغيلة' : 'Batch'} required value={returnForm.batch_id} onChange={(e) => setReturnForm({ ...returnForm, batch_id: e.target.value })} className="col-span-12 sm:col-span-5 px-2.5 py-2 rounded-xl border border-slate-200 bg-white">
                      <option value="">{lang === 'ar' ? '-- اختر التشغيلة --' : '-- Select batch --'}</option>
                      {statement.batches.map((b: any) => (
                        <option key={b.batch_id} value={b.batch_id}>
                          {pick(b.medicine_name_en, b.medicine_name_ar)} • {b.batch_number} •{' '}
                          {Number(b.quantity) > 0 ? `${formatNum(b.quantity, lang)} ${pick('boxes', 'علب')}` : ''}
                          {Number(b.quantity) > 0 && Number(b.loose_units) > 0 ? ' + ' : ''}
                          {Number(b.loose_units) > 0 ? `${formatNum(b.loose_units, lang)} ${pick('tablets', 'أقراص')}` : ''}
                        </option>
                      ))}
                    </select>
                    <input aria-label={lang === 'ar' ? 'الكمية' : 'Quantity'} type="text" inputMode="numeric" required value={returnForm.quantity} onChange={(e) => setReturnForm({ ...returnForm, quantity: e.target.value })} className="col-span-3 sm:col-span-2 px-2.5 py-2 rounded-xl border border-slate-200" />
                    <select aria-label={lang === 'ar' ? 'الوحدة' : 'Unit'} value={returnForm.unit} onChange={(e) => setReturnForm({ ...returnForm, unit: e.target.value === 'tablet' ? 'tablet' : 'box' })} className="col-span-3 sm:col-span-2 px-2.5 py-2 rounded-xl border border-slate-200 bg-white">
                      <option value="box">{pick('boxes', 'علب')}</option>
                      <option value="tablet">{pick('tablets', 'أقراص')}</option>
                    </select>
                    <input aria-label={lang === 'ar' ? 'السبب' : 'Reason'} required placeholder={lang === 'ar' ? 'السبب' : 'Reason'} value={returnForm.reason} onChange={(e) => setReturnForm({ ...returnForm, reason: e.target.value })} className="col-span-6 sm:col-span-2 px-2.5 py-2 rounded-xl border border-slate-200" />
                    <button type="submit" disabled={!!idemRefusal} className="col-span-12 sm:col-span-2 px-3 py-2 rounded-xl bg-rose-600 text-white font-bold cursor-pointer disabled:opacity-50">{lang === 'ar' ? 'مرتجع' : 'Return'}</button>
                  </form>
                ) : (
                  <div className="text-xs text-slate-400">{lang === 'ar' ? 'لا توجد تشغيلات متاحة للإرجاع' : 'No returnable stock from this supplier'}</div>
                )}
                {statement.credit_notes && statement.credit_notes.length > 0 && (
                  <div className="space-y-1.5 mt-3">
                    {statement.credit_notes.map((n: any) => (
                      <div key={n.id} className="flex flex-wrap justify-between items-center gap-2 p-2.5 rounded-xl bg-rose-50/60 text-xs">
                        <span className="font-mono font-bold text-rose-700">{n.credit_number}</span>
                        <span className="font-semibold">
                          {pick(n.medicine_name_en, n.medicine_name_ar)} × {formatNum(n.quantity, lang)}{' '}
                          {n.unit === 'tablet' ? pick('tablets', 'أقراص') : pick('boxes', 'علب')}
                        </span>
                        <span className="text-slate-500">{n.reason}</span>
                        <span className="font-bold">{money(n.amount)}</span>
                      </div>
                    ))}
                  </div>
                )}
              </>
            )}
            {statement.price_history && statement.price_history.length > 0 && (
              <>
                <h4 className="font-bold text-xs mt-4 mb-2">{lang === 'ar' ? 'سجل أسعار الشراء' : 'Purchase Price History'}</h4>
                <div className="space-y-1.5">
                  {statement.price_history.map((h: any, i: number) => (
                    <div key={i} className="flex flex-wrap justify-between items-center gap-2 p-2.5 rounded-xl bg-slate-50 text-xs">
                      <span className="font-semibold">{pick(h.medicine_name_en, h.medicine_name_ar)}</span>
                      <span className="font-mono text-teal-700">{h.po_number}</span>
                      <span className="text-slate-500">{formatDate(h.order_date, lang)}</span>
                      <span className="font-bold">{money(h.unit_cost)}</span>
                    </div>
                  ))}
                </div>
              </>
            )}
          </DialogBox>
        </div>
      )}
    </div>
  );
};

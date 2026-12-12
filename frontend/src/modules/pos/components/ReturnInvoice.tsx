import React, { useEffect, useRef, useState } from 'react';
import { Search, Trash2 } from 'lucide-react';
import { apiRequest, newIdempotencyKey } from '@/shared/api/api';
import { IdempotencyBanner, refusalOf, IdempotencyRefusalKind } from '@/shared/ui/IdempotencyBanner';
import { tabsPerBox } from '@/modules/pos/lib/posMath';
import { useApp } from '@/shared/state/AppContext';
import { formatDate } from '@/shared/i18n/i18n';
import { digitsToAscii, parseMoney } from '@/shared/lib/countInput';
import { MedicineItem } from '@/shared/types';
import { hasAnyRole } from '@/shared/lib/roles';
import { DateField } from '@/shared/ui/DateField';

// Return invoice: the customer brings back any items, no old invoice needed.
type Line = {
  med: MedicineItem;
  unit: 'box' | 'strip' | 'tablet';
  qty: number;
  price: string;
  /** True only when the pharmacist typed a price. An untouched line carries no price to the server, which derives
   *  the exact one: a per-tablet price cannot be a guess the screen rounds to the piaster. */
  priceEdited: boolean;
  batchId: string; // batch id, or 'new'
  batchNumber: string;
  expiry: string;
};

const METHODS: { id: string; en: string; ar: string }[] = [
  { id: 'cash', en: 'Cash', ar: 'كاش' },
  { id: 'card', en: 'Visa', ar: 'فيزا' },
  { id: 'instapay', en: 'InstaPay', ar: 'انستاباي' },
  { id: 'wallet', en: 'Wallet', ar: 'محفظة' },
];

/** First thing wrong with the return lines, or null. Checked before the request so the cashier gets a clear message. */
export function lineProblem(lines: { price: string; batchId: string; batchNumber: string; expiry: string }[]): { ar: string; en: string } | null {
  for (const l of lines) {
    const price = parseMoney(l.price);
    if (price === null || price < 0) return { ar: 'السعر لازم يكون رقم صحيح من صفر أو أكتر', en: 'Price must be a number, zero or more' };
    if (l.batchId === 'new' && (!l.batchNumber.trim() || !l.expiry)) return { ar: 'الباتش الجديد محتاج رقم باتش وتاريخ صلاحية', en: 'A new batch needs a batch number and an expiry date' };
  }
  return null;
}

export const ReturnInvoice: React.FC<{ branchId: number; onDone?: (ret?: any) => void }> = ({ branchId, onDone }) => {
  const { lang, notify, money, user } = useApp();
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);
  const canPrice = !!user && hasAnyRole(user.role, ['admin', 'shift_manager', 'pharmacist']);

  const [query, setQuery] = useState('');
  const [found, setFound] = useState<MedicineItem[]>([]);
  const [lines, setLines] = useState<Line[]>([]);
  const [method, setMethod] = useState('cash');
  const [reason, setReason] = useState('');
  // Who is bringing the goods back. Optional (a walk-in still gets cash), but a named customer's unpaid balance is
  // settled before any cash leaves the drawer (#1711): the screen shows that split before the money moves.
  const [customers, setCustomers] = useState<any[]>([]);
  const [customerId, setCustomerId] = useState<number | ''>('');
  const [custQuery, setCustQuery] = useState('');
  const [custOpen, setCustOpen] = useState(false);
  // Stable key for the composed return: a retry after a dropped
  // connection replays it so the backend dedupes the double submit.
  const idemKeyRef = useRef(newIdempotencyKey());
  const [busy, setBusy] = useState(false);
  // An idempotency refusal on this return: the first call is still running, its key already belongs to a recorded
  // return, or nobody knows whether it was saved. Said beside the button, and the button waits.
  const [refusal, setRefusal] = useState<{ kind: IdempotencyRefusalKind; message: string } | null>(null);

  // a changed form is a different return, so the refusal that answered the old one is answered by this attempt
  useEffect(() => { setRefusal(null); }, [lines, method, reason]);

  useEffect(() => {
    let stale = false;
    apiRequest<any[]>('/api/customers?limit=1000')
      .then((rows) => { if (!stale) setCustomers(Array.isArray(rows) ? rows : []); })
      .catch(() => { if (!stale) setCustomers([]); });
    return () => { stale = true; };
  }, []);

  useEffect(() => {
    if (query.trim().length < 2) { setFound([]); return; }
    let stale = false; // a slower answer for an older query must not replace the newer one
    const t = setTimeout(() => {
      apiRequest(`/api/medicines?branch_id=${branchId}&search=${encodeURIComponent(query.trim())}`)
        .then((rows: MedicineItem[]) => { if (!stale) setFound(rows.slice(0, 8)); })
        .catch(() => { if (!stale) setFound([]); });
    }, 250);
    return () => { stale = true; clearTimeout(t); };
  }, [query, branchId]);

  /** The refund price per unit the server derives for a line that carries none: the box price, or the box price's
   *  exact share of one tablet. Kept unrounded, because the server multiplies the exact decimal by the quantity and
   *  rounds the line: 30 tablets of a 25.00 box refund 25.00, where a screen that rounded the tablet to 0.83 first
   *  refunded 24.90 - a little less on every box, for as long as nobody noticed. */
  // a strip is a real unit on this screen too: a customer who brings back two strips of a box should not have to
  // count the tablets for the pharmacist. Kept unrounded like the tablet price, so the line multiplies out.
  const stripsOf = (m: MedicineItem) => Math.max(1, m.strips_per_box || 1);
  const soldByStrip = (m: MedicineItem) => stripsOf(m) > 1;  // one strip per box is the box: the server refuses it
  const priceFor = (m: MedicineItem, unit: string) =>
    unit === 'tablet' ? m.selling_price / tabsPerBox(m) : unit === 'strip' ? m.selling_price / stripsOf(m) : m.selling_price;
  const priceText = (m: MedicineItem, unit: string) => String(Math.round(priceFor(m, unit) * 10000) / 10000);
  const lineTotal = (l: Line) =>
    Math.round(l.qty * (l.priceEdited ? (parseMoney(l.price) ?? 0) : priceFor(l.med, l.unit)) * 100) / 100;
  const batchesOf = (m: MedicineItem) =>
    (m.batches || []).filter((b) => b.branch_id === branchId && b.status === 'active' && b.days_left > 0);

  const addMed = (m: MedicineItem) => {
    const bs = batchesOf(m);
    // newest expiry first is the usual batch a returned box came from
    const pick = [...bs].sort((a, b) => (a.expiry_date < b.expiry_date ? 1 : -1))[0];
    setLines((ls) => [
      ...ls,
      { med: m, unit: 'box', qty: 1, price: String(m.selling_price), priceEdited: false, batchId: pick ? String(pick.id) : 'new', batchNumber: '', expiry: '' },
    ]);
    setQuery('');
    setFound([]);
  };

  const change = (i: number, patch: Partial<Line>) => setLines((ls) => ls.map((l, k) => (k === i ? { ...l, ...patch } : l)));
  const total = lines.reduce((s, l) => s + lineTotal(l), 0);

  const picked = customers.find((c) => c.id === customerId);
  const custDebt = Math.max(0, Number(picked?.debt_balance || 0));
  // the same rule the server applies: the balance is settled first, never more than it and never more than the return
  const settled = picked ? Math.round(Math.min(total, custDebt) * 100) / 100 : 0;
  const cashOut = Math.round((total - settled) * 100) / 100;
  const custMatches = (() => {
    const q = custQuery.trim().toLowerCase();
    if (!q) return [];
    return customers.filter((c) => {
      const hay = `${c.code || ''} ${c.name_en || ''} ${c.name_ar || ''} ${c.phone || ''}`.toLowerCase();
      return hay.includes(q) || String(c.phone || '').replace(/\D/g, '').includes(q.replace(/\D/g, ''));
    }).slice(0, 8);
  })();
  const pickCustomer = (c: any) => { setCustomerId(c.id); setCustQuery(''); setCustOpen(false); };
  const clearCustomer = () => { setCustomerId(''); setCustQuery(''); };

  const submit = async () => {
    if (!lines.length) { notify(L('ضيف صنف للمرتجع', 'Add an item to return'), 'error'); return; }
    const problem = lineProblem(lines);
    if (problem) { notify(L(problem.ar, problem.en), 'error'); return; }
    setBusy(true);
    try {
      const items = lines.map((l) => ({
        medicine_id: l.med.id,
        quantity: l.qty,
        unit: l.unit,
        // only a price the pharmacist actually set: the server's own default is the exact one
        ...(l.priceEdited ? { unit_price: parseMoney(l.price) ?? 0 } : {}),
        ...(l.batchId === 'new' ? { batch_number: l.batchNumber, expiry_date: l.expiry || undefined } : { batch_id: Number(l.batchId) }),
      }));
      const res = await apiRequest('/api/returns', {
        method: 'POST',
        headers: { 'Idempotency-Key': idemKeyRef.current },
        body: JSON.stringify({ branch_id: branchId, ...(customerId ? { customer_id: customerId } : {}), items, refund_method: method, reason }),
      });
      idemKeyRef.current = newIdempotencyKey();
      if (res?.pending) {
        // above the owner's approval limit: the return waits for the owner, so nothing was refunded yet
        notify(L(`المرتجع فوق حد الموافقة (${money(res.total)} كاش من الدرج). اتبعت للمالك للموافقة، ومفيش كاش خرج لسه.`,
                 `Return of ${money(res.total)} out of the drawer is above the owner's limit. It was sent to the owner for approval and no cash has gone back yet.`), 'success');
        setLines([]);
        setReason('');
        clearCustomer();
        onDone && onDone(res);
        return;
      }
      const settledBack = Number(res.debt_part || 0);
      const cashBack = Math.round((Number(res.refund_amount || 0) - settledBack) * 100) / 100;
      notify(settledBack > 0
        ? L(`تم المرتجع ${res.return_number} - ${money(settledBack)} اتخصمت من مديونية العميل و${money(cashBack)} كاش`,
            `Return ${res.return_number} saved - ${money(settledBack)} settled against the customer's balance and ${money(cashBack)} in cash`)
        : L(`تم المرتجع ${res.return_number} - رجّع ${money(res.refund_amount)}`, `Return ${res.return_number} saved - refund ${money(res.refund_amount)}`), 'success');
      setLines([]);
      setReason('');
      clearCustomer();
      onDone && onDone(res);
    } catch (err: any) {
      notify(err.message, 'error');
      const r = refusalOf(err);
      if (r) setRefusal({ kind: r.kind, message: r.message });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3">
      <div className="bg-white rounded-2xl border border-slate-200 p-4">
        <div className="flex items-center justify-between mb-2">
          <h3 className="font-bold text-slate-900">{L('فاتورة مرتجع', 'Return invoice')}</h3>
          <span className="text-xs text-slate-500">{L('ضيف أي صنف الزبون رجّعه، مش لازم فاتورة قديمة.', 'Add any item the customer brings back. No old invoice needed.')}</span>
        </div>
        <div className="mb-2 relative">
          <input
            value={picked ? `${picked.code || ''} • ${picked.name_en || picked.name_ar}` : custQuery}
            onFocus={(e) => { setCustOpen(true); if (picked) e.target.select(); }}
            onBlur={() => setTimeout(() => setCustOpen(false), 150)}
            onChange={(e) => { if (customerId) setCustomerId(''); setCustQuery(e.target.value); setCustOpen(true); }}
            placeholder={L('العميل اللي بيرجّع (اختياري): رقم / اسم / تليفون', 'Who is returning it (optional): no. / name / phone')}
            aria-label={L('العميل', 'Customer')}
            className="w-full sm:w-80 px-3 py-2 rounded-xl border border-slate-300 text-sm"
          />
          {picked && (
            <button onClick={clearCustomer} className="absolute end-2 top-1.5 text-slate-400 hover:text-rose-600 cursor-pointer text-xs">
              {L('مسح', 'Clear')}
            </button>
          )}
          {custOpen && !picked && custQuery.trim() !== '' && (
            <div className="absolute z-30 mt-1 w-80 max-h-64 overflow-y-auto bg-white rounded-xl border border-slate-200 shadow-xl">
              {custMatches.length === 0 && (
                <div className="px-3 py-2 text-slate-400 text-xs">{L('لا يوجد عميل بالبيانات دي (هيتسجل كزبون نقدي)', 'No match (kept as a walk-in)')}</div>
              )}
              {custMatches.map((c) => (
                <button
                  key={c.id}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => pickCustomer(c)}
                  className="w-full text-start px-3 py-1.5 flex items-center gap-2 hover:bg-slate-50 cursor-pointer"
                >
                  <span className="px-1.5 py-0.5 rounded bg-teal-50 text-teal-700 font-bold text-xs">{c.code}</span>
                  <span className="flex-1 truncate font-semibold text-slate-800 text-xs">{c.name_en || c.name_ar}</span>
                  <span className="text-slate-400 text-xs" dir="ltr">{c.phone}</span>
                  {Number(c.debt_balance || 0) > 0 && (
                    <span className="text-amber-700 text-xs font-bold whitespace-nowrap">{L('عليه', 'owes')} {money(Number(c.debt_balance))}</span>
                  )}
                </button>
              ))}
            </div>
          )}
          {picked && (
            <div className="mt-1 text-xs text-slate-600" data-testid="return-customer-balance">
              {L('مديونية العميل:', "Customer's balance:")} <bdi dir="ltr">{money(custDebt)}</bdi>
            </div>
          )}
        </div>
        <div className="relative">
          <Search className="w-4 h-4 text-slate-400 absolute top-3 start-3" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={L('ابحث بالاسم أو الباركود', 'Search by name or barcode')}
            className="w-full border border-slate-300 rounded-xl ps-9 pe-3 py-2.5 text-sm"
          />
          {found.length > 0 && (
            <div className="absolute z-20 mt-1 w-full bg-white border border-slate-200 rounded-xl shadow-lg overflow-hidden">
              {found.map((m) => (
                <button key={m.id} onClick={() => addMed(m)} className="w-full text-start px-3 py-2 hover:bg-teal-50 flex justify-between text-sm cursor-pointer">
                  <span>{lang === 'ar' ? m.name_ar || m.name_en : m.name_en}<span className="text-slate-400 text-xs"> {m.strength} {m.dosage_form}</span></span>
                  <span className="font-semibold text-teal-700">{money(m.selling_price)}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      </div>

      <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-xs text-slate-500">
            <tr>
              <th className="px-3 py-2 text-start">{L('الصنف', 'Item')}</th>
              <th className="px-3 py-2 text-start">{L('الوحدة', 'Unit')}</th>
              <th className="px-3 py-2 text-start">{L('الكمية', 'Qty')}</th>
              <th className="px-3 py-2 text-start">{L('سعر الاسترداد', 'Refund price')}</th>
              <th className="px-3 py-2 text-start">{L('الباتش / الصلاحية', 'Batch / Expiry')}</th>
              <th className="px-3 py-2 text-end">{L('الإجمالي', 'Total')}</th>
              <th className="px-3 py-2" />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {lines.length === 0 && (
              <tr><td colSpan={7} className="px-3 py-10 text-center text-slate-400">{L('ابحث عن الصنف وضيفه', 'Search for the item and add it')}</td></tr>
            )}
            {lines.map((l, i) => (
              <tr key={i}>
                <td className="px-3 py-2 font-semibold">{lang === 'ar' ? l.med.name_ar || l.med.name_en : l.med.name_en}</td>
                <td className="px-3 py-2">
                  <select
                    value={l.unit}
                    onChange={(e) => {
                      const unit = e.target.value as 'box' | 'strip' | 'tablet';
                      change(i, { unit, price: priceText(l.med, unit), priceEdited: false });
                    }}
                    className="border border-slate-300 rounded-lg px-2 py-1 text-xs"
                  >
                    <option value="box">{L('علبة', 'Box')}</option>
                    {soldByStrip(l.med) && <option value="strip">{L('شريط', 'Strip')}</option>}
                    <option value="tablet">{L('قرص', 'Tablet')}</option>
                  </select>
                </td>
                <td className="px-3 py-2">
                  <input type="text" inputMode="numeric" dir="ltr" value={l.qty} onChange={(e) => {
                    // text so an Arabic keyboard works (٣)
                    const raw = digitsToAscii(e.target.value).replace(/[^0-9]/g, '');
                    if (raw !== '') change(i, { qty: Math.max(1, Math.floor(Number(raw) || 1)) });
                  }} className="w-16 border border-slate-300 rounded-lg px-2 py-1 text-center" />
                </td>
                <td className="px-3 py-2">
                  <input
                    type="text" inputMode="decimal" dir="ltr" value={l.price} disabled={!canPrice}
                    title={canPrice ? '' : L('تعديل السعر للصيدلي أو المدير بس', 'Only the pharmacist or owner can change the price')}
                    onChange={(e) => change(i, { price: e.target.value, priceEdited: true })}
                    className="w-24 border border-slate-300 rounded-lg px-2 py-1 disabled:bg-slate-100 disabled:text-slate-500"
                  />
                </td>
                <td className="px-3 py-2">
                  <select value={l.batchId} onChange={(e) => change(i, { batchId: e.target.value })} className="border border-slate-300 rounded-lg px-2 py-1 text-xs max-w-[180px]">
                    {batchesOf(l.med).map((b) => (
                      <option key={b.id} value={b.id}>{b.batch_number} - {formatDate(b.expiry_date, lang)}</option>
                    ))}
                    <option value="new">{L('باتش جديد...', 'New batch...')}</option>
                  </select>
                  {l.batchId === 'new' && (
                    <div className="flex gap-1 mt-1">
                      <input value={l.batchNumber} onChange={(e) => change(i, { batchNumber: e.target.value })} placeholder={L('رقم الباتش', 'Batch no.')} className="w-24 border border-slate-300 rounded-lg px-2 py-1 text-xs" />
                      <DateField value={l.expiry} onChange={(v) => change(i, { expiry: v })} className="border border-slate-300 rounded-lg px-2 py-1 text-xs" />
                    </div>
                  )}
                </td>
                <td className="px-3 py-2 text-end font-bold">{money(lineTotal(l))}</td>
                <td className="px-3 py-2 text-end">
                  <button onClick={() => setLines(lines.filter((_, k) => k !== i))} className="p-1.5 rounded-lg hover:bg-rose-50 text-rose-600 cursor-pointer"><Trash2 className="w-4 h-4" /></button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="bg-white rounded-2xl border border-slate-200 p-4 flex flex-wrap items-end justify-between gap-4">
        <div className="space-y-2">
          <div className="text-xs font-semibold text-slate-500">{L('طريقة رد الفلوس', 'Refund method')}</div>
          <div className="inline-flex rounded-xl bg-slate-100 p-1">
            {METHODS.map((m) => (
              <button key={m.id} onClick={() => setMethod(m.id)} className={`px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${method === m.id ? 'bg-white text-teal-700 shadow-sm' : 'text-slate-600'}`}>
                {lang === 'ar' ? m.ar : m.en}
              </button>
            ))}
          </div>
          <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder={L('سبب المرتجع (اختياري)', 'Reason (optional)')} className="block w-72 border border-slate-300 rounded-xl px-3 py-2 text-sm" />
        </div>
        <div className="text-end">
          <div className="text-xs text-slate-500">{L('المرتجع قبل الضريبة', 'Refund before VAT')}</div>
          <div className="text-2xl font-extrabold text-slate-900">{money(total)}</div>
          {picked && (
            <div className="mt-1 text-xs text-slate-600" data-testid="return-settlement">
              {settled > 0 && (
                <div>{L('يتخصم من مديونية العميل', 'Settles the balance')}: <bdi dir="ltr">{money(settled)}</bdi></div>
              )}
              <div>{L('كاش من الدرج', 'Out of the drawer')}: <bdi dir="ltr">{money(cashOut)}</bdi></div>
            </div>
          )}
          {refusal && (
            <div className="mt-2">
              <IdempotencyBanner kind={refusal.kind} message={refusal.message} disableSubmit={refusal.kind === 'in-progress'} />
            </div>
          )}
          <button onClick={submit} disabled={busy || !lines.length || !!refusal} className="mt-2 px-5 py-2.5 rounded-xl text-sm font-semibold bg-rose-600 text-white hover:bg-rose-700 disabled:opacity-50 cursor-pointer">
            {L('تأكيد المرتجع', 'Confirm return')}
          </button>
        </div>
      </div>
    </div>
  );
};

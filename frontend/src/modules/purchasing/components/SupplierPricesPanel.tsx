import React, { useEffect, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { parseCount, parseMoney } from '@/shared/lib/countInput';
import { formatNum } from '@/shared/i18n/i18n';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { LoadError } from '@/shared/ui/LoadError';
import { SkeletonList } from '@/shared/ui/Skeleton';
import type { MedicineItem } from '@/shared/types';

export interface PriceRow {
  supplier_id: number; supplier_name_en: string; supplier_name_ar: string; medicine_id: number; medicine_name_en: string; medicine_name_ar: string;
  unit_price: number; lead_days: number; min_order_qty: number; updated_at: string | null;
  /** The pack the box price is for, and the same money per tablet: the only basis two pack sizes compare on. */
  tablets_per_box?: number | null; unit_price_per_tablet?: number | null;
}

/** A per-tablet price keeps its third and fourth digit: 1.067 is not 1.07, and that gap is the whole point. */
const perTablet = (v: number | null | undefined, lang: string): string =>
  v == null ? '' : Number(v).toLocaleString(lang === 'ar' ? 'ar-EG' : 'en-US', { minimumFractionDigits: 3, maximumFractionDigits: 4 });

/** Per supplier price list: what each supplier charges, how fast they deliver and their minimum order. */
export const SupplierPricesPanel: React.FC<{ suppliers: { id: number; name_en: string; name_ar: string; is_active?: boolean }[]; medicines: MedicineItem[] }> = ({ suppliers, medicines }) => {
  const { pick, money, notify, lang } = useApp();
  const guard = useSubmitGuard();
  const active = suppliers.filter((s) => s.is_active !== false);
  const [sid, setSid] = useState(0);
  const supplierId = active.some((s) => s.id === sid) ? sid : active[0]?.id ?? 0;
  const [rows, setRows] = useState<PriceRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState(false);
  const [tick, setTick] = useState(0);
  const [form, setForm] = useState({ medicine_id: '', unit_price: '', lead_days: '0', min_order_qty: '1' });

  useEffect(() => {
    if (!supplierId) return;
    let alive = true;
    setLoading(true); setErr(false);
    apiRequest<PriceRow[]>(`/api/suppliers/${supplierId}/prices`)
      .then((r) => { if (alive) { setRows(r); setLoading(false); } })
      .catch(() => { if (alive) { setErr(true); setLoading(false); } });
    return () => { alive = false; };
  }, [supplierId, tick]);

  const save = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      const price = parseMoney(form.unit_price);
      if (!form.medicine_id) { notify(pick('Choose a medicine.', 'اختار الدواء.'), 'error'); return; }
      if (price === null || !(price > 0)) { notify(pick('The price must be above zero.', 'السعر لازم يكون أكبر من صفر.'), 'error'); return; }
      const leadP = parseCount(form.lead_days, 365);
      if (!('value' in leadP)) { notify(pick('Delivery days must be a whole number from 0 to 365.', 'أيام التوصيل لازم تكون رقم صحيح من 0 لـ 365.'), 'error'); return; }
      const lead = leadP.value;
      const minqP = parseCount(form.min_order_qty);
      if (!('value' in minqP) || minqP.value < 1) { notify(pick('The minimum order must be at least 1.', 'أقل كمية للطلب لازم تكون 1 على الأقل.'), 'error'); return; }
      const minq = minqP.value;
      try {
        await apiRequest(`/api/suppliers/${supplierId}/prices`, { method: 'PUT', body: JSON.stringify({ prices: [{ medicine_id: Number(form.medicine_id), unit_price: price, lead_days: lead, min_order_qty: minq }] }) });
        notify(pick('Price saved', 'تم حفظ السعر'));
        setForm({ medicine_id: '', unit_price: '', lead_days: '0', min_order_qty: '1' });
        setTick((t) => t + 1);
      } catch (e2: any) { notify(e2.message, 'error'); }
    });
  };
  const remove = (r: PriceRow) => guard(async () => {
    if (!window.confirm(pick(`Remove the ${r.medicine_name_en} price for this supplier?`, `مسح سعر ${r.medicine_name_ar} لهذا المورد؟`))) return;
    try {
      await apiRequest(`/api/suppliers/${supplierId}/prices/${r.medicine_id}`, { method: 'DELETE' });
      notify(pick('Price removed', 'تم مسح السعر'));
      setTick((t) => t + 1);
    } catch (e2: any) { notify(e2.message, 'error'); }
  });
  const edit = (r: PriceRow) => setForm({ medicine_id: String(r.medicine_id), unit_price: String(r.unit_price), lead_days: String(r.lead_days), min_order_qty: String(r.min_order_qty) });

  const th = 'px-3 py-2.5 text-start text-xs font-bold text-slate-500 whitespace-nowrap';
  const td = 'px-3 py-2.5 text-xs';
  const inp = 'block w-full px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs';
  if (active.length === 0) return <p className="text-sm text-slate-500 p-6 text-center">{pick('Add a supplier first.', 'ضيف مورد الأول.')}</p>;
  return (
    <div className="space-y-3">
      <label className="block text-xs text-slate-600 max-w-xs">{pick('Supplier', 'المورد')}
        <select value={supplierId} onChange={(e) => setSid(Number(e.target.value))} className={inp}>{active.map((s) => <option key={s.id} value={s.id}>{pick(s.name_en, s.name_ar)}</option>)}</select>
      </label>
      <form onSubmit={save} className="bg-white rounded-2xl border border-slate-200 p-3 grid gap-2 md:grid-cols-5 items-end">
        <label className="text-xs text-slate-600 md:col-span-2">{pick('Medicine', 'الدواء')}
          <select value={form.medicine_id} onChange={(e) => setForm({ ...form, medicine_id: e.target.value })} className={inp}>
            <option value="">{pick('Choose...', 'اختار...')}</option>
            {medicines.map((m) => <option key={m.id} value={m.id}>{pick(m.name_en, m.name_ar)}</option>)}
          </select></label>
        <label className="text-xs text-slate-600">{pick('Unit price', 'سعر الوحدة')}
          <input type="text" inputMode="decimal" value={form.unit_price} onChange={(e) => setForm({ ...form, unit_price: e.target.value })} className={inp} /></label>
        <label className="text-xs text-slate-600">{pick('Delivery days', 'أيام التوصيل')}
          <input type="text" inputMode="numeric" value={form.lead_days} onChange={(e) => setForm({ ...form, lead_days: e.target.value })} className={inp} /></label>
        <label className="text-xs text-slate-600">{pick('Minimum order', 'أقل كمية')}
          <input type="text" inputMode="numeric" value={form.min_order_qty} onChange={(e) => setForm({ ...form, min_order_qty: e.target.value })} className={inp} /></label>
        <div className="md:col-span-5"><button type="submit" className="px-4 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer">{pick('Save price', 'حفظ السعر')}</button></div>
      </form>
      {err ? <LoadError onRetry={() => setTick((t) => t + 1)} /> : loading ? <SkeletonList rows={4} label={pick('Loading prices', 'جاري تحميل الأسعار')} /> : rows.length === 0 ? (
        <p className="text-sm text-slate-500 p-6 text-center">{pick('No prices for this supplier yet.', 'مفيش أسعار لهذا المورد لسه.')}</p>
      ) : (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
          <table className="w-full">
            <thead className="bg-slate-50"><tr>
              <th className={th}>{pick('Medicine', 'الدواء')}</th><th className={th}>{pick('Unit price', 'سعر الوحدة')}</th><th className={th}>{pick('Per tablet', 'سعر القرص')}</th><th className={th}>{pick('Delivery days', 'أيام التوصيل')}</th><th className={th}>{pick('Minimum order', 'أقل كمية')}</th><th className={th}></th>
            </tr></thead>
            <tbody className="divide-y divide-slate-100">
              {rows.map((r) => (
                <tr key={r.medicine_id}>
                  <td className={`${td} font-medium`}>{pick(r.medicine_name_en, r.medicine_name_ar)}</td>
                  <td className={`${td} tabular-nums`}>{money(r.unit_price)}</td>
                  <td className={`${td} tabular-nums text-slate-500`} title={r.tablets_per_box ? pick(`${r.tablets_per_box} tablets per box`, `${r.tablets_per_box} قرص في العلبة`) : undefined}>{perTablet(r.unit_price_per_tablet, lang)}</td>
                  <td className={`${td} tabular-nums`}>{formatNum(r.lead_days, lang)}</td>
                  <td className={`${td} tabular-nums`}>{formatNum(r.min_order_qty, lang)}</td>
                  <td className="px-3 py-2.5 whitespace-nowrap space-x-2 rtl:space-x-reverse">
                    <button type="button" onClick={() => edit(r)} className="px-3 py-1.5 rounded-lg border border-slate-200 text-xs font-bold cursor-pointer">{pick('Edit', 'تعديل')}</button>
                    <button type="button" onClick={() => remove(r)} className="px-3 py-1.5 rounded-lg border border-rose-200 text-rose-700 text-xs font-bold cursor-pointer">{pick('Remove', 'مسح')}</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};

/** Under a PO line: who quotes this medicine, cheapest first. "Use" copies that price to the line. */
export const QuoteHint: React.FC<{ medicineId: string; onUse: (price: number) => void }> = ({ medicineId, onUse }) => {
  const { pick, money, lang } = useApp();
  const [quotes, setQuotes] = useState<PriceRow[]>([]);
  useEffect(() => {
    setQuotes([]);
    if (!medicineId) return;
    let alive = true;
    apiRequest<{ quotes: PriceRow[] }>(`/api/purchases/price-compare?medicine_id=${medicineId}`).then((r) => { if (alive) setQuotes(r.quotes || []); }).catch(() => {});
    return () => { alive = false; };
  }, [medicineId]);
  if (quotes.length === 0) return null;
  return (
    <div className="col-span-12 flex flex-wrap gap-2 text-[11px] text-slate-600" aria-label={pick('Supplier quotes', 'عروض الموردين')}>
      {quotes.slice(0, 4).map((q, i) => (
        <button key={q.supplier_id} type="button" onClick={() => onUse(q.unit_price)} className={`px-2 py-1 rounded-lg border cursor-pointer ${i === 0 ? 'border-emerald-300 bg-emerald-50 text-emerald-800 font-bold' : 'border-slate-200 bg-white'}`}>
          {pick(q.supplier_name_en, q.supplier_name_ar)}: {money(q.unit_price)}
          {q.unit_price_per_tablet != null && <> · {perTablet(q.unit_price_per_tablet, lang)}/{pick('tablet', 'قرص')}</>}
          {' '}· {pick(`${q.lead_days}d`, `${q.lead_days} يوم`)}
        </button>
      ))}
    </div>
  );
};

import React, { useEffect, useState } from 'react';
import { apiRequest, fetchAllMedicines } from '@/shared/api/api';
import { formatDate, formatNum } from '@/shared/i18n/i18n';
import { useApp } from '@/shared/state/AppContext';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { MedicineItem } from '@/shared/types';
import { LoadError } from '@/shared/ui/LoadError';
import { SkeletonList } from '@/shared/ui/Skeleton';
import { EmptyState } from '@/shared/ui/EmptyState';
import { noData } from '@/shared/ui/emptyStateText';

interface Recall { id: number; medicine_id: number; medicine_name_en: string; medicine_name_ar: string; batch_number: string; reason: string; status: string; close_action: string | null; units_quarantined: number; units_held_now?: number | null; loose_quarantined?: number; loose_held_now?: number | null; created_at: string | null; closed_at: string | null }
interface Lookup { medicine_name_en: string; medicine_name_ar: string; recall: { id: number; status: string; reason: string; close_action?: string | null; units_held_now?: number | null; created_at: string | null } | null; batches: { batch_id: number; branch_name_en: string; branch_name_ar: string; quantity: number; loose_units: number; status: string }[] }
interface Qty { boxes: number; loose: number; tablets: number }
interface Detail extends Recall {
  batches: { batch_id: number; branch_name_en: string; branch_name_ar: string; quantity_at_recall: number; quantity_now: number; loose_at_recall?: number; loose_now?: number; batch_status: string }[];
  sold_from_lot: { sale_id: number; invoice_number: string; status: string; sold_at: string | null; quantity: number; unit: string; returned?: Qty; still_out?: Qty; customer_name?: string; customer_phone?: string }[];
  lot_totals?: { sold: Qty; returned: Qty; still_out: Qty; returned_without_invoice?: Qty };
  in_transit?: { to_branch_id: number; transfer_numbers: string[]; to_branch_name_en: string; to_branch_name_ar: string; boxes: number; loose: number; tablets: number }[];
  units_in_transit?: Qty;
  units_accounted_now?: Qty;
}

/** Lot recalls: stop selling a lot in every branch, see who bought it, then release or keep it quarantined. */
export const RecallsPage: React.FC = () => {
  const { pick, lang, notify, refreshGlobal } = useApp();
  const guard = useSubmitGuard();
  const [status, setStatus] = useState<'open' | 'closed'>('open');
  const [rows, setRows] = useState<Recall[]>([]);
  const [meds, setMeds] = useState<MedicineItem[]>([]);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState(false);
  const [tick, setTick] = useState(0);
  const [form, setForm] = useState({ medicine_id: '', batch_number: '', reason: '' });
  const [lk, setLk] = useState({ barcode: '', batch: '' });
  const [lkRes, setLkRes] = useState<Lookup | null>(null);

  useEffect(() => {
    let alive = true;
    setLoading(true); setErr(false);
    Promise.all([apiRequest<Recall[]>(`/api/recalls?status=${status}&limit=100`), meds.length ? Promise.resolve(meds) : fetchAllMedicines<MedicineItem>()])
      .then(([r, m]) => { if (alive) { setRows(r); setMeds(m); setLoading(false); } })
      .catch(() => { if (alive) { setErr(true); setLoading(false); } });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status, tick]);

  const open = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      if (!form.medicine_id || !form.batch_number.trim()) { notify(pick('Choose the medicine and type the lot number.', 'اختار الدواء واكتب رقم التشغيلة.'), 'error'); return; }
      if (!window.confirm(pick(`Recall lot ${form.batch_number.trim()}? It stops selling in every branch right away.`, `سحب التشغيلة \u2066${form.batch_number.trim()}\u2069؟ هتتوقف عن البيع في كل الفروع فورا.`))) return;
      try {
        const r = await apiRequest<Recall>('/api/recalls', { method: 'POST', body: JSON.stringify({ medicine_id: Number(form.medicine_id), batch_number: form.batch_number.trim(), reason: form.reason.trim() }) });
        notify(pick(`Recall opened, ${unitsText(r.units_quarantined, r.loose_quarantined || 0)} quarantined`,
                    `تم فتح السحب، \u2066${unitsText(r.units_quarantined, r.loose_quarantined || 0)}\u2069 في الحجر`));
        setForm({ medicine_id: '', batch_number: '', reason: '' }); setStatus('open'); setTick((t) => t + 1); refreshGlobal();
      } catch (e2: any) { notify(e2.message, 'error'); }
    });
  };
  const show = (r: Recall) => guard(async () => {
    try { setDetail(await apiRequest<Detail>(`/api/recalls/${r.id}`)); } catch (e2: any) { notify(e2.message, 'error'); }
  });
  const close = (r: Recall, action: 'release' | 'keep') => guard(async () => {
    const msg = action === 'release'
      ? pick('Release the quarantined units back to sale?', 'ترجيع الوحدات المحجوزة للبيع؟')
      : pick('Keep the units quarantined for return or disposal and close the recall?', 'إبقاء الوحدات في الحجر للإرجاع أو الإتلاف وإغلاق السحب؟');
    if (!window.confirm(msg)) return;
    try {
      await apiRequest(`/api/recalls/${r.id}/close`, { method: 'POST', body: JSON.stringify({ action }) });
      notify(pick('Recall closed', 'تم إغلاق السحب'));
      setDetail(null); setTick((t) => t + 1); refreshGlobal();
    } catch (e2: any) { notify(e2.message, 'error'); }
  });

  const badge = (r: Recall) => {
    const base = 'px-2 py-1 rounded-full text-[11px] font-bold whitespace-nowrap';
    if (r.status === 'open') return <span className={`${base} bg-rose-50 text-rose-700`}>{pick('Open', 'مفتوح')}</span>;
    return r.close_action === 'release'
      ? <span className={`${base} bg-emerald-50 text-emerald-700`}>{pick('Released to sale', 'رجعت للبيع')}</span>
      : <span className={`${base} bg-slate-100 text-slate-600`}>{pick('Kept quarantined', 'في الحجر')}</span>;
  };
  // a pharmacist holding a physical pack has its barcode and lot, not our ids: is that lot recalled?
  const lookup = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      if (!lk.barcode.trim() || !lk.batch.trim()) { notify(pick('Type the barcode and the lot number.', 'اكتب الباركود ورقم التشغيلة.'), 'error'); return; }
      try {
        setLkRes(await apiRequest<Lookup>(`/api/recalls/lookup?barcode=${encodeURIComponent(lk.barcode.trim())}&batch_number=${encodeURIComponent(lk.batch.trim())}`));
      } catch (e2: any) { setLkRes(null); notify(e2.message, 'error'); }
    });
  };
  const th = 'px-3 py-2.5 text-start text-xs font-bold text-slate-500 whitespace-nowrap';
  const td = 'px-3 py-2.5 text-xs';
  const inp = 'block w-full px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs';
  const day = (s: string | null) => formatDate(s, lang, true);
  // Whole units and loose tablets are counted apart, so a returned strip reads as 20 tablets, never as 20 boxes.
  const unitsText = (boxes: number, loose: number) =>
    loose > 0
      ? pick(`${formatNum(boxes, lang)} box + ${formatNum(loose, lang)} tablets`,
             `\u2066${formatNum(boxes, lang)}\u2069 علبة + \u2066${formatNum(loose, lang)}\u2069 قرص`)
      : formatNum(boxes, lang);
  const heldText = (r: Recall) => {
    const live = r.units_held_now != null;
    return unitsText(live ? r.units_held_now as number : r.units_quarantined,
                     (live ? r.loose_held_now : r.loose_quarantined) || 0);
  };

  // sale-item units arrive as raw English codes ("box" default); label them in the UI language
  const unitLabel = (u: string) => pick(({ box: 'box', strip: 'strip', tablet: 'tablet' } as Record<string, string>)[u] || u, ({ box: 'علبة', strip: 'شريط', tablet: 'قرص' } as Record<string, string>)[u] || u);
  const tab = (id: 'open' | 'closed', en: string, ar: string) => (
    <button type="button" role="tab" aria-selected={status === id} onClick={() => { setStatus(id); setDetail(null); }}
      className={`px-4 py-2 rounded-xl text-xs font-bold cursor-pointer ${status === id ? 'bg-teal-700 text-white' : 'bg-white border border-slate-200 text-slate-600'}`}>{pick(en, ar)}</button>
  );
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-extrabold text-slate-800">{pick('Lot recalls', 'سحب التشغيلات')}</h1>
      <form onSubmit={open} className="bg-white rounded-2xl border border-slate-200 p-3 grid gap-2 md:grid-cols-4 items-end">
        <label className="text-xs text-slate-600">{pick('Medicine', 'الدواء')}
          <select value={form.medicine_id} onChange={(e) => setForm({ ...form, medicine_id: e.target.value })} className={inp}>
            <option value="">{pick('Choose...', 'اختار...')}</option>
            {meds.map((m) => <option key={m.id} value={m.id}>{pick(m.name_en, m.name_ar)}</option>)}
          </select></label>
        <label className="text-xs text-slate-600">{pick('Lot number', 'رقم التشغيلة')}
          <input value={form.batch_number} maxLength={60} onChange={(e) => setForm({ ...form, batch_number: e.target.value })} className={inp} /></label>
        <label className="text-xs text-slate-600">{pick('Reason', 'السبب')}
          <input value={form.reason} maxLength={255} onChange={(e) => setForm({ ...form, reason: e.target.value })} className={inp} /></label>
        <button type="submit" className="px-4 py-2 rounded-xl bg-rose-700 text-white text-xs font-bold cursor-pointer">{pick('Recall this lot', 'سحب التشغيلة')}</button>
      </form>
      <form onSubmit={lookup} className="bg-white rounded-2xl border border-slate-200 p-3 grid gap-2 md:grid-cols-4 items-end">
        <label className="text-xs text-slate-600">{pick('Barcode', 'الباركود')}
          <input value={lk.barcode} maxLength={80} dir="ltr" onChange={(e) => setLk({ ...lk, barcode: e.target.value })} className={inp} /></label>
        <label className="text-xs text-slate-600">{pick('Lot', 'التشغيلة')}
          <input value={lk.batch} maxLength={80} onChange={(e) => setLk({ ...lk, batch: e.target.value })} className={inp} /></label>
        <button type="submit" className="px-4 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer">{pick('Check a pack', 'افحص عبوة')}</button>
        {lkRes && (
          <p className="text-xs md:col-span-4">
            <b>{pick(lkRes.medicine_name_en, lkRes.medicine_name_ar)}</b>
            {' - '}
            {/* three answers, not two: a recall closed with `keep` leaves its units in quarantine and unsellable, and
                "its recall is closed" over that stock is a false reassurance at the counter (#1798) */}
            {lkRes.recall
              ? lkRes.recall.status === 'open'
                ? <span className="font-bold text-rose-700">{pick(`Under an OPEN recall: ${lkRes.recall.reason}`, `تحت سحب مفتوح: \u2066${lkRes.recall.reason}\u2069`)}</span>
                : lkRes.recall.close_action === 'keep'
                  ? <span className="font-bold text-amber-700">{pick('Recall closed, units still held in quarantine', 'السحب مقفول والوحدات لسه في الحجر')}</span>
                  : <span className="text-slate-600">{pick('Recall closed, released back to sale.', 'السحب مقفول ورجعت للبيع.')}</span>
              : <span className="font-bold text-emerald-700">{pick('No recall on this lot.', 'لا يوجد سحب على التشغيلة دي.')}</span>}
            {' - '}
            {lkRes.batches.length
              ? pick(`${formatNum(lkRes.batches.length, lang)} batch(es) in your branch`, `في ${formatNum(lkRes.batches.length, lang)} تشغيلة في فرعك`)
              : pick('no stock of it in your branch', 'لا يوجد مخزون منها في فرعك')}
            {lkRes.recall && lkRes.recall.units_held_now != null && (
              <> {' - '}
                <b className="tabular-nums">{pick(`${formatNum(lkRes.recall.units_held_now, lang)} units still held`, `\u2066${formatNum(lkRes.recall.units_held_now, lang)}\u2069 وحدة لسه محجوزة`)}</b>
              </>
            )}
            {lkRes.recall && lkRes.batches.length > 0 && lkRes.batches.every((b: any) => b.status === 'recalled') && (
              <> {' '}<span className="text-amber-700">{pick('(held in quarantine)', '(في الحجر)')}</span></>
            )}
          </p>
        )}
      </form>
      <div role="tablist" className="flex gap-2">{tab('open', 'Open', 'مفتوحة')}{tab('closed', 'Closed', 'مغلقة')}</div>
      {err ? <LoadError onRetry={() => setTick((t) => t + 1)} /> : loading ? <SkeletonList rows={4} label={pick('Loading recalls', 'جاري تحميل السحوبات')} /> : rows.length === 0 ? (
        <EmptyState
          title={status === 'open'
            ? noData(lang, { ar: 'سحوبات مفتوحة', en: 'open recalls' })
            : noData(lang, { ar: 'سحوبات مغلقة', en: 'closed recalls' })}
          hint={lang === 'ar' ? 'السحب بيتفتح من الفورم فوق لما تشغيلة تطلع منها مشكلة.' : 'A recall starts from the form above when a lot turns out to be a problem.'}
          data-testid="recalls-empty"
        />
      ) : (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
          <table className="w-full">
            <thead className="bg-slate-50"><tr>
              <th className={th}>{pick('Medicine', 'الدواء')}</th><th className={th}>{pick('Lot', 'التشغيلة')}</th><th className={th}>{pick('Units held', 'وحدات محجوزة')}</th>
              <th className={th}>{pick('Reason', 'السبب')}</th><th className={th}>{pick('Status', 'الحالة')}</th><th className={th}>{pick('Opened', 'تاريخ الفتح')}</th><th className={th}></th>
            </tr></thead>
            <tbody className="divide-y divide-slate-100">
              {rows.map((r) => (
                <tr key={r.id}>
                  <td className={`${td} font-medium`}>{pick(r.medicine_name_en, r.medicine_name_ar)}</td>
                  <td className={`${td} font-mono`}><bdi dir="ltr">{r.batch_number}</bdi></td>
                  <td className={`${td} tabular-nums`}>{heldText(r)}</td>
                  <td className={td}>{r.reason}</td>
                  <td className={td}>{badge(r)}</td>
                  <td className={`${td} tabular-nums whitespace-nowrap`}>{day(r.created_at)}</td>
                  <td className="px-3 py-2.5"><button type="button" onClick={() => show(r)} className="px-3 py-1.5 rounded-lg border border-slate-200 text-xs font-bold cursor-pointer">{pick('Details', 'التفاصيل')}</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {detail && (
        <section aria-label={pick('Recall details', 'تفاصيل السحب')} className="bg-white rounded-2xl border border-slate-200 p-4 space-y-3">
          <h2 className="text-sm font-bold text-slate-800">{pick(detail.medicine_name_en, detail.medicine_name_ar)} · <bdi dir="ltr" className="font-mono">{detail.batch_number}</bdi> {badge(detail)}</h2>
          {detail.status === 'open' && detail.units_accounted_now && (
            <p className="text-xs font-semibold text-slate-700">
              {pick('On the shelf', 'على الرف')}: <b className="tabular-nums">{unitsText(detail.units_held_now || 0, detail.loose_held_now || 0)}</b>
              {(detail.units_in_transit?.tablets || 0) > 0 && (
                <>
                  {' + '}
                  {pick('in transit', 'في الطريق')}: <b className="tabular-nums text-sky-700">
                    {unitsText(detail.units_in_transit!.boxes, detail.units_in_transit!.loose)}
                  </b>
                  {detail.in_transit!.length === 1 ? ` (${pick('to', 'إلى')} ${pick(detail.in_transit![0].to_branch_name_en, detail.in_transit![0].to_branch_name_ar)})` : ''}
                </>
              )}
              {' = '}
              {pick('the lot is answerable for', 'اللوط مسؤول عن')}: <b className="tabular-nums">{unitsText(detail.units_accounted_now.boxes, detail.units_accounted_now.loose)}</b>
            </p>
          )}
          {detail.status === 'closed' && (
            <p className="text-xs text-slate-500">
              {detail.close_action === 'release' ? pick('Released back to sale', 'رجعت للبيع') : pick('Kept quarantined for return or disposal', 'اتحتفظ بيها في الحجر للإرجاع أو الإتلاف')}
              {detail.closed_at ? ` · ${pick('Closed', 'تاريخ الإغلاق')}: ${day(detail.closed_at)}` : ''}
            </p>
          )}
          <div>
            <h3 className="text-xs font-bold text-slate-500 mb-1">{pick('Stock by branch', 'المخزون في كل فرع')}</h3>
            <table className="w-full">
              <thead><tr><th className={th}>{pick('Branch', 'الفرع')}</th><th className={th}>{pick('At recall', 'وقت السحب')}</th><th className={th}>{pick('Now', 'دلوقتي')}</th></tr></thead>
              <tbody>
              {detail.batches.map((b) => (
                <tr key={b.batch_id}>
                  <td className={td}>{pick(b.branch_name_en, b.branch_name_ar)}</td>
                  <td className={`${td} tabular-nums`}>{unitsText(b.quantity_at_recall, b.loose_at_recall || 0)}</td>
                  <td className={`${td} tabular-nums`}>{unitsText(b.quantity_now, b.loose_now || 0)}</td>
                </tr>
              ))}
              </tbody>
            </table>
          </div>
          {(detail.in_transit?.length || 0) > 0 && (
            <div>
              {/* a unit shipped and not yet received is on no shelf, so it is not in the table above - and a sheet that
                  left it out read as "3 and complete" for a lot of 5 (#1796) */}
              <h3 className="text-xs font-bold text-slate-500 mb-1">{pick('In transit, not received yet', 'في الطريق، لسه مااتستلمتش')}</h3>
              <table className="w-full">
                <thead><tr><th className={th}>{pick('To branch', 'إلى فرع')}</th><th className={th}>{pick('Transfer', 'التحويل')}</th><th className={th}>{pick('Units on the way', 'وحدات في الطريق')}</th></tr></thead>
                <tbody>
                  {detail.in_transit!.map((t) => (
                    <tr key={t.to_branch_id}>
                      <td className={td}>{pick(t.to_branch_name_en, t.to_branch_name_ar)}</td>
                      <td className={`${td} font-mono`}><bdi dir="ltr">{t.transfer_numbers.join(', ')}</bdi></td>
                      <td className={`${td} tabular-nums`}>{unitsText(t.boxes, t.loose)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div>
            <h3 className="text-xs font-bold text-slate-500 mb-1">{pick('Sold from this lot', 'اتباع من التشغيلة دي')} ({formatNum(detail.sold_from_lot.length, lang)})</h3>
            {detail.lot_totals && (
              // a recall sheet is acted on by "still out": what was sold less what came back on the same invoice
              <p className="text-xs text-slate-700 mb-2 tabular-nums whitespace-nowrap">
                {pick('Sold', 'اتباع')}: <b>{unitsText(detail.lot_totals.sold.boxes, detail.lot_totals.sold.loose)}</b>
                {' · '}{pick('Returned', 'رجع')}: <b>{unitsText(detail.lot_totals.returned.boxes, detail.lot_totals.returned.loose)}</b>
                {' · '}{pick('Still out with customers', 'لسه مع العملاء')}: <b className="text-rose-700">{unitsText(detail.lot_totals.still_out.boxes, detail.lot_totals.still_out.loose)}</b>
                {/* a return that names no invoice is inside the header's "returned" but on no line below: naming it here
                    is what stops the two numbers on this screen reading as a contradiction (#1673) */}
                {detail.lot_totals.returned_without_invoice && (detail.lot_totals.returned_without_invoice.boxes || detail.lot_totals.returned_without_invoice.loose) ? (
                  <> {' · '}{pick('of it with no invoice', 'منها بدون فاتورة')}: <b>{unitsText(detail.lot_totals.returned_without_invoice.boxes, detail.lot_totals.returned_without_invoice.loose)}</b></>
                ) : null}
              </p>
            )}
            {detail.sold_from_lot.length === 0 ? <p className="text-xs text-slate-500">{pick('No sales from this lot.', 'لا توجد مبيعات من التشغيلة دي.')}</p> : (
              <div className="overflow-x-auto">
              <table className="w-full">
                <thead><tr>
                  <th className={th}>{pick('Invoice', 'الفاتورة')}</th><th className={th}>{pick('Date', 'التاريخ')}</th>
                  <th className={th}>{pick('Sold', 'اتباع')}</th><th className={th}>{pick('Returned', 'رجع')}</th>
                  <th className={th}>{pick('Still out', 'لسه بره')}</th><th className={th}>{pick('Customer', 'العميل')}</th><th className={th}>{pick('Phone', 'التليفون')}</th>
                </tr></thead>
                <tbody>
                {detail.sold_from_lot.map((s, ix) => (
                  <tr key={`${s.sale_id}-${s.unit}-${ix}`}>
                    <td className={`${td} font-mono`}><bdi dir="ltr">{s.invoice_number}</bdi></td>
                    <td className={`${td} tabular-nums whitespace-nowrap`}>{day(s.sold_at)}</td>
                    <td className={`${td} tabular-nums whitespace-nowrap`}>{formatNum(s.quantity, lang)} {unitLabel(s.unit)}</td>
                    <td className={`${td} tabular-nums whitespace-nowrap`}>{s.returned ? unitsText(s.returned.boxes, s.returned.loose) : '-'}</td>
                    <td className={`${td} tabular-nums whitespace-nowrap font-bold`}>{s.still_out ? unitsText(s.still_out.boxes, s.still_out.loose) : '-'}</td>
                    <td className={td}>{s.customer_name || ''}</td>
                    <td className={`${td} tabular-nums`}><bdi dir="ltr">{s.customer_phone || ''}</bdi></td>
                  </tr>
                ))}
              </tbody></table>
              </div>
            )}
          </div>
          {detail.status === 'open' && (
            <div className="flex gap-2">
              <button type="button" onClick={() => close(detail, 'release')} className="px-4 py-2 rounded-xl bg-emerald-700 text-white text-xs font-bold cursor-pointer">{pick('Release back to sale', 'ترجيع للبيع')}</button>
              <button type="button" onClick={() => close(detail, 'keep')} className="px-4 py-2 rounded-xl border border-slate-300 text-xs font-bold cursor-pointer">{pick('Keep quarantined and close', 'إبقاء في الحجر وإغلاق')}</button>
            </div>
          )}
        </section>
      )}
    </div>
  );
};

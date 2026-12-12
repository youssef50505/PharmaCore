import React, { useEffect, useState } from 'react';
import { apiDownload, apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatNum } from '@/shared/i18n/i18n';
import { LoadError } from '@/shared/ui/LoadError';
import { SkeletonList } from '@/shared/ui/Skeleton';
import { Download } from 'lucide-react';
import { DateField } from '@/shared/ui/DateField';

const KINDS: [string, string, string][] = [
  ['received', 'Received', 'مستلم'],
  ['sold', 'Sold', 'مباع'],
  ['customer_returned', 'Customer returns', 'مرتجع عملاء'],
  ['supplier_returned', 'Supplier returns', 'مرتجع موردين'],
  ['counted', 'Stocktake', 'جرد'],
  ['adjusted', 'Adjusted', 'تسوية'],
  ['disposed', 'Disposed', 'إتلاف'],
  ['transferred_in', 'Transfer in', 'تحويل وارد'],
  ['transferred_out', 'Transfer out', 'تحويل صادر'],
  ['other', 'Other', 'أخرى'],
];

interface Row { medicine_id: number | null; medicine_name_en: string; medicine_name_ar: string; barcode?: string; opening: number; closing: number; on_hand_now?: number; difference?: number; [k: string]: any }
interface Report { unit?: string; unknown_unit_rows?: number; unknown_unit_row_ids?: number[]; date_from: string; date_to: string; total: number; rows: Row[]; totals: Record<string, number> }

const PAGE = 50;
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

/** Per-medicine movement summary: opening, each kind of movement, closing, and a check against what is on the shelf now. */
export const StockLedgerPage: React.FC = () => {
  const { pick, lang, selectedBranchId } = useApp();
  const now = new Date();
  const [from, setFrom] = useState(iso(new Date(now.getFullYear(), now.getMonth(), 1)));
  const [to, setTo] = useState(iso(now));
  const [q, setQ] = useState('');
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<Report | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState(false);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (to < from) { setData(null); setLoading(false); setErr(false); return; }
    const ctl = new AbortController();
    setLoading(true); setErr(false);
    const p = new URLSearchParams({ date_from: from, date_to: to, limit: String(PAGE), offset: String(offset) });
    if (q.trim()) p.set('q', q.trim());
    if (selectedBranchId) p.set('branch_id', String(selectedBranchId));
    apiRequest<Report>(`/api/inventory/stock-ledger?${p}`, { signal: ctl.signal })
      .then((r) => { setData(r); setLoading(false); })
      .catch((e) => { if (e?.name !== 'AbortError') { setErr(true); setLoading(false); } });
    return () => ctl.abort();
  }, [from, to, q, offset, tick, selectedBranchId]);

  // 15 columns in a 718px card at 1024: below xl the padding and the type shrink and the long headers wrap, so the
  // closing-balance and on-hand columns stay on screen instead of hiding behind the card's horizontal scroll.
  const th = 'px-1 py-2 text-[10px] xl:px-1.5 xl:text-xs 2xl:px-2 font-bold text-slate-500 leading-tight whitespace-normal xl:whitespace-nowrap text-end';
  const td = 'px-1 py-2 text-[10px] xl:px-1.5 xl:text-xs 2xl:px-2 tabular-nums text-end whitespace-nowrap';
  const fmt = (n: number) => (n > 0 ? `+${formatNum(n, lang)}` : formatNum(n, lang));
  const num = (n: number | undefined | null) => (n == null ? '' : <bdi dir="ltr">{formatNum(n, lang)}</bdi>);
  const inp = 'px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs';
  // The ledger counts the smallest sellable unit, which the API names in `unit`: label the columns from that, never
  // from a guess, so a pharmacist reading "12" knows it is 12 tablets and not 12 boxes.
  const unit = data?.unit === 'tablet' ? pick('tablets', 'أقراص') : pick('units', 'وحدات');
  const withUnit = (label: string) => `${label} (${unit})`;
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-extrabold text-slate-800">{pick('Stock ledger', 'كارت الصنف')}</h1>
      <p className="text-xs text-slate-600">{pick(`Every quantity on this page is in ${unit}, the smallest sellable unit.`, `كل الكميات في الصفحة دي ${unit}، أصغر وحدة بيع.`)}</p>
      {!!data?.unknown_unit_rows && (
        <div role="status" className="text-xs font-bold text-amber-800 bg-amber-50 border border-amber-200 rounded-xl p-3">
          {pick(`Rows with no recorded unit: ${formatNum(data.unknown_unit_rows || 0, lang)}. They are not counted in the quantities below.`,
                `حركات من غير وحدة مسجلة: ${formatNum(data.unknown_unit_rows || 0, lang)}، ومش محسوبة في الكميات تحت.`)}
        </div>
      )}
      <div className="flex flex-wrap items-end gap-3 bg-white rounded-2xl border border-slate-200 p-3">
        <label className="text-xs text-slate-600 block">{pick('From', 'من')}<DateField value={from} onChange={(v) => { setFrom(v); setOffset(0); }} className={`${inp} block`} /></label>
        <label className="text-xs text-slate-600 block">{pick('To', 'إلى')}<DateField value={to} onChange={(v) => { setTo(v); setOffset(0); }} className={`${inp} block`} /></label>
        <label className="text-xs text-slate-600 block">{pick('Search medicine', 'بحث عن دواء')}<input type="search" value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} className={`${inp} block`} /></label>
        {/* the same ledger as a file: this is an inspection document, and "where did this movement come from" needs
            paper the inspector can take away. The endpoint had no caller (#1773 family) */}
        <button
          type="button"
          disabled={to < from}
          onClick={() => {
            const p = new URLSearchParams({ date_from: from, date_to: to });
            if (q.trim()) p.set('q', q.trim());
            if (selectedBranchId) p.set('branch_id', String(selectedBranchId));
            apiDownload(`/api/inventory/stock-ledger/export?${p}`, `stock-ledger-${from}-${to}.csv`);
          }}
          className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 text-slate-700 hover:bg-slate-50 disabled:opacity-40 disabled:cursor-not-allowed text-xs font-bold cursor-pointer"
        >
          <Download className="w-4 h-4" />
          {pick('Export CSV', 'تصدير CSV')}
        </button>
      </div>
      {to < from ? <p role="alert" className="text-sm text-rose-700">{pick('The start date is after the end date.', 'تاريخ البداية بعد تاريخ النهاية.')}</p>
        : err ? <LoadError onRetry={() => setTick((t) => t + 1)} />
        : loading && !data ? <SkeletonList rows={6} label={pick('Loading stock ledger', 'جاري تحميل كارت الصنف')} />
        : data && data.total === 0 ? <p className="text-sm text-slate-500 p-6 text-center">{pick('No stock movements in this period.', 'لا توجد حركة مخزون في الفترة دي.')}</p>
        : data && (
          <>
            {/* Fourteen columns of numbers: below this width the table keeps a readable minimum and the card
                scrolls sideways, instead of squeezing every column into a sliver at 1024x768 (#1554). */}
            <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
              <table className="w-full xl:min-w-[960px]">
                <thead className="bg-slate-50"><tr>
                  <th className={`${th} text-start`}>{pick('Medicine', 'الدواء')}</th>
                  <th className={th}>{withUnit(pick('Opening', 'أول المدة'))}</th>
                  {KINDS.map(([k, en, ar]) => <th key={k} className={th}>{pick(en, ar)}</th>)}
                  <th className={th}>{withUnit(pick('Closing', 'آخر المدة'))}</th>
                  <th className={th}>{withUnit(pick('On hand now', 'الموجود الآن'))}</th>
                </tr></thead>
                <tbody className="divide-y divide-slate-100">
                  {data.rows.map((r, i) => (
                    <tr key={r.medicine_id ?? i}>
                      <td className="px-1.5 py-2 text-[10px] xl:px-2 xl:text-xs font-medium">{pick(r.medicine_name_en, r.medicine_name_ar)}</td>
                      <td className={td}>{num(r.opening)}</td>
                      {KINDS.map(([k]) => <td key={k} className={`${td} ${r[k] < 0 ? 'text-rose-700' : r[k] > 0 ? 'text-emerald-700' : 'text-slate-400'}`}><bdi dir="ltr">{r[k] ? fmt(r[k]) : formatNum(0, lang)}</bdi></td>)}
                      <td className={`${td} font-bold`}>{num(r.closing)}</td>
                      <td className={td}>
                        {num(r.on_hand_now)}
                        {r.difference ? <span role="img" aria-label={pick('Does not match the ledger', 'مش مطابق للكارت')} className="ms-1 text-rose-700 font-bold" title={pick(`Differs by ${formatNum(r.difference, lang)}`, `فرق \u2066${formatNum(r.difference, lang)}\u2069`)}>!</span> : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
                <tfoot className="bg-slate-50 font-bold"><tr>
                  <td className="px-2 py-2 text-xs">{pick('Totals', 'الإجمالي')}</td>
                  <td className={td}>{num(data.totals.opening)}</td>
                  {KINDS.map(([k]) => <td key={k} className={td}>{num(data.totals[k])}</td>)}
                  <td className={td}>{num(data.totals.closing)}</td>
                  <td className={td}>{num(data.totals.on_hand_now)}</td>
                </tr></tfoot>
              </table>
            </div>
            <p className="text-xs text-slate-500"><span className="font-bold text-rose-700">!</span> {pick('The ledger closing does not match what is on the shelf now. Stock that was loaded without a movement record causes this.', 'رصيد الكارت مش مطابق للموجود فعلا دلوقتي. السبب غالبا مخزون اتحمل من غير تسجيل حركة.')}</p>
            <div className="flex items-center justify-between text-xs text-slate-600">
              <span>{pick(`${formatNum(data.total, lang)} ${data.total === 1 ? 'medicine' : 'medicines'}`, `${formatNum(data.total, lang)} دواء`)}</span>
              <span className="space-x-2 rtl:space-x-reverse">
                <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))} className="px-3 py-1.5 rounded-lg border border-slate-200 disabled:opacity-40 cursor-pointer">{pick('Previous', 'السابق')}</button>
                <button type="button" disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)} className="px-3 py-1.5 rounded-lg border border-slate-200 disabled:opacity-40 cursor-pointer">{pick('Next', 'التالي')}</button>
              </span>
            </div>
          </>
        )}
    </div>
  );
};

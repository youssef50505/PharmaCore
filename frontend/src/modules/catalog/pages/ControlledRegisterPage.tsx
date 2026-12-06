import React, { useEffect, useState } from 'react';
import { apiDownload, apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { useAbortSignal } from '@/shared/hooks/useAbortSignal';
import { LoadError } from '@/shared/ui/LoadError';
import { formatDate, formatNum } from '@/shared/i18n/i18n';
import { SkeletonList } from '@/shared/ui/Skeleton';

interface Entry {
  movement_id: number; at: string | null; medicine_id: number; medicine_name_en: string; medicine_name_ar: string; controlled_class: string;
  branch_id: number | null; kind: string; quantity_change: number; unit?: string; balance_after: number; reference_type: string | null; reason: string | null;
  prescription_no: string | null; patient_name: string | null; patient_national_id: string | null; prescriber_name: string | null;
  prescriber_license: string | null; missing_prescription: boolean;
}
const PAGE = 100;
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

const KIND_LABELS: Record<string, [string, string]> = {
  receipt: ['Receipt', 'استلام'], supplier_return: ['Supplier return', 'مرتجع مورد'], sale: ['Sale', 'بيع'], customer_return: ['Customer return', 'مرتجع عميل'],
  count: ['Stock count', 'جرد'], adjustment: ['Adjustment', 'تسوية'], disposal: ['Disposal', 'إتلاف'], damage: ['Damage', 'تالف'], transfer_in: ['Transfer in', 'تحويل وارد'], transfer_out: ['Transfer out', 'تحويل صادر'],
};
const CLASS_LABELS: Record<string, [string, string]> = { narcotic: ['Narcotic', 'مخدر'], psychotropic: ['Psychotropic', 'مؤثر عقلي'] };

/** Controlled-drug register: every movement with the running balance and, on sales, who it went to and the prescription. */
export const ControlledRegisterPage: React.FC = () => {
  const { pick, lang, selectedBranchId } = useApp();
  const nextSignal = useAbortSignal();
  // the sign is added by hand: ar-EG wraps "-" in invisible direction marks that jump around in RTL (same trick as formatEGP)
  const fmtSigned = (n: number, withPlus = false) => {
    const abs = formatNum(Math.abs(n), lang);
    if (n < 0) return `-${abs}`;
    return withPlus ? `+${abs}` : abs;
  };
  const [dFrom, setDFrom] = useState(() => { const d = new Date(); d.setDate(d.getDate() - 30); return iso(d); });
  const [dTo, setDTo] = useState(iso(new Date()));
  const [onlyMissing, setOnlyMissing] = useState(false);
  const [offset, setOffset] = useState(0);
  const [rows, setRows] = useState<Entry[]>([]);
  const [total, setTotal] = useState(0);
  const [unknownRows, setUnknownRows] = useState(0);  // rows whose unit the API could not place, kept out of the balances
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [tick, setTick] = useState(0);
  const [exporting, setExporting] = useState(false);
  const [exportErr, setExportErr] = useState(false);
  const rangeBad = !!dFrom && !!dTo && dFrom > dTo;
  // the API refuses periods over 2 years (731 days); say so before the request goes out
  const rangeLong = !!dFrom && !!dTo && !rangeBad && (new Date(dTo).getTime() - new Date(dFrom).getTime()) / 86400000 > 731;

  useEffect(() => { setOffset(0); }, [dFrom, dTo, selectedBranchId, onlyMissing]);
  useEffect(() => {
    if (rangeBad || rangeLong) return;
    const signal = nextSignal();
    const qs = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
    if (dFrom) qs.set('date_from', dFrom);
    if (dTo) qs.set('date_to', dTo);
    if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
    if (onlyMissing) qs.set('missing_only', 'true');
    (async () => {
      try {
        setLoading(true); setErr('');
        const r = await apiRequest(`/api/controlled/register?${qs}`, { signal });
        setRows(r.entries); setTotal(r.total); setUnknownRows(r.unknown_unit_rows || 0);
      } catch (e: any) {
        if (e?.name === 'AbortError') return;
        setErr(e?.message || pick('Could not load the data.', 'تعذر تحميل البيانات'));
      } finally {
        if (!signal.aborted) setLoading(false);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dFrom, dTo, selectedBranchId, offset, tick, onlyMissing]);

  const shown = rows;
  const missingHere = rows.filter((r) => r.missing_prescription).length;
  // 1024 is the width where the sidebar appears and squeezes the page to 718px, while nine columns of a real
  // dispensing row (a patient national id and a prescriber licence among them) need more: the last columns then sit
  // behind a horizontal scroll nobody can see. The cells tighten to px-2 below xl and the headers may wrap, which
  // brings the table inside its box at 1024 without touching the 1366 layout.
  const th = 'px-2 xl:px-3 py-2.5 text-start text-xs font-bold text-slate-500';
  const td = 'px-2 xl:px-3 py-2.5 text-xs';
  return (
    <div className="space-y-4" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
      <h1 className="text-xl font-extrabold text-slate-800">{pick('Controlled drugs register', 'سجل المواد المخدرة والخاضعة للرقابة')}</h1>
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-xs text-slate-600">{pick('From', 'من')}
          <input type="date" value={dFrom} onChange={(e) => setDFrom(e.target.value)} className="block px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs" /></label>
        <label className="text-xs text-slate-600">{pick('To', 'إلى')}
          <input type="date" value={dTo} onChange={(e) => setDTo(e.target.value)} className="block px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs" /></label>
        <label className="flex items-center gap-1.5 text-xs text-slate-700 font-semibold">
          <input type="checkbox" checked={onlyMissing} onChange={(e) => setOnlyMissing(e.target.checked)} />
          {pick('Only sales without a prescription record', 'المبيعات بدون بيانات روشتة فقط')}
        </label>
        <button type="button" disabled={rangeBad || rangeLong || exporting} onClick={async () => {
          const qs = new URLSearchParams({ lang });
          if (dFrom) qs.set('date_from', dFrom);
          if (dTo) qs.set('date_to', dTo);
          if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
          if (onlyMissing) qs.set('missing_only', 'true');
          setExporting(true); setExportErr(false);
          try {
            await apiDownload(`/api/controlled/register/export?${qs}`, 'pharmacore_controlled_register.csv');
          } catch { setExportErr(true); } finally { setExporting(false); }
        }} className="px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-xs font-bold text-slate-700 cursor-pointer disabled:opacity-50">
          {exporting ? pick('Downloading...', 'جاري التنزيل...') : pick('Export CSV', 'تصدير CSV')}
        </button>
      </div>
      {rangeBad && <div role="alert" className="text-xs font-bold text-rose-700">{pick('The start date is after the end date.', 'تاريخ البداية بعد تاريخ النهاية.')}</div>}
      {rangeLong && <div role="alert" className="text-xs font-bold text-rose-700">{pick('The period is too long: two years at most.', 'الفترة طويلة جدا: سنتين كحد أقصى.')}</div>}
      {exportErr && <div role="alert" className="text-xs font-bold text-rose-700">{pick('Could not download the register. Try again.', 'ماقدرناش ننزل السجل. جرّب تاني.')}</div>}
      {unknownRows > 0 && (
        <div role="status" className="text-xs font-bold text-amber-800 bg-amber-50 border border-amber-200 rounded-xl p-3">
          {pick(`Rows with no recorded unit: ${formatNum(unknownRows, lang)}. They are not counted in the balances below.`,
                `حركات من غير وحدة مسجلة: ${formatNum(unknownRows, lang)}، ومش محسوبة في الأرصدة تحت.`)}
        </div>
      )}
      {missingHere > 0 && !onlyMissing && (
        <div role="status" className="text-xs font-bold text-amber-800 bg-amber-50 border border-amber-200 rounded-xl p-3">
          {pick(`${missingHere} sale entries on this page have no prescription record.`, `${formatNum(missingHere, lang)} حركة بيع في الصفحة دي من غير بيانات روشتة.`)}
        </div>
      )}
      {err ? <LoadError onRetry={() => setTick((t) => t + 1)} /> : loading ? <SkeletonList rows={6} label={pick('Loading register', 'جاري تحميل السجل')} /> : shown.length === 0 ? (
        <p className="text-sm text-slate-500 p-6 text-center">{onlyMissing ? pick('No sales without a prescription record in this period.', 'مفيش مبيعات من غير بيانات روشتة في الفترة دي.') : pick('No controlled-drug movements in this period.', 'مفيش حركات مواد خاضعة للرقابة في الفترة دي.')}</p>
      ) : (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
          <table className="w-full">
            <thead className="bg-slate-50"><tr>
              <th className={th}>{pick('Date', 'التاريخ')}</th><th className={th}>{pick('Medicine', 'الدواء')}</th><th className={th}>{pick('Class', 'الجدول')}</th>
              <th className={th}>{pick('Movement', 'الحركة')}</th><th className={th}>{pick('Qty', 'الكمية')} ({shown[0]?.unit === 'tablet' ? pick('tablets', 'أقراص') : pick('units', 'وحدات')})</th><th className={th}>{pick('Balance', 'الرصيد')} ({shown[0]?.unit === 'tablet' ? pick('tablets', 'أقراص') : pick('units', 'وحدات')})</th>
              <th className={th}>{pick('Prescription', 'الروشتة')}</th><th className={th}>{pick('Patient', 'المريض')}</th><th className={th}>{pick('Prescriber', 'الطبيب')}</th>
            </tr></thead>
            <tbody className="divide-y divide-slate-100">
              {shown.map((r) => (
                <tr key={r.movement_id} className={r.missing_prescription ? 'bg-amber-50' : ''}>
                  <td className={`${td} whitespace-nowrap tabular-nums`}>{r.at ? formatDate(r.at, lang, true) : ''}</td>
                  <td className={`${td} font-medium`}>{pick(r.medicine_name_en, r.medicine_name_ar)}</td>
                  <td className={td}>{pick(...(CLASS_LABELS[r.controlled_class] || [r.controlled_class, r.controlled_class]))}</td>
                  <td className={td}>{pick(...(KIND_LABELS[r.kind] || [r.kind, r.kind]))}</td>
                  <td className={`${td} tabular-nums`}><bdi dir="ltr">{fmtSigned(r.quantity_change, true)}</bdi></td>
                  <td className={`${td} tabular-nums font-bold`}><bdi dir="ltr">{fmtSigned(r.balance_after)}</bdi></td>
                  <td className={td}>{r.missing_prescription ? <span className="font-bold text-amber-800">{pick('Missing', 'ناقصة')}</span> : r.prescription_no || ''}</td>
                  <td className={td}>{r.patient_name ? `${r.patient_name}${r.patient_national_id ? ` (${r.patient_national_id})` : ''}` : ''}</td>
                  <td className={td}>{r.prescriber_name ? `${r.prescriber_name}${r.prescriber_license ? ` #${r.prescriber_license}` : ''}` : ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {total > PAGE && (
        <div className="flex items-center gap-3 text-xs text-slate-600">
          <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))} className="px-3 py-1.5 rounded-lg border border-slate-200 bg-white font-bold cursor-pointer disabled:opacity-50">{pick('Previous', 'السابق')}</button>
          <span className="tabular-nums"><bdi dir="ltr">{formatNum(offset + 1, lang)}-{formatNum(Math.min(offset + PAGE, total), lang)} / {formatNum(total, lang)}</bdi></span>
          <button type="button" disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)} className="px-3 py-1.5 rounded-lg border border-slate-200 bg-white font-bold cursor-pointer disabled:opacity-50">{pick('Next', 'التالي')}</button>
        </div>
      )}
    </div>
  );
};

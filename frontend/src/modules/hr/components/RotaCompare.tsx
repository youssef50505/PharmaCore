import React, { useEffect, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatNum } from '@/shared/i18n/i18n';

interface Row {
  user_id: number; name_ar: string; name_en: string; scheduled_hours: number; scheduled_so_far: number; actual_hours: number; difference: number;
  late_count: number; late_minutes: number; early_leave_count: number; early_leave_minutes: number; absent_count: number;
}

/** Owner only: hours the rota scheduled against hours actually worked, with late, early and absent flags. */
export const RotaCompare: React.FC<{ month: string }> = ({ month }) => {
  const { lang } = useApp();
  const ar = lang === 'ar';
  const [rows, setRows] = useState<Row[]>([]);
  useEffect(() => {
    let stale = false;
    setRows([]); // do not show the previous month while the new one loads
    apiRequest<{ employees?: Row[] }>(`/api/rota/compare?month=${month}`)
      .then((r) => { if (!stale) setRows(Array.isArray(r?.employees) ? (r.employees as Row[]) : []); })
      .catch(() => { if (!stale) setRows([]); });
    return () => { stale = true; };
  }, [month]);
  if (rows.length === 0) return null;
  const h = (n: number) => n.toLocaleString(ar ? 'ar-EG' : 'en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  return (
    <div className="bg-white border border-slate-200 rounded-2xl overflow-x-auto" data-testid="rota-compare">
      <div className="px-4 pt-4 font-bold text-sm">{ar ? 'المجدول مقابل الفعلي (من جدول المناوبات)' : 'Scheduled vs actual (from the rota)'}</div>
      <table className="w-full text-xs mt-2">
        <thead><tr className="text-slate-500 text-start">
          <th className="px-4 py-2 text-start">{ar ? 'الموظف' : 'Employee'}</th>
          <th className="text-start">{ar ? 'مجدول لحد النهارده' : 'Scheduled so far'}</th>
          <th className="text-start">{ar ? 'فعلي' : 'Actual'}</th>
          <th className="text-start">{ar ? 'الفرق' : 'Difference'}</th>
          <th className="text-start">{ar ? 'تأخير' : 'Late'}</th>
          <th className="text-start">{ar ? 'خروج بدري' : 'Early'}</th>
          <th className="text-start">{ar ? 'غياب' : 'Absent'}</th>
        </tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.user_id} className="border-t border-slate-100" data-testid="rota-compare-row">
              <td className="px-4 py-2 font-bold">{ar ? r.name_ar : r.name_en}</td>
              <td>{h(r.scheduled_so_far)}</td>
              <td>{h(r.actual_hours)}</td>
              <td className={r.difference < -0.01 ? 'text-red-700 font-bold' : r.difference > 0.01 ? 'text-emerald-700 font-bold' : ''}><span dir="ltr" className="inline-block">{r.difference > 0 ? '+' : ''}{h(r.difference)}</span></td>
              <td className={r.late_count ? 'text-amber-700' : 'text-slate-400'}>{r.late_count ? `${formatNum(r.late_count, lang)} (${formatNum(r.late_minutes, lang)} ${ar ? 'د' : 'min'})` : '-'}</td>
              <td className={r.early_leave_count ? 'text-amber-700' : 'text-slate-400'}>{r.early_leave_count ? `${formatNum(r.early_leave_count, lang)} (${formatNum(r.early_leave_minutes, lang)} ${ar ? 'د' : 'min'})` : '-'}</td>
              <td className={r.absent_count ? 'text-red-700 font-bold' : 'text-slate-400'}>{r.absent_count ? formatNum(r.absent_count, lang) : '-'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};

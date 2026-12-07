import React, { useEffect, useState } from 'react';
import { FileDown, CheckCircle2, AlertTriangle } from 'lucide-react';
import { apiDownload, apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatNum, localizeDigits } from '@/shared/i18n/i18n';
import { isOwnerRole } from '@/shared/lib/roles';

const METHODS: Record<string, string> = { cash: 'نقدي', card: 'بطاقة', instapay: 'إنستاباي', credit: 'آجل', wallet: 'محفظة', insurance: 'تأمين', bank_transfer: 'تحويل بنكي' };

/**
 * End-of-day closing for the owner: sales, returns, expenses, every shift's drawer count and the reconciliation.
 *
 * `onShowOutsideShiftExpenses` is how the "cash expenses outside any shift" figure becomes usable: the screen that
 * holds the expenses ledger passes it, and the number opens the rows behind it for that day. Without it (the closing
 * stands alone) the figure stays a line of text - there is no list to open.
 */
export const DailyClosing: React.FC<{ onShowOutsideShiftExpenses?: (day: string) => void }> = ({ onShowOutsideShiftExpenses }) => {
  const { user, lang, money, selectedBranchId, notify } = useApp();
  const ar = lang === 'ar';
  // '' means "the shop's own today": the server answers with its day and the picker shows that. A device clock
  // that is a day off (a till, a laptop in another timezone) used to open the closing on the wrong day.
  const [day, setDay] = useState('');
  const [d, setD] = useState<any>(null);

  useEffect(() => {
    if (!isOwnerRole(user?.role)) return;
    const qs = new URLSearchParams();
    if (day) qs.set('day', day);
    if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
    const ctl = new AbortController();
    apiRequest(`/api/finance/daily-closing${qs.toString() ? `?${qs.toString()}` : ''}`, { signal: ctl.signal })
      .then(setD)
      .catch((e) => { if (e?.name !== 'AbortError' && !ctl.signal.aborted) notify(e.message, 'error'); });
    return () => ctl.abort();
  }, [user?.role, day, selectedBranchId]);

  if (!isOwnerRole(user?.role) || !d) return null;
  const r = d.reconciliation;
  const shownDay = day || d.day || '';  // the day on screen: what the owner picked, else the server's own today
  const download = (fmt: 'pdf' | 'xlsx') => {
    const qs = new URLSearchParams({ day: shownDay, fmt, lang });
    if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
    apiDownload(`/api/finance/daily-closing/export?${qs.toString()}`, `pharmacore_daily_closing_${shownDay}.${fmt}`).catch((e) => notify(e.message, 'error'));
  };
  const tm = (t: string | null) => (t ? new Date(t).toLocaleTimeString(ar ? 'ar-EG' : 'en-GB', { hour: '2-digit', minute: '2-digit' }) : '-');
  const nm = (n: any) => (ar ? n?.ar || n?.en : n?.en) || '-';
  const kpi = (label: string, value: React.ReactNode, tone = 'text-slate-900') => (
    <div className="bg-slate-50 rounded-xl p-3">
      <div className="text-xs text-slate-500">{label}</div>
      <div className={`text-lg font-black ${tone}`}>{value}</div>
    </div>
  );

  return (
    <section className="bg-white rounded-2xl border border-slate-200 overflow-hidden" aria-label={ar ? 'الإغلاق اليومي' : 'Daily closing'}>
      <div className="p-5 border-b border-slate-100 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="font-bold text-slate-900">{ar ? 'الإغلاق اليومي' : 'Daily Closing'}</h3>
          <p className="text-xs text-slate-500">{ar ? 'مبيعات اليوم ومرتجعاته ومصروفاته وعدّ الدرج ومطابقته بالمسجّل في النظام' : 'The day sales, returns, expenses, drawer counts, and a check against what the system recorded'}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <input type="date" aria-label={ar ? 'اليوم' : 'Day'} value={shownDay} onChange={(e) => e.target.value && setDay(e.target.value)} className="px-3 py-2 rounded-xl border border-slate-200 text-xs" />
          {(['pdf', 'xlsx'] as const).map((f) => (
            <button key={f} onClick={() => download(f)} className="inline-flex items-center gap-1.5 px-3.5 py-2 min-h-10 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-bold cursor-pointer">
              <FileDown className="w-4 h-4 text-teal-700" />
              {f === 'pdf' ? 'PDF' : 'Excel'}
            </button>
          ))}
        </div>
      </div>

      <div className="p-5 grid grid-cols-2 md:grid-cols-3 xl:grid-cols-5 gap-3">
        {kpi(ar ? 'المبيعات' : 'Sales', money(d.sales.gross), 'text-teal-700')}
        {kpi(ar ? 'المرتجعات' : 'Returns', `${money(d.returns.total)} (${formatNum(d.returns.count, lang)})`, 'text-rose-700')}
        {kpi(ar ? 'صافي المبيعات' : 'Net sales', money(d.net_sales))}
        {kpi(ar ? 'المصروفات' : 'Expenses', money(d.expenses.total), 'text-amber-700')}
        {kpi(ar ? 'دفعات الموردين' : 'Supplier payments', money(d.expenses.supplier_payments_total))}
      </div>
      {d.sales.by_method.length > 0 && (
        <div className="px-5 pb-4 flex flex-wrap gap-2 text-xs">
          {d.sales.by_method.map((m: any) => (
            <span key={m.method} className="px-2.5 py-1 rounded-full bg-slate-100 text-slate-700 font-bold">
              {ar ? METHODS[m.method] || m.method : m.method}: {money(m.amount)}
            </span>
          ))}
        </div>
      )}

      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-slate-500 text-xs">
            <tr>
              <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">{ar ? 'الشيفت' : 'Shift'}</th>
              <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">{ar ? 'فتح / قفل' : 'Opened / closed'}</th>
              <th scope="col" className="px-4 py-3 text-start whitespace-nowrap">{ar ? 'قفل بواسطة' : 'Closed by'}</th>
              <th scope="col" className="px-4 py-3 text-end whitespace-nowrap">{ar ? 'المتوقع' : 'Expected'}</th>
              <th scope="col" className="px-4 py-3 text-end whitespace-nowrap">{ar ? 'المعدود' : 'Counted'}</th>
              <th scope="col" className="px-4 py-3 text-end whitespace-nowrap">{ar ? 'الفرق' : 'Variance'}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {d.shifts.length === 0 && (
              <tr><td colSpan={6} className="px-4 py-6 text-center text-slate-400">{ar ? 'مفيش شيفتات في اليوم ده' : 'No shifts on this day'}</td></tr>
            )}
            {d.shifts.map((s: any) => (
              <tr key={s.id}>
                <td className="px-4 py-3 font-bold text-slate-800 whitespace-nowrap">#{localizeDigits(String(s.id), lang)} {ar ? s.branch_name_ar || s.branch_name_en : s.branch_name_en}</td>
                <td className="px-4 py-3 text-slate-600 whitespace-nowrap">{tm(s.opened_at)} - {s.status === 'closed' ? tm(s.closed_at) : s.reopened ? (ar ? 'مفتوح تاني' : 'open again') : (ar ? 'مفتوح' : 'open')}</td>
                <td className="px-4 py-3 whitespace-nowrap">{s.status === 'closed' ? nm(s.closed_by) : '-'}</td>
                <td className="px-4 py-3 text-end whitespace-nowrap">{money(s.expected_cash)}</td>
                <td className="px-4 py-3 text-end whitespace-nowrap">{s.counted_cash === null ? '-' : money(s.counted_cash)}</td>
                <td className={`px-4 py-3 text-end font-bold whitespace-nowrap ${s.difference ? 'text-rose-700' : 'text-emerald-700'}`}>
                  {s.difference === null ? '-' : money(s.difference)}
                  {s.reason ? <div className="text-xs font-normal text-slate-500">{s.reason}</div> : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className={`m-5 rounded-xl border p-4 text-sm ${r.balanced ? 'bg-emerald-50 border-emerald-200 text-emerald-900' : 'bg-amber-50 border-amber-200 text-amber-900'}`}>
        <div className="flex items-center gap-2 font-bold mb-2">
          {r.balanced ? <CheckCircle2 className="w-5 h-5" /> : <AlertTriangle className="w-5 h-5" />}
          {r.balanced ? (ar ? 'الدرج مطابق للمسجّل' : 'Drawer matches the records') : (ar ? 'المطابقة محتاجة مراجعة' : 'Reconciliation needs review')}
        </div>
        <ul className="space-y-1 text-xs">
          <li>{ar ? 'المتوقع في الشيفتات المقفولة' : 'Expected in closed shifts'}: {money(r.expected_cash)} | {ar ? 'المعدود' : 'Counted'}: {money(r.counted_cash)} | {ar ? 'الفرق' : 'Variance'}: {money(r.variance)}</li>
          {r.corrections?.count > 0 && <li>{ar ? 'تصحيحات مسجلة على الشيفتات' : 'Drawer corrections recorded'}: {money(r.corrections.net_adjustment)} ({formatNum(r.corrections.count, lang)}) | {ar ? 'لسه مش مفسر' : 'Still unexplained'}: {money(r.unexplained_variance)}</li>}
          {r.open_shifts > 0 && <li>{ar ? `فيه ${formatNum(r.open_shifts, lang)} شيفت لسه مفتوح، مش داخل في المطابقة` : `${formatNum(r.open_shifts, lang)} shift(s) still open, not part of the check`}</li>}
          {r.cash_sales_outside_shifts > 0 && <li>{ar ? 'مبيعات كاش خارج أي شيفت' : 'Cash sales outside any shift'}: {money(r.cash_sales_outside_shifts)}</li>}
          {r.cash_expenses_outside_shifts > 0 && (
            <li>
              {ar ? 'مصروفات كاش خارج أي شيفت' : 'Cash expenses outside any shift'}: {money(r.cash_expenses_outside_shifts)}
              {onShowOutsideShiftExpenses && (
                <button
                  type="button"
                  onClick={() => onShowOutsideShiftExpenses(shownDay)}
                  className="ms-2 font-bold text-teal-800 underline cursor-pointer"
                >
                  {ar ? 'اعرض المصروفات' : 'Show the expenses'}
                </button>
              )}
            </li>
          )}
          {r.claim_settlements_cash > 0 && <li>{ar ? 'كاش شركات دخل الدرج' : 'Company cash paid into a drawer'}: {money(r.claim_settlements_cash)}</li>}
          {r.cash_with_drivers > 0 && <li>{ar ? 'كاش لسه مع المناديب' : 'Cash still with delivery drivers'}: {money(r.cash_with_drivers)}</li>}
          {d.shifts.length === 0 && <li>{ar ? 'مفيش شيفت اتفتح في اليوم ده' : 'No shift was opened on this day'}</li>}
        </ul>
      </div>
    </section>
  );
};

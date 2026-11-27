import React, { useEffect, useState } from 'react';
import { FileDown } from 'lucide-react';
import { apiDownload, apiRequest } from '../api';
import { useApp } from '../context/AppContext';
import { formatPct } from '../i18n';

const EXP_AR: Record<string, string> = { salaries: 'المرتبات', rent: 'الإيجار', utilities: 'المرافق', marketing: 'التسويق', maintenance: 'الصيانة', other: 'أخرى' };

const thisMonth = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
};

/** Monthly profit and loss for the owner. */
export const ProfitLoss: React.FC = () => {
  const { user, lang, money, selectedBranchId, notify } = useApp();
  const ar = lang === 'ar';
  const [month, setMonth] = useState(thisMonth());
  const [d, setD] = useState<any>(null);

  useEffect(() => {
    if (user?.role !== 'admin') return;
    const qs = new URLSearchParams({ month });
    if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
    apiRequest(`/api/reports/profit-loss?${qs.toString()}`).then(setD).catch((e) => notify(e.message, 'error'));
  }, [user?.role, month, selectedBranchId]);

  if (user?.role !== 'admin' || !d) return null;
  const download = (fmt: 'pdf' | 'xlsx') => {
    const qs = new URLSearchParams({ month, fmt, lang });
    if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
    apiDownload(`/api/reports/profit-loss/export?${qs.toString()}`, `pharmacore_profit_loss_${month}.${fmt}`).catch((e) => notify(e.message, 'error'));
  };
  const change = (v: number | null | undefined) =>
    v === null || v === undefined ? <span className="text-slate-400 text-xs">{ar ? 'لا مقارنة' : 'no comparison'}</span> : (
      <span className={`text-xs font-bold ${v >= 0 ? 'text-emerald-700' : 'text-rose-700'}`} dir="ltr">{formatPct(v, lang, true)}</span>
    );
  const line = (label: React.ReactNode, value: number, opts: { bold?: boolean; tone?: string; indent?: boolean; cmp?: React.ReactNode } = {}) => (
    <tr className={opts.bold ? 'bg-slate-50 font-bold' : ''}>
      <td className={`px-4 py-2.5 ${opts.indent ? 'ps-9 text-slate-600' : ''}`}>{label}</td>
      <td className={`px-4 py-2.5 text-end ${opts.tone || ''}`}>{money(value)}</td>
      <td className="px-4 py-2.5 text-end">{opts.cmp}</td>
    </tr>
  );
  const p = d.previous;

  return (
    <section className="bg-white rounded-2xl border border-slate-200 overflow-hidden print:border-0" aria-label={ar ? 'الأرباح والخسائر الشهرية' : 'Monthly profit and loss'}>
      <div className="p-5 border-b border-slate-100 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="font-bold text-slate-900">{ar ? 'الأرباح والخسائر الشهرية' : 'Monthly Profit & Loss'}</h3>
          <p className="text-xs text-slate-500">{ar ? 'الإيرادات ناقص تكلفة البضاعة المباعة ناقص المصروفات التشغيلية' : 'Revenue less cost of goods sold less operating expenses'}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2 print:hidden">
          <input type="month" aria-label={ar ? 'الشهر' : 'Month'} value={month} onChange={(e) => e.target.value && setMonth(e.target.value)} className="px-3 py-2 rounded-xl border border-slate-200 text-xs" />
          {(['pdf', 'xlsx'] as const).map((f) => (
            <button key={f} onClick={() => download(f)} className="inline-flex items-center gap-1.5 px-3.5 py-2 min-h-10 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-bold cursor-pointer">
              <FileDown className="w-4 h-4 text-teal-700" />
              {f === 'pdf' ? 'PDF' : 'Excel'}
            </button>
          ))}
        </div>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-slate-500 text-xs">
            <tr>
              <th scope="col" className="px-4 py-3 text-start">{ar ? 'البند' : 'Item'}</th>
              <th scope="col" className="px-4 py-3 text-end">{d.month}</th>
              <th scope="col" className="px-4 py-3 text-end">{ar ? `عن ${p.month}` : `vs ${p.month}`}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {line(`${ar ? 'الإيرادات' : 'Revenue'} (${d.invoices} ${ar ? 'فاتورة' : 'invoices'})`, d.revenue, { bold: true, tone: 'text-teal-700', cmp: change(p.revenue_change_pct) })}
            {line(ar ? 'تكلفة البضاعة المباعة' : 'Cost of goods sold', d.cogs, { indent: true })}
            {line(`${ar ? 'إجمالي الربح' : 'Gross profit'} (${formatPct(d.gross_margin_pct, lang)})`, d.gross_profit, { bold: true, cmp: change(p.gross_profit_change_pct) })}
            {d.expenses.map((e: any) => <React.Fragment key={e.category}>{line(ar ? EXP_AR[e.category] || e.category : e.category, e.amount, { indent: true })}</React.Fragment>)}
            {line(ar ? 'إجمالي المصروفات التشغيلية' : 'Total operating expenses', d.total_expenses, { bold: true, tone: 'text-amber-700' })}
            {line(`${ar ? 'صافي الربح' : 'Net profit'} (${formatPct(d.net_margin_pct, lang)})`, d.net_profit, { bold: true, tone: d.net_profit >= 0 ? 'text-emerald-700' : 'text-rose-700', cmp: change(p.net_profit_change_pct) })}
          </tbody>
        </table>
      </div>
      <ul className="p-5 text-xs text-slate-500 space-y-1">
        {d.info.payroll_not_recorded > 0 && (
          <li className="text-amber-800">{ar ? `مرتبات تقديرية لسه ما اتسجلتش كمصروف ومش محسوبة فوق: ${money(d.info.payroll_not_recorded)}` : `Estimated payroll not yet recorded as an expense, not deducted above: ${money(d.info.payroll_not_recorded)}`}</li>
        )}
        <li>{ar ? `الإيرادات شاملة ضريبة ${money(d.info.tax_included_in_revenue)}` : `Revenue includes tax of ${money(d.info.tax_included_in_revenue)}`}</li>
        {d.info.refunded_count > 0 && <li>{ar ? `${d.info.refunded_count} فاتورة مرتجعة (${money(d.info.refunded_total)}) مش محسوبة في الإيرادات` : `${d.info.refunded_count} refunded invoice(s) (${money(d.info.refunded_total)}) excluded from revenue`}</li>}
      </ul>
    </section>
  );
};

import React, { useEffect, useState } from 'react';
import { FileDown } from 'lucide-react';
import { apiDownload, apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatNum, formatPct } from '@/shared/i18n/i18n';
import { formatMonthKey } from '@/shared/i18n/dateFormat';
import { isOwnerRole } from '@/shared/lib/roles';

// Every category an expense can carry: the picker's set, plus damage_loss which stock damage and expired-batch
// disposals book automatically. Without a label here the P&L showed the raw key ("damage_loss") in both languages.
const EXP_LABEL: Record<string, [string, string]> = {
  salaries: ['Salaries', 'المرتبات'],
  rent: ['Rent', 'الإيجار'],
  utilities: ['Utilities', 'المرافق'],
  marketing: ['Marketing', 'التسويق'],
  maintenance: ['Maintenance', 'الصيانة'],
  purchase: ['Purchases', 'مشتريات'],
  backup: ['Backup', 'نسخ احتياطي'],
  damage_loss: ['Damage & loss', 'التالف والفاقد'],
  other: ['Other', 'أخرى'],
};
const expLabel = (category: string, ar: boolean) => {
  const l = EXP_LABEL[category];
  return l ? l[ar ? 1 : 0] : category;
};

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
    if (!isOwnerRole(user?.role)) return;
    const qs = new URLSearchParams({ month });
    if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
    // ignore the answer of a request that a newer month/branch choice has replaced
    let stale = false;
    apiRequest(`/api/reports/profit-loss?${qs.toString()}`)
      .then((r) => { if (!stale) setD(r); })
      .catch((e) => { if (!stale) notify(e.message, 'error'); });
    return () => { stale = true; };
  }, [user?.role, month, selectedBranchId]);

  if (!isOwnerRole(user?.role) || !d) return null;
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
          <p className="text-xs text-slate-500">{ar ? 'الإيرادات (بدون الضريبة) ناقص تكلفة البضاعة ناقص المصروفات والمرتبات' : 'Revenue (net of tax) less cost of goods sold less expenses and payroll'}</p>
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
              <th scope="col" className="px-4 py-3 text-end">{formatMonthKey(d.month, lang)}</th>
              <th scope="col" className="px-4 py-3 text-end">{ar ? `عن ${formatMonthKey(p.month, lang)}` : `vs ${p.month}`}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {line(`${ar ? 'الإيرادات' : 'Revenue'} (${formatNum(d.invoices, lang)} ${ar ? 'فاتورة' : 'invoices'})`, d.revenue, { bold: true, tone: 'text-teal-700', cmp: change(p.revenue_change_pct) })}
            {line(ar ? 'تكلفة البضاعة المباعة' : 'Cost of goods sold', d.cogs, { indent: true })}
            {line(`${ar ? 'إجمالي الربح' : 'Gross profit'} (${formatPct(d.gross_margin_pct, lang)})`, d.gross_profit, { bold: true, cmp: change(p.gross_profit_change_pct) })}
            {d.expenses.map((e: any) => <React.Fragment key={e.category}>{line(expLabel(e.category, ar), e.amount, { indent: true })}</React.Fragment>)}
            {line(ar ? 'إجمالي المصروفات التشغيلية' : 'Total operating expenses', d.total_expenses, { bold: true, tone: 'text-amber-700' })}
            {d.info.payroll_estimated && line(ar ? 'مرتبات تقديرية (لم تسجل كمصروف) محسومة' : 'Estimated payroll (not recorded yet), deducted', d.info.payroll_estimate_deducted, { indent: true, tone: 'text-amber-700' })}
            {line(`${ar ? 'صافي الربح' : 'Net profit'} (${formatPct(d.net_margin_pct, lang)})`, d.net_profit, { bold: true, tone: d.net_profit >= 0 ? 'text-emerald-700' : 'text-rose-700', cmp: change(p.net_profit_change_pct) })}
          </tbody>
        </table>
      </div>
      <ul className="p-5 text-xs text-slate-500 space-y-1">
        {d.info.payroll_estimated && (
          <li className="text-amber-800">{ar ? `تنبيه: مرتبات الشهر لسه ما اتسجلتش. المحسوب تقدير من المرتبات الأساسية (${money(d.info.payroll_estimate_deducted)}) والصافي قبل التقدير ${money(d.info.net_profit_before_estimated_payroll)}` : `Warning: payroll for this month is not recorded. The deducted amount is an estimate from base salaries (${money(d.info.payroll_estimate_deducted)}); net profit before the estimate is ${money(d.info.net_profit_before_estimated_payroll)}`}</li>
        )}
        <li>{ar ? `الإيرادات بدون الضريبة. صافي الضريبة ${money(d.info.tax_collected)} (المحصلة بعد المرتجعات) مستحقة للدولة وليست إيرادا` : `Revenue excludes tax. Net tax ${money(d.info.tax_collected)} (collected less refunded) is owed to the tax authority, not revenue`}</li>
        {d.info.refunded_count > 0 && <li>{ar ? `${formatNum(d.info.refunded_count, lang)} فاتورة مرتجعة (${money(d.info.refunds_total)}) اتخصمت من إيرادات يوم المرتجع` : `${d.info.refunded_count} invoice(s) refunded this month (${money(d.info.refunds_total)}) deducted on the refund day`}</li>}
      </ul>
    </section>
  );
};

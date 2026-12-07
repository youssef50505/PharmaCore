import React, { useEffect, useRef, useState } from 'react';
import { matchesSearch } from '@/shared/lib/searchText';
import { csvCell } from '@/shared/lib/csvCell';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { parseMoney } from '@/shared/lib/countInput';
import { Plus, FileDown } from 'lucide-react';
import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid } from '@/shared/ui/charts';
import { apiDownload, apiRequest, retryKeyFor } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { useAbortSignal } from '@/shared/hooks/useAbortSignal';
import { formatDate, formatNum, formatPct } from '@/shared/i18n/i18n';
import { DailyClosing } from '@/modules/shifts/components/DailyClosing';
import { LoadError } from '@/shared/ui/LoadError';
import { EInvoicePanel } from '@/modules/finance/components/EInvoicePanel';
import { SkeletonList } from '@/shared/ui/Skeleton';
import { isOwnerRole } from '@/shared/lib/roles';

export const FinancePage: React.FC = () => {
  const { lang, pick, money, branches, selectedBranchId, notify, user } = useApp();
  const nextSignal = useAbortSignal();
  const [days, setDays] = useState(30);
  const [dFrom, setDFrom] = useState('');
  const [dTo, setDTo] = useState('');
  const [data, setData] = useState<any>(null);
  const [fCat, setFCat] = useState('');
  const [fText, setFText] = useState('');
  // the expenses behind the closing screen's "cash expenses outside any shift" figure: cash rows booked against no
  // drawer. Reached from that figure, so the number has a way to its own rows (#1990).
  const [fNoDrawer, setFNoDrawer] = useState(false);
  const [expForm, setExpForm] = useState({
    branch_id: 0, // 0 = not chosen: the default is worked out from the live branch list (see expBranchId)
    category: 'utilities',
    description: '',
    amount: '500',
    payment_method: 'cash',
    // the drawer the cash came out of. Empty means the safe - but only when there is no open drawer to name, or the
    // person says so on purpose; with more than one drawer open the form refuses to guess (#1990).
    shift_id: '' as string,
  });
  const [drawers, setDrawers] = useState<any[]>([]);

  const [err, setErr] = useState('');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const guard = useSubmitGuard();
  const [tick, setTick] = useState(0);
  const retry = () => { setErr(''); setTick((t) => t + 1); };
  const load = async () => {
    const qs = new URLSearchParams({ days: String(days) });
    // a lone From or To date counts too (the server fills the other end), but From after To is refused here
    if (dFrom) qs.set('date_from', dFrom);
    if (dTo) qs.set('date_to', dTo);
    if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
    if (dFrom && dTo && dFrom > dTo) {
      setLoading(false);
      notify(lang === 'ar' ? 'تاريخ البداية بعد تاريخ النهاية. صحّح التواريخ.' : 'The start date is after the end date. Fix the dates.', 'error');
      return;
    }
    const signal = nextSignal();
    try {
      setLoading(true);
      setErr('');
      const res = await apiRequest(`/api/finance/summary?${qs.toString()}`, { signal });
      setData(res);
    } catch (e: any) {
      if (e?.name === 'AbortError') return;
      setErr(e?.message || 'تعذر تحميل البيانات');
    } finally {
      if (!signal.aborted) setLoading(false);
    }
  };

  const shownExpenses: any[] = (data?.expenses || []).filter((e: any) =>
    (!fCat || e.category === fCat) && (!fText || matchesSearch(e.description, fText))
    && (!fNoDrawer || (e.payment_method === 'cash' && !e.shift_id)));
  const shownTotal = shownExpenses.reduce((a: number, e: any) => a + Number(e.amount || 0), 0);
  const exportCsv = async () => {
    // the page holds only the newest 100 expenses: when the period has more, the CSV asks for all of them
    let source: any[] = data?.expenses || [];
    if ((data?.expenses_count ?? 0) > source.length) {
      try {
        const qs = new URLSearchParams({ days: String(days) });
        if (dFrom) qs.set('date_from', dFrom);
        if (dTo) qs.set('date_to', dTo);
        if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
        source = (await apiRequest(`/api/finance/expenses?${qs.toString()}`)).expenses || source;
      } catch (e: any) {
        setErr(e?.message || 'تعذر تحميل البيانات');
        return;
      }
    }
    const rowsToExport = source.filter((e: any) =>
      (!fCat || e.category === fCat) && (!fText || matchesSearch(e.description, fText)));
    const rows = [['date', 'branch', 'category', 'description', 'method', 'amount'].join(',')].concat(
      rowsToExport.map((e: any) => [e.expense_date, e.branch_name_en, e.category, e.description, e.payment_method, e.amount].map(csvCell).join(',')));
    const blob = new Blob(['\ufeff' + rows.join('\n')], { type: 'text/csv;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = 'expenses.csv'; a.click(); URL.revokeObjectURL(a.href);
  };

  useEffect(() => {
    load();
  }, [days, selectedBranchId, dFrom, dTo, tick]);

  const handleDelete = async (id: number) => {
    if (!window.confirm(lang === 'ar' ? 'حذف المصروف؟' : 'Delete this expense?')) return;
    try {
      await apiRequest(`/api/finance/expenses/${id}`, { method: 'DELETE' });
      notify(lang === 'ar' ? 'تم الحذف' : 'Expense deleted');
      load();
    } catch (err: any) {
      notify(err?.code === 'period_closed' ? (lang === 'ar' ? 'الشهر المحاسبي ده مقفول. أعد فتحه من دفتر الأستاذ (قفل الشهور) الأول.' : 'This accounting month is closed. Reopen it in the Ledger (Month close) first.') : err.message, 'error');
    }
  };

  const exportFinancialPdf = async () => {
    const qs = new URLSearchParams({ report_type: 'financial', fmt: 'pdf', lang });
    // the PDF covers the same period as the summary on screen (the server defaults to everything otherwise)
    const ymd = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    if (dFrom && dTo) { qs.set('date_from', dFrom); qs.set('date_to', dTo); }
    else {
      // same fill-in as the server's summary: a missing To is today, a missing From is `days` back from To
      const end = dTo ? new Date(`${dTo}T12:00:00`) : new Date();
      const start = dFrom ? new Date(`${dFrom}T12:00:00`) : new Date(end);
      if (!dFrom) start.setDate(end.getDate() - (days - 1));
      qs.set('date_from', ymd(start)); qs.set('date_to', ymd(end));
    }
    if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
    try {
      await apiDownload(`/api/reports/export?${qs.toString()}`, 'financial_report.pdf');
    } catch (err: any) {
      notify(err?.code === 'period_closed' ? (lang === 'ar' ? 'الشهر المحاسبي ده مقفول. أعد فتحه من دفتر الأستاذ (قفل الشهور) الأول.' : 'This accounting month is closed. Reopen it in the Ledger (Month close) first.') : err.message, 'error');
    }
  };

  // The branch the expense form shows: the one picked, else the selected branch, else the first one in the list.
  const expBranchId = branches.some((b) => b.id === expForm.branch_id) ? expForm.branch_id : selectedBranchId || branches[0]?.id || 0;

  // The drawers this branch has open right now. One open drawer is preselected because there is nothing to choose;
  // two or more and the person has to name the one the cash left, or the expense is booked against no drawer at all.
  useEffect(() => {
    let alive = true;
    const bid = expBranchId || selectedBranchId || user?.branch_id || 0;
    (async () => {
      if (!bid) return;
      try {
        const rows = await apiRequest<any[]>(`/api/shifts?branch_id=${bid}&limit=50`);
        if (!alive) return;
        const open = (rows || []).filter((s: any) => s.status === 'open');
        setDrawers(open);
        setExpForm((f) => (open.length === 1 && !f.shift_id ? { ...f, shift_id: String(open[0].id) } : f));
      } catch {
        if (alive) setDrawers([]);
      }
    })();
    return () => { alive = false; };
  }, [expBranchId, selectedBranchId, user?.branch_id, tick]);

  const expenseKeys = useRef<Record<string, string>>({});
  const handleAddExpense = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!expForm.description.trim()) {
      notify(tr('Write a description for the expense.', 'اكتب وصف للمصروف.'), 'error');
      return;
    }
    const amount = parseMoney(expForm.amount);
    if (amount == null || !Number.isFinite(amount) || Math.round(amount * 100) < 1) {
      notify(tr('Enter an amount of 0.01 or more.', 'اكتب مبلغ صحيح (0.01 أو أكتر).'), 'error');
      return;
    }
    await guard(async () => {
      setSaving(true);
      try {
        // A cash expense with more than one drawer open has to say which drawer it left: otherwise the day's books
        // carry "cash expenses outside any shift" with no expense and no person behind the number (#1990).
        if (expForm.payment_method === 'cash' && !expForm.shift_id) {
          // cash leaves a drawer. The owner may send it to the safe on purpose; anyone else must name a drawer,
          // and with no drawer open there is nothing to name - the server refuses it too (#1990).
          if (!isOwnerRole(user?.role)) {
            notify(tr('No open drawer to book this cash against. Open a shift first, or let the owner record it from the safe.',
                      'مفيش درج مفتوح يتسجل عليه الكاش ده. افتح شيفت الأول، أو خلّي المالك يسجلها من الخزنة.'), 'error');
            setSaving(false);
            return;
          }
          if (drawers.length > 1) {
            notify(tr('More than one drawer is open. Choose the drawer this cash came out of.',
                      'في أكتر من درج مفتوح. اختار الدرج اللي اتدفع منه الكاش.'), 'error');
            setSaving(false);
            return;
          }
        }
        const body = JSON.stringify({
          ...expForm,
          branch_id: expBranchId,
          amount,
          shift_id: expForm.payment_method === 'cash' && expForm.shift_id ? Number(expForm.shift_id) : null,
        });
        // a retry after a dropped connection carries the same key, so the server never records the expense twice
        await apiRequest('/api/finance/expenses', { method: 'POST', headers: { 'Idempotency-Key': retryKeyFor(expenseKeys.current, body) }, body });
        delete expenseKeys.current[body];
        notify(tr('Expense recorded', 'تم تسجيل المصروف'));
        setExpForm({ ...expForm, description: '', amount: '500', shift_id: drawers.length === 1 ? String(drawers[0].id) : '' });
        load();
      } catch (err: any) {
        notify(err?.code === 'period_closed' ? (lang === 'ar' ? 'الشهر المحاسبي ده مقفول. أعد فتحه من دفتر الأستاذ (قفل الشهور) الأول.' : 'This accounting month is closed. Reopen it in the Ledger (Month close) first.') : err.message, 'error');
      } finally {
        setSaving(false);
      }
    });
  };

  const pnl = data?.pnl || {};
  const ar = lang === 'ar';
  const tr = (en: string, arText: string) => (ar ? arText : en);
  const M = (v?: number | null) => money(v);
  const P = (v?: number | null) => formatPct(v, lang);
  const catLabel: Record<string, [string, string]> = { rent: ['Rent', 'إيجار'], utilities: ['Utilities', 'مرافق وكهرباء'], salaries: ['Salaries', 'مرتبات'], maintenance: ['Maintenance', 'صيانة'], marketing: ['Marketing', 'تسويق'], other: ['Other', 'أخرى'], purchase: ['Purchases', 'مشتريات'], backup: ['Backup', 'نسخ احتياطي'], supplies: ['Supplies', 'مستلزمات'], transport: ['Transport', 'مواصلات وتوصيل'] };
  const methodLabel: Record<string, [string, string]> = { cash: ['Cash', 'كاش'], bank: ['Bank', 'بنك'], bank_transfer: ['Bank transfer', 'تحويل بنكي'], instapay: ['InstaPay', 'إنستاباي'], card: ['Card', 'كارت'], wallet: ['Wallet', 'محفظة'], credit: ['Credit', 'آجل'] };
  const lab = (m: Record<string, [string, string]>, k: string) => (m[k] ? tr(m[k][0], m[k][1]) : k);

  const [view, setView] = useState<'all' | 'closing' | 'pnl' | 'expenses' | 'einvoice'>('all');
  const showSec = (id: 'closing' | 'pnl' | 'expenses') => view === 'all' || view === id;
  const expensesBox = useRef<HTMLDivElement | null>(null);
  // One day, cash, no drawer: the same rows the closing figure counted. The ledger is below the closing on the
  // same screen, so the link moves the view and brings the list into sight instead of leaving the person to scroll.
  const showOutsideShiftExpenses = (day: string) => {
    setView('expenses');
    setFNoDrawer(true);
    setDFrom(day);
    setDTo(day);
    // jsdom and older browsers have no scrollIntoView: the filter is the point, the scroll is the courtesy
    requestAnimationFrame(() => expensesBox.current?.scrollIntoView?.({ behavior: 'smooth', block: 'start' }));
  };

  return (
    <div className="space-y-6">
      {/* Quick View Tabs (defaults to All so all financial sections remain immediately accessible) */}
      <div className="bg-white rounded-2xl border border-slate-200 p-2 flex flex-wrap gap-1.5" role="tablist" aria-label={tr('Finance sections', 'أقسام الإدارة المالية')}>
        {([
          { id: 'all', ar: 'عرض الكل', en: 'Overview' },
          { id: 'closing', ar: 'الإغلاق اليومي', en: 'Daily Closing' },
          { id: 'pnl', ar: 'الأرباح والخسائر', en: 'P&L & Charts' },
          { id: 'expenses', ar: 'المصروفات', en: 'Expenses' },
          { id: 'einvoice', ar: 'الفاتورة الإلكترونية', en: 'E-invoice' },
        ] as const).filter((tabItem) => tabItem.id !== 'einvoice' || isOwnerRole(user?.role)).map((tabItem) => (
          <button
            key={tabItem.id}
            type="button"
            role="tab"
            aria-selected={view === tabItem.id}
            onClick={() => setView(tabItem.id)}
            className={`px-3.5 py-2 rounded-xl text-xs font-bold transition cursor-pointer whitespace-nowrap ${
              view === tabItem.id ? 'bg-teal-700 text-white shadow-sm' : 'text-slate-600 hover:bg-slate-100'
            }`}
          >
            {ar ? tabItem.ar : tabItem.en}
          </button>
        ))}
      </div>

      {showSec('closing') && <DailyClosing onShowOutsideShiftExpenses={showOutsideShiftExpenses} />}
      {err && <LoadError onRetry={retry} />}
      {!err && loading && !data && <SkeletonList label={ar ? 'جاري تحميل المالية' : 'Loading finance'} />}
      {showSec('pnl') && (
      <>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-xl bg-white border border-slate-200 p-1">
          {[7, 30, 90, 365].map((d) => (
            <button
              key={d}
              onClick={() => { setDays(d); setDFrom(''); setDTo(''); }}
              className={`px-3.5 py-1.5 min-h-10 rounded-lg text-xs font-bold cursor-pointer ${
                days === d ? 'bg-teal-700 text-white' : 'text-slate-600'
              }`}
            >
              {ar ? `${d} يوم` : `${d}d`}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2 text-xs">
          <input type="date" aria-label={lang === 'ar' ? 'من تاريخ' : 'From date'} value={dFrom} onChange={(e) => setDFrom(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white" />
          <span className="text-slate-400">{lang === 'ar' ? 'إلى' : 'to'}</span>
          <input type="date" aria-label={lang === 'ar' ? 'إلى تاريخ' : 'To date'} value={dTo} onChange={(e) => setDTo(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white" />
        </div>
        <button
          onClick={exportFinancialPdf}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 min-h-10 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer"
        >
          <FileDown className="w-4 h-4" />
          {lang === 'ar' ? 'تصدير التقرير المالي PDF' : 'Financial PDF'}
        </button>
      </div>

      {/* the cards below are a cash-basis window; the P&L tab beside them is the accrual month, so name the window */}
      {data?.date_from && data?.date_to && (
        <p
          role="note"
          aria-label={tr('Report period (cash basis)', 'فترة التقرير (أساس نقدي)')}
          className="text-[11px] text-slate-500"
        >
          {tr(
            `Period: ${formatDate(data.date_from, lang)} to ${formatDate(data.date_to, lang)}, cash basis (money received and paid in this window, not accrual). The P&L tab is the accrual month.`,
            `الفترة: من ${formatDate(data.date_from, lang)} إلى ${formatDate(data.date_to, lang)}، أساس نقدي (النقدية الداخلة والخارجة في الفترة، مش استحقاق). تبويب الأرباح والخسائر بالاستحقاق الشهري.`,
          )}
        </p>
      )}

      {/* P&L Cards */}
      <div className="grid grid-cols-2 xl:grid-cols-4 gap-4">
        <div className="bg-white p-4 rounded-2xl border border-slate-200">
          <div className="text-xs font-semibold text-slate-500">{lang === 'ar' ? 'إجمالي الإيرادات' : 'Gross Revenue'}</div>
          <div className="text-xl sm:text-2xl font-extrabold text-slate-900 mt-1">{M(pnl.revenue)}</div>
          <div className="text-[11px] text-slate-400">{tr('COGS', 'تكلفة البضاعة')}: {M(pnl.cogs)}</div>
        </div>
        <div className="bg-white p-4 rounded-2xl border border-slate-200">
          <div className="text-xs font-semibold text-slate-500">{lang === 'ar' ? 'إجمالي الربح' : 'Gross Profit'}</div>
          <div className="text-xl sm:text-2xl font-extrabold text-teal-700 mt-1">{M(pnl.gross_profit)}</div>
          <div className="text-[11px] text-teal-600 font-semibold">{tr('Margin', 'الهامش')}: {P(pnl.gross_margin_pct)}</div>
        </div>
        <div className="bg-white p-4 rounded-2xl border border-slate-200">
          <div className="text-xs font-semibold text-slate-500">{lang === 'ar' ? 'المصروفات التشغيلية' : 'Operating Expenses'}</div>
          <div className="text-xl sm:text-2xl font-extrabold text-amber-700 mt-1">{M(pnl.operating_expenses)}</div>
          <div className="text-[11px] text-slate-400">{tr('Payroll/mo', 'المرتبات شهريا')}: {M(pnl.monthly_payroll_commitment)}</div>
        </div>
        <div className="bg-white p-4 rounded-2xl border border-slate-200">
          <div className="text-xs font-semibold text-slate-500">{lang === 'ar' ? 'صافي الربح' : 'Net Profit (P&L)'}</div>
          <div className={`text-xl sm:text-2xl font-extrabold mt-1 ${(pnl.net_profit || 0) >= 0 ? 'text-emerald-700' : 'text-rose-600'}`}>
            {M(pnl.net_profit)}
          </div>
          <div className="text-[11px] text-rose-600">{tr('Supplier debts', 'مديونية الموردين')}: {M(pnl.supplier_debts)}</div>
        </div>
      </div>

      <div className="grid grid-cols-2 xl:grid-cols-4 gap-4 text-xs">
        <div className="bg-white p-3 rounded-2xl border border-slate-200">
          <div className="font-semibold text-slate-500">{lang === 'ar' ? 'هامش صافي الربح' : 'Net margin'}</div>
          <div className="text-lg font-extrabold mt-1">{P(pnl.net_margin_pct)}</div>
        </div>
        <div className="bg-white p-3 rounded-2xl border border-slate-200">
          <div className="font-semibold text-slate-500">{lang === 'ar' ? 'مرتبات لم تسجل في الفترة' : 'Payroll not recorded'}</div>
          <div className="text-lg font-extrabold mt-1 text-amber-700">{M(pnl.payroll_not_recorded)}</div>
          <div className="text-slate-400">{lang === 'ar' ? 'مقدرة ومحسومة في الصافي. قبلها: ' : 'Estimated, already deducted in net profit. Before it: '}{M(pnl.net_profit_before_estimated_payroll)}</div>
        </div>
        <div className="bg-white p-3 rounded-2xl border border-slate-200">
          <div className="font-semibold text-slate-500">{lang === 'ar' ? 'دفعات الموردين' : 'Supplier payments'}</div>
          <div className="text-lg font-extrabold mt-1">{M(pnl.supplier_payments_out)}</div>
          <div className="text-slate-400">{lang === 'ar' ? 'مش بتتخصم من الربح (التكلفة محسوبة في تكلفة البضاعة)' : 'Not deducted from profit (cost is in COGS)'}</div>
        </div>
        <div className="bg-white p-3 rounded-2xl border border-slate-200">
          <div className="font-semibold text-slate-500">{lang === 'ar' ? 'صافي حركة النقدية' : 'Net cash movement'}</div>
          <div className={`text-lg font-extrabold mt-1 ${(pnl.cash_net || 0) >= 0 ? 'text-emerald-700' : 'text-rose-600'}`}>{M(pnl.cash_net)}</div>
        </div>
      </div>

      {(data?.branches || []).length > 0 && (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
          <div className="p-4 border-b border-slate-100 font-bold text-sm">{lang === 'ar' ? 'ربح كل فرع' : 'Profit by branch'}</div>
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500">
              <tr>
                <th scope="col" className="px-4 py-3 text-start">{lang === 'ar' ? 'الفرع' : 'Branch'}</th>
                <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'الإيراد' : 'Revenue'}</th>
                <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'إجمالي الربح' : 'Gross'}</th>
                <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'المصروفات' : 'Expenses'}</th>
                <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'الصافي' : 'Net'}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.branches.map((b: any) => (
                <tr key={b.branch_id}>
                  <td className="px-4 py-2.5 text-xs font-medium whitespace-nowrap">{pick(b.name_en, b.name_ar)}</td>
                  <td className="px-4 py-2.5 text-end whitespace-nowrap">{M(b.revenue)}</td>
                  <td className="px-4 py-2.5 text-end whitespace-nowrap">{M(b.gross_profit)}</td>
                  <td className="px-4 py-2.5 text-end whitespace-nowrap">{M(b.expenses)}</td>
                  <td className="px-4 py-2.5 text-end font-bold whitespace-nowrap">{M(b.net_profit)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      </>
      )}

      {/* Charts + Add Expense */}
      {(showSec('pnl') || showSec('expenses')) && (
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-6">
        {showSec('pnl') && (
        <div className={`${showSec('expenses') ? 'xl:col-span-2' : 'xl:col-span-3'} bg-white rounded-2xl border border-slate-200 p-5`}>
          <h3 className="font-bold text-slate-900 mb-4">{lang === 'ar' ? 'المبيعات حسب طريقة الدفع' : 'Sales by payment method'}</h3>
          <div className="h-64" dir="ltr">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={(data?.payment_methods || []).map((m: any) => ({ ...m, method: lab(methodLabel, m.method) }))}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="method" tick={{ fontSize: 12 }} />
                <YAxis tick={{ fontSize: 11 }} tickFormatter={(v: number) => formatNum(v, lang)} />
                <Tooltip />
                <Bar dataKey="amount" fill="#0f766e" radius={[8, 8, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
        )}

        {showSec('expenses') && (
        <div className={`${showSec('pnl') ? '' : 'xl:col-span-3 max-w-xl'} bg-white rounded-2xl border border-slate-200 p-5`}>
          <h3 className="font-bold text-slate-900 mb-3 flex items-center gap-2">
            <Plus className="w-4 h-4 text-teal-700" />
            {lang === 'ar' ? 'تسجيل مصروف جديد' : 'Record Operating Expense'}
          </h3>
          <form onSubmit={handleAddExpense} className="space-y-3 text-sm">
            <select aria-label={tr('Branch', 'الفرع')} value={expBranchId} onChange={(e) => setExpForm({ ...expForm, branch_id: Number(e.target.value) })} className="w-full px-3 py-2 rounded-xl border border-slate-200 bg-white">
              {branches.map((b) => <option key={b.id} value={b.id}>{pick(b.name_en, b.name_ar)}</option>)}
            </select>
            <select aria-label={tr('Category', 'التصنيف')} value={expForm.category} onChange={(e) => setExpForm({ ...expForm, category: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-slate-200 bg-white">
              <option value="rent">{tr('Rent', 'إيجار')}</option>
              <option value="utilities">{tr('Utilities & Electricity', 'مرافق وكهرباء')}</option>
              <option value="salaries">{tr('Employee Salaries', 'مرتبات الموظفين')}</option>
              <option value="maintenance">{tr('Maintenance', 'صيانة')}</option>
              <option value="marketing">{tr('Marketing', 'تسويق')}</option>
              <option value="other">{tr('Other', 'أخرى')}</option>
            </select>
            <input maxLength={255} required aria-label={tr('Description', 'الوصف')} placeholder={tr('Description *', 'الوصف *')} value={expForm.description} onChange={(e) => setExpForm({ ...expForm, description: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-slate-200" />
            <div className="grid grid-cols-2 gap-2">
              <input maxLength={16} inputMode="decimal" required aria-label={tr('Amount', 'المبلغ')} type="text" value={expForm.amount} onChange={(e) => setExpForm({ ...expForm, amount: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <select aria-label={tr('Payment method', 'طريقة الدفع')} value={expForm.payment_method} onChange={(e) => setExpForm({ ...expForm, payment_method: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200 bg-white">
                <option value="cash">{tr('Cash', 'كاش')}</option>
                <option value="bank_transfer">{tr('Bank Transfer', 'تحويل بنكي')}</option>
                <option value="bank">{tr('Bank', 'بنك')}</option>
                <option value="instapay">InstaPay</option>
              </select>
            </div>
            {expForm.payment_method === 'cash' && (
              <select aria-label={tr('Drawer', 'الدرج')} value={expForm.shift_id} onChange={(e) => setExpForm({ ...expForm, shift_id: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-slate-200 bg-white">
                <option value="">{isOwnerRole(user?.role)
                  ? tr('No drawer (the safe)', 'بدون درج (الخزنة)')
                  : tr('Choose the drawer the cash came from', 'اختار الدرج اللي اتدفع منه')}</option>
                {drawers.map((s) => (
                  <option key={s.id} value={String(s.id)}>{`#${s.id} — ${s.responsible || s.opened_by || ''}`.trim()}</option>
                ))}
              </select>
            )}
            <button type="submit" disabled={saving} className="w-full py-2.5 rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-60 text-white text-xs font-bold cursor-pointer">
              {lang === 'ar' ? 'حفظ المصروف' : 'Save Expense'}
            </button>
          </form>
        </div>
        )}
      </div>
      )}

      {/* Expenses Ledger */}
      {showSec('expenses') && (
      <div ref={expensesBox} className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
        <div className="p-4 border-b border-slate-100 flex flex-wrap items-center gap-2 text-sm">
          <span className="font-bold me-auto">{lang === 'ar' ? 'سجل المصروفات' : 'Expenses Ledger'}</span>
          <select aria-label={pick('category filter', 'تصفية التصنيف')} value={fCat} onChange={(e) => setFCat(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs">
            <option value="">{tr('All categories', 'كل البنود')}</option>
            {['rent', 'utilities', 'salaries', 'maintenance', 'marketing', 'other', 'purchase', 'backup'].map((c) => <option key={c} value={c}>{lab(catLabel, c)}</option>)}
          </select>
          <input aria-label={tr('Search description', 'بحث في الوصف')} value={fText} onChange={(e) => setFText(e.target.value)} placeholder={tr('Search description', 'بحث في الوصف')} className="px-2 py-1.5 rounded-lg border border-slate-200 text-xs" />
          {fNoDrawer && (
            <button
              type="button"
              onClick={() => { setFNoDrawer(false); setDFrom(''); setDTo(''); }}
              title={tr('Clear this filter', 'مسح الفلتر ده')}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-amber-300 bg-amber-50 text-xs font-bold text-amber-900 cursor-pointer"
            >
              {tr('Cash with no drawer', 'كاش بدون درج')} ✕
            </button>
          )}
          <span className="text-xs text-slate-500">{tr('Shown total', 'إجمالي المعروض')}: <b className="text-rose-600">{M(shownTotal)}</b></span>
          <button onClick={exportCsv} className="px-3 py-1.5 min-h-10 rounded-lg border border-slate-200 text-xs font-bold cursor-pointer">CSV</button>
        </div>
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-xs text-slate-500 uppercase">
            <tr>
              <th scope="col" className="px-4 py-3 text-start">{tr('Date', 'التاريخ')}</th>
              <th scope="col" className="px-4 py-3 text-start">{tr('Branch', 'الفرع')}</th>
              <th scope="col" className="px-4 py-3 text-start">{tr('Category', 'البند')}</th>
              <th scope="col" className="px-4 py-3 text-start">{tr('Description', 'الوصف')}</th>
              <th scope="col" className="px-4 py-3 text-start">{tr('Method', 'الدفع')}</th>
              <th scope="col" className="px-4 py-3 text-start">{tr('Drawer', 'الدرج')}</th>
              <th scope="col" className="px-4 py-3 text-end">{tr('Amount', 'المبلغ')}</th>
              <th scope="col" className="px-4 py-3"></th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {!loading && !err && shownExpenses.length === 0 && (
              <tr><td colSpan={99} className="px-4 py-8 text-center text-slate-400 text-xs">
                {fCat || fText || fNoDrawer ? (
                  <>
                    <div>{tr('No expenses match this filter', 'مفيش مصروفات مطابقة للفلتر ده')}</div>
                    <button type="button" onClick={() => { setFCat(''); setFText(''); setFNoDrawer(false); setDFrom(''); setDTo(''); }} className="mt-2 px-3 py-1.5 rounded-lg border border-slate-200 text-xs font-bold text-slate-600 cursor-pointer">{tr('Clear filter', 'مسح الفلتر')}</button>
                  </>
                ) : (data?.expenses?.length ? tr('No expenses in this period', 'مفيش مصروفات في الفترة دي') : tr('No expenses recorded yet. Add the first one from the form above.', 'لسه مفيش مصروفات في الفترة دي. سجّل أول مصروف من النموذج.'))}
              </td></tr>
            )}
            {shownExpenses.map((e: any) => (
              <tr key={e.id}>
                <td className="px-4 py-2.5 text-xs text-slate-500 whitespace-nowrap">{formatDate(e.expense_date, lang)}</td>
                <td className="px-4 py-2.5 text-xs whitespace-nowrap">{ar ? (branches.find((b) => b.id === e.branch_id)?.name_ar || e.branch_name_en) : e.branch_name_en}</td>
                <td className="px-4 py-2.5"><span className="px-2 py-0.5 rounded-full bg-slate-100 text-[11px] font-bold uppercase">{lab(catLabel, e.category)}</span></td>
                <td className="px-4 py-2.5 text-xs font-medium">{e.description}</td>
                <td className="px-4 py-2.5 text-xs uppercase whitespace-nowrap">{lab(methodLabel, e.payment_method)}</td>
                <td className="px-4 py-2.5 text-xs whitespace-nowrap tabular-nums">{e.shift_id ? `#${e.shift_id}` : tr('no drawer', 'بدون درج')}</td>
                <td className="px-4 py-2.5 text-end font-bold text-rose-600 whitespace-nowrap">{M(e.amount)}</td>
                <td className="px-4 py-2.5 text-end"><button onClick={() => handleDelete(e.id)} className="text-[11px] font-bold text-rose-600 cursor-pointer">{lang === 'ar' ? 'حذف' : 'Delete'}</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      )}
      {view === 'einvoice' && isOwnerRole(user?.role) && <EInvoicePanel />}
    </div>
  );
};

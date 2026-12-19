import React, { useEffect, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { localizeDigits } from '@/shared/i18n/i18n';
import { useAbortSignal } from '@/shared/hooks/useAbortSignal';
import { LoadError } from '@/shared/ui/LoadError';
import { SkeletonList } from '@/shared/ui/Skeleton';
import { PayslipButton } from '@/modules/hr/components/PayslipButton';
import { MonthField } from '@/shared/ui/MonthField';

interface Emp { user_id: number; name_en: string; name_ar: string; net_pay: number; paid: boolean; paid_amount: number | null; paid_at: string | null }
interface Run { month: string; locked?: boolean; unpaid_after_lock?: number; employees: Emp[]; total_net: number; total_paid: number; unpaid_count: number; unpaid_total: number; no_pay_count?: number; no_pay_advance_count?: number; no_pay_nothing_due_count?: number; no_pay_employees?: { user_id: number; name_en: string; name_ar: string; net_pay: number; reason?: 'advance' | 'nothing_due' }[]; insurance_employer_missing_count?: number; insurance_employer_missing?: { user_id: number; name_en: string; name_ar: string }[] }

const lastMonth = () => { const d = new Date(); d.setDate(1); d.setMonth(d.getMonth() - 1); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`; };

/** Owner-only payroll run: net pay per employee, and one button that pays everyone still unpaid. An open month reads live
 *  figures and can be paid mid-month; a locked month reads its frozen figures and names what stayed unpaid on it. */
export const PayrollRunPage: React.FC = () => {
  const { pick, money, notify, lang } = useApp();
  const nextSignal = useAbortSignal();
  const [month, setMonth] = useState(lastMonth());
  const [method, setMethod] = useState('bank_transfer');
  const [data, setData] = useState<Run | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [notLocked, setNotLocked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(month)) return;
    const signal = nextSignal();
    (async () => {
      try {
        setLoading(true); setErr(''); setNotLocked(false);
        setData(await apiRequest(`/api/payroll/run?month=${month}`, { signal }));
      } catch (e: any) {
        if (e?.name === 'AbortError') return;
        setData(null);
        if (e?.code === 'payroll_month_not_locked') setNotLocked(true);
        else setErr(e?.message || pick('Could not load the data.', 'تعذر تحميل البيانات'));
      } finally {
        if (!signal.aborted) setLoading(false);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [month, tick]);

  const pay = async () => {
    if (!data || busy || data.unpaid_count === 0) return;
    if (!window.confirm(pick(`Pay ${data.unpaid_count} employees, ${money(data.unpaid_total)} in total, for ${month}?`, `دفع مرتبات ${data.unpaid_count} موظف بإجمالي ${money(data.unpaid_total)} عن شهر ${month}؟`))) return;
    setBusy(true);
    try {
      const r = await apiRequest('/api/payroll/run', { method: 'POST', body: JSON.stringify({ month, payment_method: method }) });
      notify(pick(`Paid ${r.paid_now} employees (${money(r.total_paid_now)})`, `تم دفع ${r.paid_now} موظف (${money(r.total_paid_now)})`));
      setData(r);
    } catch (e: any) {
      notify(e?.code === 'period_closed'
        ? pick('This accounting month is closed. Reopen it in the Ledger (Month close) first.', 'الشهر المحاسبي ده مقفول. أعد فتحه من دفتر الأستاذ (قفل الشهور) الأول.')
        : (e?.message || pick('Payment failed.', 'فشل الدفع.')), 'error');
    } finally { setBusy(false); }
  };

  const th = 'px-4 py-2.5 text-start text-xs font-bold text-slate-500';
  const td = 'px-4 py-2.5 text-xs tabular-nums';
  return (
    <div className="space-y-4" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
      <h1 className="text-xl font-extrabold text-slate-800">{pick('Payroll run', 'صرف المرتبات')}</h1>
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-xs text-slate-600">{pick('Month', 'الشهر')}
          <MonthField value={month} onChange={(v) => setMonth(v)} className="block px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs" />
        </label>
        <label className="text-xs text-slate-600">{pick('Pay by', 'طريقة الدفع')}
          <select value={method} onChange={(e) => setMethod(e.target.value)} className="block px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs">
            <option value="bank_transfer">{pick('Bank transfer', 'تحويل بنكي')}</option>
            <option value="cash">{pick('Cash', 'كاش')}</option>
            <option value="instapay">{pick('InstaPay', 'إنستاباي')}</option>
            <option value="wallet">{pick('Wallet', 'محفظة')}</option>
            <option value="card">{pick('Card', 'كارت')}</option>
          </select>
        </label>
        <button type="button" onClick={pay} disabled={busy || !data || data.unpaid_count === 0}
          className="px-4 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer disabled:opacity-50">
          {pick('Pay unpaid employees', 'صرف المتبقي')}
        </button>
        {data && <PayslipButton month={month} />}
      </div>
      {err ? <LoadError onRetry={() => setTick((t) => t + 1)} /> : loading ? <SkeletonList rows={5} label={pick('Loading payroll', 'جاري تحميل المرتبات')} /> : notLocked ? (
        <p className="text-sm text-slate-600 bg-amber-50 border border-amber-200 rounded-xl p-4">
          {pick('This month is not locked yet. Lock the payroll month in Hours first, then come back to pay.', 'الشهر ده لسه متقفلش. اقفل شهر المرتبات من صفحة الساعات الأول وبعدين ارجع للصرف.')}
        </p>
      ) : data && (data.employees.length === 0 ? (
        <p className="text-sm text-slate-500 p-6 text-center">{pick('No employees in this month\'s payroll.', 'لا يوجد موظفون في مرتبات الشهر ده.')}</p>
      ) : (
        <div className="space-y-3">
          <div className="text-xs font-bold text-slate-700 flex gap-4 flex-wrap">
            <span>{pick('Total net', 'إجمالي الصافي')}: {money(data.total_net)}</span>
            <span>{pick('Paid', 'المدفوع')}: {money(data.total_paid)}</span>
            {data.locked ? (
              // the month is locked: what is left is not "still to pay" on a moving sheet, it is a named due on that month
              <span data-testid="unpaid-after-lock">{pick('Unpaid, still due on this month', 'مستحق غير مدفوع على الشهر ده')}: {money(data.unpaid_after_lock ?? data.unpaid_total)} ({data.unpaid_count})</span>
            ) : (
              <span>{pick('Still to pay', 'المتبقي')}: {money(data.unpaid_total)} ({data.unpaid_count})</span>
            )}
          </div>
          {data.locked === false && (
            <div data-testid="payroll-open-month" className="text-xs rounded-xl bg-sky-50 border border-sky-200 text-sky-800 p-3">
              {pick('This month is still open, so these figures are live: they move with attendance until the month is locked. You can pay now, and paying does not lock the month.', 'الشهر لسه مفتوح، والأرقام دي حيّة: بتتغير مع الحضور لحد ما تقفل الشهر. تقدر تصرف دلوقتي، والصرف مش بيقفل الشهر.')}
            </div>
          )}
          {(data.no_pay_advance_count ?? 0) > 0 && (
            <div role="note" className="text-xs rounded-xl bg-amber-50 border border-amber-200 text-amber-800 p-3">
              {pick(`${data.no_pay_advance_count} employee(s) have nothing to pay this month because advance installments cover their pay: `,
                `${data.no_pay_advance_count} موظف مفيش لهم مرتب يتدفع الشهر ده لأن أقساط السلف بتغطي مرتبهم: `)}
              {(data.no_pay_employees ?? []).filter((e) => e.reason === 'advance').map((e) => pick(e.name_en, e.name_ar)).join(pick(', ', '، '))}
            </div>
          )}
          {(data.no_pay_nothing_due_count ?? 0) > 0 && (
            <div role="note" className="text-xs rounded-xl bg-slate-50 border border-slate-200 text-slate-700 p-3">
              {pick(`${data.no_pay_nothing_due_count} employee(s) have nothing to pay this month, and no advance is the reason: their row comes to zero on its own. Check their salary and schedule in Hours: `,
                `${localizeDigits(String(data.no_pay_nothing_due_count), 'ar')} موظف مفيش لهم مرتب يتدفع الشهر ده، ومفيش سلفة هي السبب: سطرهم طالع صفر لوحده. راجع مرتبهم وجدولهم في صفحة الساعات: `)}
              {(data.no_pay_employees ?? []).filter((e) => e.reason !== 'advance').map((e) => pick(e.name_en, e.name_ar)).join(pick(', ', '، '))}
            </div>
          )}
          {(data.insurance_employer_missing_count ?? 0) > 0 && (
            <div role="note" className="text-xs rounded-xl bg-amber-50 border border-amber-200 text-amber-800 p-3">
              {pick(`${data.insurance_employer_missing_count} employee(s) have no employer insurance percentage, so nothing is accrued for the employer's share on them: `,
                `${localizeDigits(String(data.insurance_employer_missing_count), 'ar')} موظف مش متحدد له نسبة تأمينات الشركة، فمفيش استحقاق لحصة الشركة عليه: `)}
              {(data.insurance_employer_missing ?? []).map((e) => pick(e.name_en, e.name_ar)).join(pick(', ', '، '))}
            </div>
          )}
          <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
            <table className="w-full">
              <thead className="bg-slate-50"><tr><th className={th}>{pick('Employee', 'الموظف')}</th><th className={th}>{pick('Net pay', 'صافي المرتب')}</th><th className={th}>{pick('Status', 'الحالة')}</th><th className={th}>{pick('Payslip', 'قسيمة المرتب')}</th></tr></thead>
              <tbody className="divide-y divide-slate-100">
                {data.employees.map((e) => (
                  <tr key={e.user_id}>
                    <td className="px-4 py-2.5 text-xs font-medium">{pick(e.name_en, e.name_ar)}</td>
                    <td className={td}>{money(e.net_pay)}</td>
                    <td className="px-4 py-2.5 text-xs">{e.paid ? pick('Paid', 'اتدفع') : e.net_pay > 0 ? pick('Unpaid', 'لم يُدفع') : pick('Nothing due', 'لا توجد مستحقات')}</td>
                    <td className="px-4 py-2.5 text-xs"><PayslipButton month={month} userId={e.user_id} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
    </div>
  );
};

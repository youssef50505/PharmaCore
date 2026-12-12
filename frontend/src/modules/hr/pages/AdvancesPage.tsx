import React, { useEffect, useRef, useState } from 'react';
import { HandCoins } from 'lucide-react';
import { apiRequest, retryKeyFor } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { useAbortSignal, useMountSignal } from '@/shared/hooks/useAbortSignal';
import { formatEGP, formatNum } from '@/shared/i18n/i18n';
import { formatMonthKey } from '@/shared/i18n/dateFormat';
import { parseMoney } from '@/shared/lib/countInput';
import { localIsoDate } from '@/shared/i18n/localDate';
import { DateField } from '@/shared/ui/DateField';

interface Installment { id: number; period: string; amount: number; status: 'due' | 'paid' | 'skipped'; skip_reason: string }
interface Advance {
  id: number; user_id: number; user_name_ar: string; user_name_en: string; amount: number; advance_date: string;
  note: string; installments: number; status: 'active' | 'settled' | 'cancelled'; outstanding: number; schedule: Installment[];
}
interface Balance { user_id: number; name_ar: string; name_en: string; advances: number; outstanding: number }

const STATUS_AR: Record<string, string> = { active: 'جارية', settled: 'مسددة', cancelled: 'ملغاة', due: 'مستحق', paid: 'اتخصم', skipped: 'متخطى' };
const STATUS_EN: Record<string, string> = { active: 'Active', settled: 'Settled', cancelled: 'Cancelled', due: 'Due', paid: 'Deducted', skipped: 'Skipped' };

export const AdvancesPage: React.FC = () => {
  const { lang, notify } = useApp();
  const nextSignal = useAbortSignal();
  const getMountSignal = useMountSignal();
  const ar = lang === 'ar';
  const st = (k: string) => (ar ? STATUS_AR[k] : STATUS_EN[k]) || k;
  const [users, setUsers] = useState<any[]>([]);
  const [advances, setAdvances] = useState<Advance[]>([]);
  const [balances, setBalances] = useState<Balance[]>([]);
  const [total, setTotal] = useState(0);
  const [form, setForm] = useState({ user_id: '', amount: '', installments: '3', advance_date: localIsoDate(), note: '', payment_method: 'cash' });
  const [busy, setBusy] = useState(false);

  const load = async () => {
    const signal = nextSignal();
    try {
      const [a, b] = await Promise.all([
        apiRequest<{ advances: Advance[] }>('/api/advances', { signal }),
        apiRequest<{ employees: Balance[]; total_outstanding: number }>('/api/advances/balances', { signal }),
      ]);
      setAdvances(a.advances);
      setBalances(b.employees);
      setTotal(b.total_outstanding);
    } catch (e: any) {
      if (e?.name === 'AbortError') return;
      notify(e.message, 'error');
    }
  };
  useEffect(() => {
    load();
    apiRequest<any[]>('/api/users', { signal: getMountSignal() }).then((u) => setUsers(u.filter((x) => x.is_active !== false))).catch((e) => { if (e?.name !== 'AbortError') setUsers([]); });
  }, []);

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true);
    try {
      await fn();
      notify(ok, 'success');
      await load();
    } catch (e: any) {
      notify(e.message, 'error');
    } finally {
      setBusy(false);
    }
  };

  const amountN = parseMoney(String(form.amount)) ?? 0;  // Arabic-Indic digits and Arabic separators are fine
  const installmentsN = parseMoney(String(form.installments)) ?? 0;
  const advanceKeys = useRef<Record<string, string>>({}); // a retry after a dropped connection reuses the key, so no second advance
  const create = () =>
    act(
      () => {
        const body = JSON.stringify({ user_id: Number(form.user_id), amount: amountN, installments: installmentsN, advance_date: form.advance_date, note: form.note, payment_method: form.payment_method });
        return apiRequest('/api/advances', { method: 'POST', headers: { 'Idempotency-Key': retryKeyFor(advanceKeys.current, body) }, body })
          .then(() => { delete advanceKeys.current[body]; setForm({ ...form, amount: '', note: '' }); });
      },
      ar ? 'تم تسجيل السلفة' : 'Advance recorded',
    );
  const skip = (a: Advance, period: string) => {
    const reason = window.prompt(ar ? 'سبب تخطي الشهر (اختياري)' : 'Reason for skipping (optional)') ?? '';
    return act(() => apiRequest(`/api/advances/${a.id}/skip`, { method: 'POST', body: JSON.stringify({ period, reason }) }), ar ? 'تم تخطي الشهر ونقل القسط لآخر الجدول' : 'Month skipped, installment moved to the end');
  };
  const cancel = (a: Advance) => {
    if (!window.confirm(ar ? 'إلغاء السلفة؟ المتبقي عليها هيتشال.' : 'Cancel this advance? The remaining balance is dropped.')) return;
    // The reason is stored on the advance (cancel_reason) and written into the audit log with the
    // balance that was dropped, so it has to come from the owner, not be sent as an empty string.
    const reason = window.prompt(ar ? 'سبب الإلغاء (اختياري)' : 'Reason for cancelling (optional)') ?? '';
    return act(() => apiRequest(`/api/advances/${a.id}/cancel`, { method: 'POST', body: JSON.stringify({ reason }) }), ar ? 'تم إلغاء السلفة' : 'Advance cancelled');
  };

  const valid = Number(form.user_id) > 0 && amountN > 0 && amountN <= 10_000_000 && Number.isInteger(installmentsN) && installmentsN >= 1 && installmentsN <= 60;
  const name = (a: { user_name_ar: string; user_name_en: string }) => (ar ? a.user_name_ar : a.user_name_en);

  return (
    <div className="space-y-5 max-w-5xl">
      <div>
        <h3 className="font-bold text-slate-900 flex items-center gap-2"><HandCoins className="w-5 h-5 text-teal-700" />{ar ? 'السلف والقروض' : 'Advances & Loans'}</h3>
        <p className="text-xs text-slate-500">{ar ? 'القسط الشهري بيتخصم في كشف المرتبات كبند منفصل. للمالك فقط.' : 'The monthly installment is deducted on the payroll sheet as its own line. Owner only.'}</p>
      </div>

      <div className="bg-white border border-slate-200 rounded-2xl p-4 grid gap-3 sm:grid-cols-5 items-end">
        <label className="text-xs text-slate-500 sm:col-span-2">{ar ? 'الموظف' : 'Employee'}
          <select aria-label={ar ? 'الموظف' : 'Employee'} value={form.user_id} onChange={(e) => setForm({ ...form, user_id: e.target.value })} className="block mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 text-sm">
            <option value="">{ar ? 'اختار موظف' : 'Choose'}</option>
            {users.map((u) => <option key={u.id} value={u.id}>{ar ? u.full_name_ar : u.full_name_en}</option>)}
          </select>
        </label>
        <label className="text-xs text-slate-500">{ar ? 'المبلغ' : 'Amount'}
          <input dir="ltr" inputMode="decimal" aria-label={ar ? 'المبلغ' : 'Amount'} type="text" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} className="block mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 text-sm" />
        </label>
        <label className="text-xs text-slate-500">{ar ? 'عدد الأقساط' : 'Installments'}
          <input dir="ltr" inputMode="numeric" aria-label={ar ? 'عدد الأقساط' : 'Installments'} type="text" value={form.installments} onChange={(e) => setForm({ ...form, installments: e.target.value })} className="block mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 text-sm" />
        </label>
        <label className="text-xs text-slate-500">{ar ? 'التاريخ' : 'Date'}
          <DateField ariaLabel={ar ? 'التاريخ' : 'Date'} value={form.advance_date} onChange={(v) => setForm({ ...form, advance_date: v })} className="block mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 text-sm" />
        </label>
        <label className="text-xs text-slate-500 sm:col-span-3">{ar ? 'ملاحظة' : 'Note'}
          <input maxLength={255} aria-label={ar ? 'ملاحظة' : 'Note'} value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} className="block mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 text-sm" />
        </label>
        <label className="text-xs text-slate-500">{ar ? 'اتصرفت من' : 'Paid from'}
          <select aria-label={ar ? 'اتصرفت من' : 'Paid from'} value={form.payment_method} onChange={(e) => setForm({ ...form, payment_method: e.target.value })} className="block mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 text-sm">
            <option value="cash">{ar ? 'الخزنة' : 'Cash drawer'}</option>
            <option value="bank_transfer">{ar ? 'تحويل بنكي' : 'Bank transfer'}</option>
          </select>
        </label>
        <button disabled={busy || !valid} onClick={create} className="px-4 py-2.5 min-h-10 rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-xs font-bold cursor-pointer">{ar ? 'تسجيل السلفة' : 'Record advance'}</button>
      </div>

      <div className="bg-white border border-slate-200 rounded-2xl p-4">
        <div className="flex justify-between items-center mb-2">
          <div className="font-bold text-sm">{ar ? 'المتبقي على كل موظف' : 'Outstanding per employee'}</div>
          <div className="text-xs text-slate-500">{ar ? 'الإجمالي' : 'Total'}: <b className="text-slate-900">{formatEGP(total, lang)}</b></div>
        </div>
        {balances.length === 0 ? <div className="text-xs text-slate-500">{ar ? 'لا توجد سلف جارية' : 'No active advances'}</div> : (
          <table className="w-full text-sm"><tbody>
            {balances.map((b) => (
              <tr key={b.user_id} className="border-t border-slate-100"><td className="py-2">{ar ? b.name_ar : b.name_en}</td><td className="text-slate-500 text-xs">{formatNum(b.advances, lang)} {ar ? 'سلفة' : 'advance(s)'}</td><td className="font-bold text-end">{formatEGP(b.outstanding, lang)}</td></tr>
            ))}
          </tbody></table>
        )}
      </div>

      {advances.map((a) => (
        <div key={a.id} className="bg-white border border-slate-200 rounded-2xl p-4" data-testid="advance-card">
          <div className="flex justify-between flex-wrap gap-2">
            <div><b>{name(a)}</b> <span className="text-xs text-slate-500">{a.advance_date}{a.note ? ` - ${a.note}` : ''}</span></div>
            <div className="text-xs"><span className="px-2 py-0.5 rounded-full bg-slate-100">{st(a.status)}</span> {formatEGP(a.amount, lang)} / {ar ? 'متبقي' : 'left'} <b>{formatEGP(a.outstanding, lang)}</b></div>
          </div>
          <div className="flex flex-wrap gap-2 mt-3">
            {a.schedule.map((i) => (
              <div key={i.id} className="text-xs border border-slate-200 rounded-xl px-3 py-2">
                <div className="font-bold">{formatMonthKey(i.period, lang)}</div>
                <div>{formatEGP(i.amount, lang)} <span className="text-slate-500">{st(i.status)}</span></div>
                {a.status === 'active' && i.status === 'due' && (
                  <button disabled={busy} onClick={() => skip(a, i.period)} className="mt-1 text-amber-700 underline cursor-pointer">{ar ? 'تخطي الشهر' : 'Skip month'}</button>
                )}
              </div>
            ))}
          </div>
          {a.status === 'active' && <button disabled={busy} onClick={() => cancel(a)} className="mt-3 text-xs text-red-700 underline cursor-pointer">{ar ? 'إلغاء السلفة' : 'Cancel advance'}</button>}
        </div>
      ))}
    </div>
  );
};

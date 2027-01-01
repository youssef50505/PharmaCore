import React, { useCallback, useEffect, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatEGP } from '@/shared/i18n/i18n';
import { localIsoDate } from '@/shared/i18n/localDate';
import { parseMoney } from '@/shared/lib/countInput';
import { DateField } from '@/shared/ui/DateField';

interface Payable { code: string; what: string; credited: number; settled: number; outstanding: number }
interface Settlement { id: number; amount: number; insurance: number; tax: number; employer: number; paid_at: string | null; payment_method: string; reference_no: string }

const NAMES: Record<string, [string, string]> = {
  '2200': ['Social insurance (employees)', 'تأمينات اجتماعية (الموظفين)'],
  '2210': ['Income tax', 'ضريبة كسب العمل'],
  '2220': ['Employer insurance share', 'حصة صاحب العمل'],
};
// the payable each row closes: a payment names its office, it is never spread over the three (#1319)
const AUTHORITY: Record<string, 'insurance' | 'tax' | 'employer'> = {
  '2200': 'insurance', '2210': 'tax', '2220': 'employer',
};
const ERROR_TEXT: Record<string, [string, string]> = {
  no_statutory_dues: ['Nothing is left to pay on this one.', 'لا يوجد باقي على الجهة دي.'],
  settlement_exceeds_balance: ['The amount is more than what is still owed.', 'المبلغ أكبر من الباقي المستحق.'],
  settlement_amount_too_small: ['Enter an amount of 0.01 or more.', 'اكتب مبلغ 0.01 أو أكتر.'],
  settlement_split_mismatch: ['The shares do not add up to the remittance amount.', 'مجموع الجهات مش مساوي لمبلغ التوريد.'],
  settlement_split_required: ['This remittance covers more than one office: say how much each one gets.', 'التوريد ده بيغطي أكتر من جهة: حدد كل جهة بكام.'],
  period_closed: ['That month is closed, so a payment dated in it cannot be recorded. Reopen it from the month close tab first.', 'الشهر ده مقفول، فمينفعش نسجل دفعة بتاريخ فيه. افتحه من تبويب قفل الشهور الأول.'],
};

const METHODS: [string, string][] = [['bank_transfer', 'تحويل بنكي'], ['cash', 'كاش'], ['cheque', 'شيك'], ['card', 'كارت'], ['wallet', 'محفظة']];

/** What the payroll owes the insurance and tax offices, paid one office at a time. */
export const StatutoryDuesPanel: React.FC = () => {
  const { lang } = useApp();
  const pick = (en: string, ar: string) => (lang === 'ar' ? ar : en);
  // a figure the server did not send is not 0.00: `v || 0` turns an absent amount into a zero and prints it with
  // the same confidence as a real one, so the reader cannot tell the two apart. Say the figure is missing.
  const money = (v: number | null | undefined) =>
    (v === null || v === undefined ? pick('not recorded', 'غير مسجل') : formatEGP(v, lang));
  const [rows, setRows] = useState<Payable[]>([]);
  const [total, setTotal] = useState(0);
  const [history, setHistory] = useState<Settlement[]>([]);
  const [paying, setPaying] = useState<string | null>(null);
  // one receipt that covers more than one office: each office's share is typed as the receipt shows it (#1900)
  const [split, setSplit] = useState(false);
  const [shares, setShares] = useState({ insurance: '', tax: '', employer: '' });
  const [form, setForm] = useState({ amount: '', paid_on: localIsoDate(new Date()), payment_method: 'bank_transfer', reference_no: '' });
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    try {
      const r = await apiRequest<any>('/api/ledger/statutory-dues');
      setRows(Array.isArray(r?.payables) ? r.payables : []);
      setTotal(Number(r?.total_outstanding || 0));
      setHistory(Array.isArray(r?.settlements) ? r.settlements : []);
      setErr('');
    } catch (e: any) {
      setErr(e?.message || pick('Could not load what is owed.', 'مش قادر أجيب المستحقات.'));
    } finally {
      setLoading(false);
    }
  }, [lang]);
  useEffect(() => { load(); }, [load]);

  const open = (code: string) => {
    setPaying(code);
    setMsg('');
    setErr('');
    // the amount box opens empty: the person paying types what the receipt says (#1868)
    setForm({ amount: '', paid_on: localIsoDate(new Date()), payment_method: 'bank_transfer', reference_no: '' });
  };

  const submit = async (code: string) => {
    const amount = parseMoney(form.amount);
    if (amount === null) {
      setErr(pick('Type the amount in digits, like 1596.00.', 'اكتب المبلغ بالأرقام، زي 1596.00.'));
      return;
    }
    setBusy(true);
    setErr('');
    try {
      await apiRequest('/api/ledger/statutory-dues/settlements', {
        method: 'POST',
        body: JSON.stringify({
          amount, authority: AUTHORITY[code], payment_method: form.payment_method,
          reference_no: form.reference_no, paid_on: form.paid_on,
        }),
      });
      setMsg(pick('Payment recorded.', 'تم تسجيل الدفعة.'));
      setPaying(null);
      await load();
    } catch (e: any) {
      const code2 = e?.code;
      const text = code2 && ERROR_TEXT[code2];
      setErr(text ? pick(text[0], text[1]) : (e?.message || pick('Could not record the payment.', 'مش قادر أسجل الدفعة.')));
    } finally {
      setBusy(false);
    }
  };

  // a blank line is an office that gets nothing from this receipt; only text that is not a number is refused
  const shareValue = (key: 'insurance' | 'tax' | 'employer') =>
    (shares[key].trim() === '' ? 0 : parseMoney(shares[key]));
  const splitTotal = (['insurance', 'tax', 'employer'] as const)
    .reduce((sum, k) => sum + (shareValue(k) ?? 0), 0);

  const submitSplit = async () => {
    const typed = { insurance: shareValue('insurance'), tax: shareValue('tax'), employer: shareValue('employer') };
    if (Object.values(typed).some((v) => v === null)) {
      setErr(pick('Type each share in digits, like 2200.00.', 'اكتب حصة كل جهة بالأرقام، زي 2200.00.'));
      return;
    }
    const amount = Number(splitTotal.toFixed(2));
    if (amount <= 0) {
      setErr(pick('Enter at least one share of 0.01 or more.', 'اكتب حصة واحدة على الأقل 0.01 أو أكتر.'));
      return;
    }
    setBusy(true);
    setErr('');
    try {
      await apiRequest('/api/ledger/statutory-dues/settlements', {
        method: 'POST',
        body: JSON.stringify({
          amount, insurance_amount: typed.insurance, tax_amount: typed.tax, employer_amount: typed.employer,
          payment_method: form.payment_method, reference_no: form.reference_no, paid_on: form.paid_on,
        }),
      });
      setMsg(pick('Payment recorded.', 'تم تسجيل الدفعة.'));
      setSplit(false);
      setShares({ insurance: '', tax: '', employer: '' });
      await load();
    } catch (e: any) {
      const code2 = e?.code;
      const text = code2 && ERROR_TEXT[code2];
      setErr(text ? pick(text[0], text[1]) : (e?.message || pick('Could not record the payment.', 'مش قادر أسجل الدفعة.')));
    } finally {
      setBusy(false);
    }
  };

  if (loading) return <div className="text-sm text-slate-500 p-4">{pick('Loading…', 'بيحمّل…')}</div>;

  return (
    <div className="space-y-4">
      <div className="bg-white rounded-2xl border border-slate-200 p-4">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <div className="text-sm font-bold text-slate-700">{pick('What the payroll owes the authority', 'المستحق للتأمينات والضرائب')}</div>
          <div className="flex items-center gap-3">
            <div className="text-sm text-slate-500">{pick('Total left', 'إجمالي الباقي')}: <span className="font-bold text-slate-900">{money(total)}</span></div>
            {total > 0 && (
              <button
                type="button"
                className="text-xs font-bold text-teal-700 hover:underline cursor-pointer"
                onClick={() => { setSplit((v) => !v); setMsg(''); setErr(''); }}
              >
                {pick('One remittance, several offices', 'سداد أكتر من جهة في توريد واحد')}
              </button>
            )}
          </div>
        </div>
        {rows.length === 0 || total <= 0 ? (
          <div className="mt-3 text-sm text-slate-500" data-testid="dues-empty">
            {pick('Nothing is owed right now.', 'لا توجد مستحقات دلوقتي.')}
          </div>
        ) : (
          <table className="w-full mt-3 text-sm">
            <thead>
              <tr className="text-slate-500 text-xs">
                <th className="text-start py-1">{pick('Office', 'الجهة')}</th>
                <th className="text-end py-1">{pick('Accrued', 'المستحق')}</th>
                <th className="text-end py-1">{pick('Paid', 'المدفوع')}</th>
                <th className="text-end py-1">{pick('Left', 'الباقي')}</th>
                <th className="py-1" />
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <React.Fragment key={r.code}>
                  <tr className="border-t border-slate-100" data-testid={`dues-row-${r.code}`}>
                    <td className="py-2 font-semibold text-slate-700">
                      {pick(...(NAMES[r.code] || [r.what, r.what]))} <span className="text-[11px] text-slate-400">({r.code})</span>
                    </td>
                    <td className="py-2 text-end">{money(r.credited)}</td>
                    <td className="py-2 text-end">{money(r.settled)}</td>
                    <td className="py-2 text-end font-bold">{money(r.outstanding)}</td>
                    <td className="py-2 text-end">
                      <button
                        type="button"
                        className="text-xs font-bold text-teal-700 hover:underline cursor-pointer disabled:opacity-40"
                        disabled={Number(r.outstanding) <= 0}
                        onClick={() => open(r.code)}
                      >
                        {pick('Pay', 'سداد')}
                      </button>
                    </td>
                  </tr>
                  {paying === r.code && (
                    <tr className="bg-slate-50">
                      <td colSpan={5} className="p-3">
                        <div className="grid gap-2 sm:grid-cols-4">
                          <label className="text-xs text-slate-600">
                            {pick('Amount', 'المبلغ')}
                            <input
                              aria-label={pick('Amount', 'المبلغ')}
                              className="mt-1 w-full px-2.5 py-2 rounded-xl border border-slate-200"
                              inputMode="decimal" value={form.amount}
                              onChange={(e) => setForm({ ...form, amount: e.target.value })}
                            />
                          </label>
                          <label className="text-xs text-slate-600">
                            {pick('Date the money moved', 'تاريخ الدفع')}
                            <DateField
                              ariaLabel={pick('Date the money moved', 'تاريخ الدفع')}
                              className="mt-1 w-full px-2.5 py-2 rounded-xl border border-slate-200"
                              value={form.paid_on} onChange={(v) => setForm({ ...form, paid_on: v })}
                            />
                          </label>
                          <label className="text-xs text-slate-600">
                            {pick('Method', 'طريقة الدفع')}
                            <select
                              aria-label={pick('Method', 'طريقة الدفع')}
                              className="mt-1 w-full px-2.5 py-2 rounded-xl border border-slate-200"
                              value={form.payment_method} onChange={(e) => setForm({ ...form, payment_method: e.target.value })}
                            >
                              {METHODS.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
                            </select>
                          </label>
                          <label className="text-xs text-slate-600">
                            {pick('Reference', 'المرجع')}
                            <input
                              aria-label={pick('Reference', 'المرجع')}
                              className="mt-1 w-full px-2.5 py-2 rounded-xl border border-slate-200"
                              value={form.reference_no} onChange={(e) => setForm({ ...form, reference_no: e.target.value })}
                            />
                          </label>
                        </div>
                        <div className="mt-2 flex items-center gap-2">
                          <button
                            type="button" disabled={busy}
                            className="px-3 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold disabled:opacity-50"
                            onClick={() => submit(r.code)}
                          >
                            {pick('Record payment', 'سجّل الدفعة')}
                          </button>
                          <button type="button" className="text-xs text-slate-500" onClick={() => setPaying(null)}>
                            {pick('Cancel', 'إلغاء')}
                          </button>
                          <span className="text-[11px] text-slate-500">{pick('Left', 'الباقي')}: {money(r.outstanding)}</span>
                        </div>
                      </td>
                    </tr>
                  )}
                </React.Fragment>
              ))}
            </tbody>
          </table>
        )}
        {split && (
          <div className="mt-4 border-t border-slate-100 pt-3" data-testid="dues-split">
            <div className="text-xs text-slate-600">
              {pick('Type what the receipt says for each office. The three shares are the amount.',
                    'اكتب اللي في الإيصال لكل جهة. مجموع الحصص هو مبلغ التوريد.')}
            </div>
            <div className="mt-2 space-y-2">
              {rows.map((r) => (
                <div key={r.code} className="grid gap-2 sm:grid-cols-2 items-center" data-testid={`split-row-${r.code}`}>
                  <div className="text-xs text-slate-600">
                    {pick(...(NAMES[r.code] || [r.what, r.what]))}
                    <span className="text-slate-400"> · {pick('Left', 'الباقي')} {money(r.outstanding)}</span>
                  </div>
                  <input
                    aria-label={`${pick('Share of', 'حصة')} ${pick(...(NAMES[r.code] || [r.what, r.what]))}`}
                    className="w-full px-2.5 py-2 rounded-xl border border-slate-200"
                    inputMode="decimal"
                    value={shares[AUTHORITY[r.code]]}
                    onChange={(e) => setShares({ ...shares, [AUTHORITY[r.code]]: e.target.value })}
                  />
                </div>
              ))}
            </div>
            <div className="mt-3 flex items-center gap-3 flex-wrap">
              <span className="text-xs text-slate-500">
                {pick('Remittance total', 'إجمالي التوريد')}: <span className="font-bold text-slate-900">{money(splitTotal)}</span>
              </span>
              <label className="text-xs text-slate-600">
                {pick('Date the money moved', 'تاريخ الدفع')}
                <DateField
                  ariaLabel={pick('Split date the money moved', 'تاريخ دفع التوريد')}
                  className="ms-2 px-2.5 py-1.5 rounded-xl border border-slate-200"
                  value={form.paid_on} onChange={(v) => setForm({ ...form, paid_on: v })}
                />
              </label>
              <label className="text-xs text-slate-600">
                {pick('Method', 'طريقة الدفع')}
                <select
                  aria-label={pick('Split method', 'طريقة دفع التوريد')}
                  className="ms-2 px-2.5 py-1.5 rounded-xl border border-slate-200"
                  value={form.payment_method} onChange={(e) => setForm({ ...form, payment_method: e.target.value })}
                >
                  {METHODS.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
                </select>
              </label>
              <label className="text-xs text-slate-600">
                {pick('Reference', 'المرجع')}
                <input
                  aria-label={pick('Split reference', 'مرجع التوريد')}
                  className="ms-2 px-2.5 py-1.5 rounded-xl border border-slate-200"
                  value={form.reference_no} onChange={(e) => setForm({ ...form, reference_no: e.target.value })}
                />
              </label>
              <button
                type="button" disabled={busy}
                className="px-3 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold disabled:opacity-50"
                onClick={submitSplit}
              >
                {pick('Record the remittance', 'سجّل التوريد')}
              </button>
              <button type="button" className="text-xs text-slate-500" onClick={() => setSplit(false)}>
                {pick('Cancel', 'إلغاء')}
              </button>
            </div>
          </div>
        )}
        {msg && <div className="mt-3 text-sm text-teal-700" data-testid="dues-msg">{msg}</div>}
        {err && <div className="mt-3 text-sm text-rose-700" data-testid="dues-err">{err}</div>}
      </div>

      {history.length > 0 && (
        <div className="bg-white rounded-2xl border border-slate-200 p-4">
          <div className="text-sm font-bold text-slate-700 mb-2">{pick('Payments already recorded', 'دفعات مسجلة')}</div>
          <table className="w-full text-sm">
            <thead>
              <tr className="text-slate-500 text-xs">
                <th className="text-start py-1">{pick('Date', 'التاريخ')}</th>
                <th className="text-end py-1">{pick('Amount', 'المبلغ')}</th>
                <th className="text-end py-1">{pick('Insurance', 'تأمينات')}</th>
                <th className="text-end py-1">{pick('Tax', 'ضريبة')}</th>
                <th className="text-end py-1">{pick('Employer', 'صاحب العمل')}</th>
                <th className="text-start py-1">{pick('Reference', 'المرجع')}</th>
              </tr>
            </thead>
            <tbody>
              {history.map((s) => (
                <tr key={s.id} className="border-t border-slate-100">
                  <td className="py-1.5">{(s.paid_at || '').slice(0, 10)}</td>
                  <td className="py-1.5 text-end">{money(s.amount)}</td>
                  <td className="py-1.5 text-end">{money(s.insurance)}</td>
                  <td className="py-1.5 text-end">{money(s.tax)}</td>
                  <td className="py-1.5 text-end">{money(s.employer)}</td>
                  <td className="py-1.5">{s.reference_no}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};

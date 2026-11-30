import React, { useEffect, useMemo, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { useAbortSignal } from '@/shared/hooks/useAbortSignal';
import { LoadError } from '@/shared/ui/LoadError';
import { SkeletonList } from '@/shared/ui/Skeleton';

type Tab = 'trial' | 'journal' | 'accounts';

interface TbRow { code: string; name_en: string; name_ar: string; type: string; debit: number; credit: number; balance: number }
interface TrialBalance { accounts: TbRow[]; total_debit: number; total_credit: number; balanced: boolean; net_income: number; opening_balances_recorded: boolean }
interface JournalEntry { date: string; source: string; memo: string; lines: { account: string; debit: number; credit: number }[] }
interface Account { code: string; name_en: string; name_ar: string; type: string }

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const monthStart = () => { const d = new Date(); return iso(new Date(d.getFullYear(), d.getMonth(), 1)); };

const SOURCES: Record<string, [string, string]> = {
  sales: ['Sales', 'مبيعات'],
  refunds: ['Refunds', 'مرتجعات'],
  purchases: ['Goods received', 'استلام بضاعة'],
  supplier_payments: ['Supplier payments', 'مدفوعات موردين'],
  supplier_credit: ['Supplier credit notes', 'إشعارات دائنة'],
  expenses: ['Expenses', 'مصروفات'],
};
const TYPES: Record<string, [string, string]> = {
  asset: ['Asset', 'أصول'], liability: ['Liability', 'التزامات'], income: ['Income', 'إيرادات'], expense: ['Expense', 'مصروفات'],
};

/** Owner-only view of the derived double-entry ledger: trial balance, journal and chart of accounts. Read only. */
export const LedgerPage: React.FC = () => {
  const { pick, money, selectedBranchId, lang } = useApp();
  const nextSignal = useAbortSignal();
  const [tab, setTab] = useState<Tab>('trial');
  const [dFrom, setDFrom] = useState(monthStart());
  const [dTo, setDTo] = useState(iso(new Date()));
  const [tb, setTb] = useState<TrialBalance | null>(null);
  const [entries, setEntries] = useState<JournalEntry[] | null>(null);
  const [accounts, setAccounts] = useState<Account[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [tick, setTick] = useState(0);

  const names = useMemo(() => {
    const m: Record<string, Account> = {};
    (accounts || []).forEach((a) => { m[a.code] = a; });
    (tb?.accounts || []).forEach((a) => { m[a.code] = a; });
    return m;
  }, [accounts, tb]);
  const acctName = (code: string) => { const a = names[code]; return a ? pick(a.name_en, a.name_ar) : ''; };
  const rangeBad = !!dFrom && !!dTo && dFrom > dTo;

  useEffect(() => {
    if (rangeBad) return;
    const signal = nextSignal();
    const qs = new URLSearchParams({ date_from: dFrom, date_to: dTo });
    if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
    (async () => {
      try {
        setLoading(true);
        setErr('');
        if (tab === 'trial') setTb(await apiRequest(`/api/ledger/trial-balance?${qs}`, { signal }));
        if (tab === 'journal') setEntries((await apiRequest(`/api/ledger/journal?${qs}`, { signal })).entries);
        if (tab === 'accounts' || !accounts) setAccounts(await apiRequest('/api/ledger/accounts', { signal }));
      } catch (e: any) {
        if (e?.name === 'AbortError') return;
        setErr(e?.message || pick('Could not load the data.', 'تعذر تحميل البيانات'));
      } finally {
        if (!signal.aborted) setLoading(false);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, dFrom, dTo, selectedBranchId, tick]);

  const tabBtn = (id: Tab, en: string, ar: string) => (
    <button type="button" role="tab" aria-selected={tab === id} onClick={() => setTab(id)}
      className={`px-4 py-2 rounded-xl text-xs font-bold cursor-pointer ${tab === id ? 'bg-teal-700 text-white' : 'bg-white border border-slate-200 text-slate-600'}`}>
      {pick(en, ar)}
    </button>
  );
  const th = 'px-4 py-2.5 text-start text-xs font-bold text-slate-500';
  const td = 'px-4 py-2.5 text-xs tabular-nums';

  return (
    <div className="space-y-4" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
      <h1 className="text-xl font-extrabold text-slate-800">{pick('General ledger', 'دفتر الأستاذ')}</h1>
      <div className="flex flex-wrap items-end gap-3">
        <div role="tablist" className="flex gap-2">
          {tabBtn('trial', 'Trial balance', 'ميزان المراجعة')}
          {tabBtn('journal', 'Journal', 'قيود اليومية')}
          {tabBtn('accounts', 'Chart of accounts', 'دليل الحسابات')}
        </div>
        {tab !== 'accounts' && (
          <div className="flex items-end gap-2">
            <label className="text-xs text-slate-600">{pick('From', 'من')}
              <input type="date" value={dFrom} onChange={(e) => setDFrom(e.target.value)} className="block px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs" />
            </label>
            <label className="text-xs text-slate-600">{pick('To', 'إلى')}
              <input type="date" value={dTo} onChange={(e) => setDTo(e.target.value)} className="block px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs" />
            </label>
          </div>
        )}
      </div>
      {rangeBad && <div role="alert" className="text-xs font-bold text-rose-700">{pick('The start date is after the end date.', 'تاريخ البداية بعد تاريخ النهاية.')}</div>}
      {err ? <LoadError onRetry={() => setTick((t) => t + 1)} /> : loading ? <SkeletonList rows={6} label={pick('Loading', 'جاري التحميل')} /> : (
        <>
          {tab === 'trial' && tb && (
            <div className="space-y-3">
              {!tb.opening_balances_recorded && (
                <p className="text-xs text-slate-600 bg-amber-50 border border-amber-200 rounded-xl p-3">
                  {pick('Opening balances are not recorded: cash, bank and inventory show only what moved in this period.', 'الأرصدة الافتتاحية غير مسجلة: الخزنة والبنك والمخزون بتعرض حركة الفترة بس.')}
                </p>
              )}
              {tb.accounts.length === 0 ? (
                <p className="text-sm text-slate-500 p-6 text-center">{pick('No entries in this period.', 'مفيش قيود في الفترة دي.')}</p>
              ) : (
                <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
                  <table className="w-full">
                    <thead className="bg-slate-50"><tr>
                      <th className={th}>{pick('Code', 'الكود')}</th><th className={th}>{pick('Account', 'الحساب')}</th><th className={th}>{pick('Type', 'النوع')}</th>
                      <th className={th}>{pick('Debit', 'مدين')}</th><th className={th}>{pick('Credit', 'دائن')}</th><th className={th}>{pick('Balance', 'الرصيد')}</th>
                    </tr></thead>
                    <tbody className="divide-y divide-slate-100">
                      {tb.accounts.map((a) => (
                        <tr key={a.code}>
                          <td className={td}>{a.code}</td><td className="px-4 py-2.5 text-xs font-medium">{pick(a.name_en, a.name_ar)}</td>
                          <td className="px-4 py-2.5 text-xs">{pick(...(TYPES[a.type] || [a.type, a.type]))}</td>
                          <td className={td}>{money(a.debit)}</td><td className={td}>{money(a.credit)}</td><td className={`${td} font-bold`}>{money(a.balance)}</td>
                        </tr>
                      ))}
                    </tbody>
                    <tfoot className="bg-slate-50 font-bold"><tr>
                      <td className={td} colSpan={3}>{pick('Totals', 'الإجمالي')}</td>
                      <td className={td}>{money(tb.total_debit)}</td><td className={td}>{money(tb.total_credit)}</td>
                      <td className={td}>{tb.balanced ? pick('Balanced', 'متزن') : pick('Not balanced', 'غير متزن')}</td>
                    </tr></tfoot>
                  </table>
                </div>
              )}
              <div className="text-sm font-bold text-slate-700">{pick('Net income', 'صافي الدخل')}: <span className="tabular-nums">{money(tb.net_income)}</span></div>
            </div>
          )}
          {tab === 'journal' && entries && (
            entries.length === 0 ? <p className="text-sm text-slate-500 p-6 text-center">{pick('No entries in this period.', 'مفيش قيود في الفترة دي.')}</p> : (
              <div className="space-y-3">
                {entries.map((e, i) => (
                  <div key={`${e.date}-${e.source}-${i}`} className="bg-white rounded-2xl border border-slate-200 p-3">
                    <div className="flex justify-between text-xs font-bold text-slate-700 mb-2">
                      <span>{e.date} · {pick(...(SOURCES[e.source] || [e.source, e.source]))}</span><span className="font-medium text-slate-500">{e.memo}</span>
                    </div>
                    <table className="w-full"><tbody>
                      {e.lines.map((l, j) => (
                        <tr key={j}><td className={td}>{l.account} {acctName(l.account)}</td><td className={td}>{l.debit ? money(l.debit) : ''}</td><td className={td}>{l.credit ? money(l.credit) : ''}</td></tr>
                      ))}
                    </tbody></table>
                  </div>
                ))}
              </div>
            )
          )}
          {tab === 'accounts' && accounts && (
            <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
              <table className="w-full">
                <thead className="bg-slate-50"><tr><th className={th}>{pick('Code', 'الكود')}</th><th className={th}>{pick('Account', 'الحساب')}</th><th className={th}>{pick('Type', 'النوع')}</th></tr></thead>
                <tbody className="divide-y divide-slate-100">
                  {accounts.map((a) => <tr key={a.code}><td className={td}>{a.code}</td><td className="px-4 py-2.5 text-xs font-medium">{pick(a.name_en, a.name_ar)}</td><td className="px-4 py-2.5 text-xs">{pick(...(TYPES[a.type] || [a.type, a.type]))}</td></tr>)}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </div>
  );
};

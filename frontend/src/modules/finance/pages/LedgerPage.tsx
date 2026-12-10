import React, { useEffect, useMemo, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatNum } from '@/shared/i18n/i18n';
import { formatMonth } from '@/shared/i18n/dateFormat';
import { localIsoDate, localIsoMonth } from '@/shared/i18n/localDate';
import { parseMoney } from '@/shared/lib/countInput';
import { useAbortSignal } from '@/shared/hooks/useAbortSignal';
import { LoadError } from '@/shared/ui/LoadError';
import { SkeletonList } from '@/shared/ui/Skeleton';
import { PartyOpeningPanel } from '@/modules/finance/components/PartyOpeningPanel';
import { StatutoryDuesPanel } from '@/modules/finance/components/StatutoryDuesPanel';

type Tab = 'cash' | 'trial' | 'journal' | 'balance' | 'opening' | 'periods' | 'dues' | 'accounts';

interface TbRow { code: string; name_en: string; name_ar: string; type: string; opening_balance: number; debit: number; credit: number; period_balance: number; balance: number }
interface TrialBalance { accounts: TbRow[]; total_debit: number; total_credit: number; balanced: boolean; net_income: number; opening_balances_recorded: boolean; opening_as_of?: string | null; opening_included?: boolean; carried_forward?: boolean; carried_forward_from?: string | null }
interface CashFlow { opening_known: boolean; opening: number; lines: { source: string; inflow: number; outflow: number; net: number }[]; net_change: number; closing: number }
interface JournalEntry { date: string; source: string; memo: string; lines: { account: string; debit: number; credit: number }[] }
interface BsRow { code: string; name_en: string; name_ar: string; amount: number }
interface StockReconciliation { as_of: string; account: string; ledger_value: number; shelf_value: number; difference: number; tolerance: number; agrees: boolean }
interface SheetWarning { code: string; severity: 'error' | 'warning'; message_en: string; message_ar: string; difference?: number; ledger_value?: number; shelf_value?: number }
interface BalanceSheet { as_of: string; opening_balances_recorded: boolean; opening_as_of: string | null; assets: BsRow[]; total_assets: number; liabilities: BsRow[]; total_liabilities: number; equity: { opening_equity: number; profit_since_opening: number; total: number }; balanced: boolean; warnings?: SheetWarning[]; stock_reconciliation?: StockReconciliation }
interface Opening { recorded: boolean; version?: number; as_of?: string; note?: string; cash?: number; bank?: number; inventory?: number; payables?: number; receivables?: number; insurance_receivables?: number;
  /** the figure the stock records state, and the difference against the saved opening figure (#1516, #1720) */
  inventory_review?: { entered?: number; stock_value?: number; difference?: number; records_before_opening?: number } }
interface RecPart { ledger: number; difference: number; matches: boolean }
interface Reconciliation { payables: RecPart & { suppliers: number }; receivables: RecPart & { customers: number }; insurance: RecPart & { claims: number } }
interface PeriodClose { month: string; closed_at: string | null; note: string; summary: { revenue?: number; tax_net?: number; cogs?: number; net_income?: number } }
interface Account { code: string; name_en: string; name_ar: string; type: string }

const iso = localIsoDate;
const monthStart = () => { const d = new Date(); return iso(new Date(d.getFullYear(), d.getMonth(), 1)); };

const SOURCES: Record<string, [string, string]> = {
  sales: ['Sales', 'مبيعات'],
  refunds: ['Refunds', 'مرتجعات'],
  purchases: ['Goods received', 'استلام بضاعة'],
  supplier_payments: ['Supplier payments', 'مدفوعات موردين'],
  supplier_credit: ['Supplier credit notes', 'إشعارات دائنة'],
  customer_payments: ['Customer payments', 'مدفوعات عملاء'],
  claim_settlements: ['Company settlements', 'تحصيل من شركات التأمين'],
  expenses: ['Expenses', 'مصروفات'],
  opening: ['Opening balances', 'الأرصدة الافتتاحية'],
  delivery_remittances: ['Delivery collections', 'تحصيلات التوصيل'],
  shift_variance: ['Drawer variance', 'فرق الدرج'],
};
const MEMO_METHODS: Record<string, [string, string]> = {
  cash: ['Cash', 'كاش'], bank_transfer: ['Bank transfer', 'تحويل بنكي'], instapay: ['InstaPay', 'إنستاباي'],
  card: ['Card', 'كارت'], wallet: ['Wallet', 'محفظة'], credit: ['Credit', 'آجل'],
};
const MEMO_CATEGORIES: Record<string, [string, string]> = {
  rent: ['Rent', 'إيجار'], utilities: ['Utilities', 'مرافق وكهرباء'], salaries: ['Salaries', 'مرتبات'],
  maintenance: ['Maintenance', 'صيانة'], marketing: ['Marketing', 'تسويق'], other: ['Other', 'أخرى'],
  purchase: ['Purchases', 'مشتريات'], backup: ['Backup', 'نسخ احتياطي'], supplies: ['Supplies', 'مستلزمات'],
  transport: ['Transport', 'مواصلات وتوصيل'],
};

/** Journal memos are recorded in English (they are accounting records); render an Arabic equivalent in the Arabic UI. */
export const translateMemo = (memo: string, lang: string): string => {
  if (lang !== 'ar') return memo;
  const method = (k: string) => MEMO_METHODS[k]?.[1] || k;
  const category = (k: string) => MEMO_CATEGORIES[k]?.[1] || k;
  let m = memo.match(/^(Sales|Refunds) \(([^)]+)\) x(\d+)$/);
  if (m) return `${m[1] === 'Sales' ? 'مبيعات' : 'مرتجعات'} (${method(m[2])}) ×${m[3]}`;
  if (memo === 'Opening balances') return 'الأرصدة الافتتاحية';
  if ((m = memo.match(/^Driver remittance #(\d+)$/))) return `تحصيل مندوب #${m[1]}`;
  if ((m = memo.match(/^Goods received (.+)$/))) return `استلام بضاعة ${m[1]}`;
  if ((m = memo.match(/^Supplier payment #(\d+)$/))) return `دفعة مورد #${m[1]}`;
  if ((m = memo.match(/^Credit note (.+)$/))) return `إشعار دائن ${m[1]}`;
  if ((m = memo.match(/^Customer payment #(\d+)$/))) return `دفعة عميل #${m[1]}`;
  if ((m = memo.match(/^Company settlement #(\d+)$/))) return `تسوية شركة تأمين #${m[1]}`;
  if ((m = memo.match(/^Expense #(\d+) (.+)$/))) return `مصروف #${m[1]} ${category(m[2])}`;
  if ((m = memo.match(/^Shift #(\d+) drawer (shortage|overage)$/))) return `شفت #${m[1]} ${m[2] === 'shortage' ? 'عجز الدرج' : 'زيادة الدرج'}`;
  return memo;
};
const TYPES: Record<string, [string, string]> = {
  equity: ['Equity', 'حقوق ملكية'], asset: ['Asset', 'أصول'], liability: ['Liability', 'التزامات'], income: ['Income', 'إيرادات'], expense: ['Expense', 'مصروفات'],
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
  const [cf, setCf] = useState<CashFlow | null>(null);
  const [bs, setBs] = useState<BalanceSheet | null>(null);
  const [asOf, setAsOf] = useState(iso(new Date()));
  const [opening, setOpening] = useState<Opening | null>(null);
  const [opForm, setOpForm] = useState({ as_of: iso(new Date()), cash: '0', bank: '0', inventory: '0', payables: '0', receivables: '0', insurance_receivables: '0', note: '' });
  // The opening stock figure is not the owner's to type: it is the value the stock records state on the opening date
  // (#1516). It is read here and shown, and the form cannot be saved while the records cannot be read (#1720).
  const [stockRecords, setStockRecords] = useState<{ as_of: string; value: number; batches: number; has: boolean; unvalued: number } | null>(null);
  const [rec, setRec] = useState<Reconciliation | null>(null);
  const [periods, setPeriods] = useState<PeriodClose[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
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
  const ranged = tab === 'trial' || tab === 'journal' || tab === 'cash';
  const rangeMissing = (ranged && (!dFrom || !dTo)) || (tab === 'balance' && !asOf);
  const rangeBad = ranged && !!dFrom && !!dTo && dFrom > dTo;

  useEffect(() => {
    if (rangeBad || rangeMissing) return;
    const signal = nextSignal();
    const qs = new URLSearchParams({ date_from: dFrom, date_to: dTo });
    if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
    (async () => {
      try {
        setLoading(true);
        setErr('');
        if (tab === 'cash') setCf(await apiRequest(`/api/ledger/cash-flow?${qs}`, { signal }));
        if (tab === 'trial') {
          setTb(await apiRequest(`/api/ledger/trial-balance?${qs}`, { signal }));
        }
        if (tab === 'journal') setEntries((await apiRequest(`/api/ledger/journal?${qs}`, { signal })).entries);
        if (tab === 'balance') {
          setBs(await apiRequest(`/api/ledger/balance-sheet?as_of=${asOf}`, { signal }));
          try { setRec(await apiRequest<Reconciliation>(`/api/ledger/reconciliation?as_of=${asOf}`, { signal })); } catch (e: any) { if (e?.name === 'AbortError') throw e; setRec(null); }
        }
        if (tab === 'opening') {
          const o: Opening = await apiRequest('/api/ledger/opening-balances', { signal });
          setOpening(o);
          if (o.recorded) setOpForm({ as_of: o.as_of || opForm.as_of, cash: String(o.cash ?? 0), bank: String(o.bank ?? 0), inventory: String(o.inventory ?? 0), payables: String(o.payables ?? 0), receivables: String(o.receivables ?? 0), insurance_receivables: String(o.insurance_receivables ?? 0), note: o.note || '' });
        }
        if (tab === 'periods') setPeriods(await apiRequest('/api/ledger/periods', { signal }));
        if (tab === 'accounts' || !accounts) setAccounts(await apiRequest('/api/ledger/accounts', { signal }));
      } catch (e: any) {
        if (e?.name === 'AbortError') return;
        setErr(e?.message || pick('Could not load the data.', 'تعذر تحميل البيانات'));
      } finally {
        if (!signal.aborted) setLoading(false);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, dFrom, dTo, asOf, selectedBranchId, tick]);

  // the item records' own figure for the opening date: information for the owner, never the figure that gets saved
  // (#1720). The source is the batch rows at cost, the same rows the balance sheet compares 1200 against (#2078).
  useEffect(() => {
    if (tab !== 'opening') return;
    let cancelled = false;
    const asked = opForm.as_of;
    apiRequest<{ stock_value?: number; batch_rows?: number; has_records?: boolean; unvalued_batches?: number }>(`/api/ledger/stock-value?as_of=${asked}`)
      .then((r) => {
        if (cancelled) return;
        const v = Number(r?.stock_value);
        if (!Number.isFinite(v)) { setStockRecords(null); return; }
        setStockRecords({ as_of: asked, value: v, batches: Number(r?.batch_rows ?? 0),
          has: Boolean(r?.has_records), unvalued: Number(r?.unvalued_batches ?? 0) });
      })
      .catch(() => { if (!cancelled) setStockRecords(null); });
    return () => { cancelled = true; };
  }, [tab, opForm.as_of]);

  // what was read only counts for the date it was read for
  const recordsFor = stockRecords && stockRecords.as_of === opForm.as_of ? stockRecords : null;
  // the figure the owner typed, as the save will read it
  const typedStock = opForm.inventory.trim() === '' ? 0 : parseMoney(opForm.inventory);

  // a result message belongs to the tab that produced it
  useEffect(() => { setMsg(''); }, [tab]);

  const saveOpening = async (e: React.FormEvent) => {
    e.preventDefault();
    // plain-text fields: parseMoney understands Arabic-Indic digits; an empty field means 0, anything unparseable is refused
    if (stockRecords === null) {
      // the item records could not be read, so the screen cannot say what the shelf costs: the save waits rather than
      // writing a figure the owner was never shown against the records (#1720)
      setMsg(pick('Could not read the item records for that date, so the opening balances cannot be saved yet. Try again in a moment.',
        'مقدرناش نقرا سجلات الأصناف في التاريخ ده، فالأرصدة الافتتاحية مش هتتحفظ دلوقتي. جرّب تاني بعد لحظة.'));
      return;
    }
    const nums = [opForm.cash, opForm.bank, opForm.inventory, opForm.payables, opForm.receivables, opForm.insurance_receivables].map((v) => (v.trim() === '' ? 0 : parseMoney(v)));
    if (nums.some((n) => n === null || n < 0)) { setMsg(pick('Amounts must be zero or more.', 'المبالغ لازم تكون صفر أو أكتر.')); return; }
    const vals = nums as number[];
    setBusy(true); setMsg('');
    try {
      // the figure written to 1200 is the owner's, exactly as before this change: the records are shown beside it, not
      // in place of it
      await apiRequest('/api/ledger/opening-balances', { method: 'PUT', body: JSON.stringify({ as_of: opForm.as_of, cash: vals[0], bank: vals[1], inventory: vals[2], payables: vals[3], receivables: vals[4], insurance_receivables: vals[5], note: opForm.note }) });
      setMsg(pick('Opening balances saved. Earlier versions are kept.', 'تم حفظ الأرصدة الافتتاحية. النسخ القديمة محفوظة.'));
      setTick((t) => t + 1);
    } catch (e2: any) { setMsg(e2?.message || pick('Could not save.', 'تعذر الحفظ.')); } finally { setBusy(false); }
  };
  const lastClosedMonth = () => { const d = new Date(); d.setDate(1); d.setMonth(d.getMonth() - 1); return localIsoMonth(d); };
  const closeMonth = async (month: string) => {
    const note = window.prompt(pick(`Close ${formatMonth(month, lang)}? Expenses in that month will be frozen. Optional note:`, `قفل شهر ${formatMonth(month, lang)}؟ المصروفات في الشهر ده هتتجمد. ملاحظة (اختياري):`));
    if (note === null) return;
    setBusy(true); setMsg('');
    try { await apiRequest(`/api/ledger/periods/${month}/close`, { method: 'POST', body: JSON.stringify({ note }) }); setMsg(pick(`Month ${formatMonth(month, lang)} closed.`, `تم قفل شهر ${formatMonth(month, lang)}.`)); setTick((t) => t + 1); }
    catch (e2: any) { setMsg(e2?.message || pick('Could not close the month.', 'تعذر قفل الشهر.')); } finally { setBusy(false); }
  };
  const reopenMonth = async (month: string) => {
    const reason = window.prompt(pick(`Reason for reopening ${formatMonth(month, lang)} (required):`, `سبب إعادة فتح شهر ${formatMonth(month, lang)} (مطلوب):`));
    if (reason === null) return;
    if (!reason.trim()) { setMsg(pick('Give a reason for reopening the month.', 'اكتب سبب إعادة فتح الشهر.')); return; }
    setBusy(true); setMsg('');
    try { await apiRequest(`/api/ledger/periods/${month}/reopen`, { method: 'POST', body: JSON.stringify({ reason }) }); setMsg(pick(`Month ${formatMonth(month, lang)} reopened.`, `تم إعادة فتح شهر ${formatMonth(month, lang)}.`)); setTick((t) => t + 1); }
    catch (e2: any) { setMsg(e2?.message || pick('Could not reopen the month.', 'تعذر إعادة فتح الشهر.')); } finally { setBusy(false); }
  };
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
        <div role="tablist" className="flex flex-wrap gap-2">
          {tabBtn('trial', 'Trial balance', 'ميزان المراجعة')}
          {tabBtn('journal', 'Journal', 'قيود اليومية')}
          {tabBtn('cash', 'Cash flow', 'التدفق النقدي')}
          {tabBtn('balance', 'Balance sheet', 'الميزانية')}
          {tabBtn('opening', 'Opening balances', 'الأرصدة الافتتاحية')}
          {tabBtn('periods', 'Month close', 'قفل الشهور')}
          {tabBtn('dues', 'Dues', 'المستحقات')}
          {tabBtn('accounts', 'Chart of accounts', 'دليل الحسابات')}
        </div>
        {tab === 'dues' && <StatutoryDuesPanel />}
        {tab === 'balance' && (
          <label className="text-xs text-slate-600">{pick('As of', 'حتى تاريخ')}
            <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} className="block px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs" />
          </label>
        )}
        {(tab === 'trial' || tab === 'journal' || tab === 'cash') && (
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
      {rangeMissing && <div role="alert" className="text-xs font-bold text-rose-700">{pick('Pick a date to load this view.', 'اختار التاريخ علشان يتحمل العرض.')}</div>}
      {msg && <div role="status" className="text-xs font-bold text-slate-700">{msg}</div>}
      {err ? <LoadError onRetry={() => setTick((t) => t + 1)} /> : loading ? <SkeletonList rows={6} label={pick('Loading', 'جاري التحميل')} /> : (
        <>
          {tab === 'cash' && cf && (
            <div className="space-y-3">
              {!cf.opening_known && (
                <p className="text-xs text-slate-600 bg-amber-50 border border-amber-200 rounded-xl p-3">
                  {pick('No opening balances yet, so the opening cash starts from zero. Enter them in the Opening balances tab.', 'مفيش أرصدة افتتاحية لسه، فالنقدية الافتتاحية بتبدأ من صفر. سجلها من تبويب الأرصدة الافتتاحية.')}
                </p>
              )}
              <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
                <table className="w-full">
                  <thead className="bg-slate-50"><tr>
                    <th className="px-4 py-2 text-xs font-bold text-slate-500 text-start">{pick('Source', 'المصدر')}</th>
                    <th className="px-4 py-2 text-xs font-bold text-slate-500 text-end">{pick('Cash in', 'داخل')}</th>
                    <th className="px-4 py-2 text-xs font-bold text-slate-500 text-end">{pick('Cash out', 'خارج')}</th>
                    <th className="px-4 py-2 text-xs font-bold text-slate-500 text-end">{pick('Net', 'الصافي')}</th>
                  </tr></thead>
                  <tbody className="divide-y divide-slate-100">
                    <tr className="font-bold"><td className="px-4 py-2.5 text-xs">{pick('Opening cash and bank', 'النقدية والبنك أول المدة')}</td><td /><td /><td className="px-4 py-2.5 text-xs tabular-nums text-end">{money(cf.opening)}</td></tr>
                    {cf.lines.map((l) => (
                      <tr key={l.source}>
                        <td className="px-4 py-2.5 text-xs">{pick(...(SOURCES[l.source] || [l.source, l.source]))}</td>
                        <td className="px-4 py-2.5 text-xs tabular-nums text-end">{money(l.inflow)}</td>
                        <td className="px-4 py-2.5 text-xs tabular-nums text-end">{money(l.outflow)}</td>
                        <td className={`px-4 py-2.5 text-xs tabular-nums text-end ${l.net < 0 ? 'text-rose-700' : ''}`}>{money(l.net)}</td>
                      </tr>
                    ))}
                    <tr className="font-bold"><td className="px-4 py-2.5 text-xs">{pick('Net change', 'صافي التغير')}</td><td /><td /><td className="px-4 py-2.5 text-xs tabular-nums text-end">{money(cf.net_change)}</td></tr>
                    <tr className="font-bold"><td className="px-4 py-2.5 text-xs">{pick('Closing cash and bank', 'النقدية والبنك آخر المدة')}</td><td /><td /><td className="px-4 py-2.5 text-xs tabular-nums text-end">{money(cf.closing)}</td></tr>
                  </tbody>
                </table>
              </div>
              {cf.lines.length === 0 && <p className="text-xs text-slate-500">{pick('No cash movements in this period.', 'مفيش حركة نقدية في الفترة دي.')}</p>}
            </div>
          )}
          {tab === 'trial' && tb && (
            <div className="space-y-3">
              {!tb.opening_balances_recorded && (
                <p className="text-xs text-slate-600 bg-amber-50 border border-amber-200 rounded-xl p-3">
                  {pick('Opening balances are not recorded: cash, bank and inventory show only what moved in this period.', 'الأرصدة الافتتاحية غير مسجلة: الخزنة والبنك والمخزون بتعرض حركة الفترة بس.')}
                </p>
              )}
              {tb.carried_forward && (
                <p className="text-xs text-slate-600 bg-slate-50 border border-slate-200 rounded-xl p-3">
                  {pick(`Brought forward from ${tb.carried_forward_from}: the opening column is what the account held then, and the balance column is where it ends.`,
                        `مرحّل من ${tb.carried_forward_from}: عمود الافتتاحي هو رصيد الحساب ساعتها، وعمود الرصيد هو اللي بينتهي عليه.`)}
                </p>
              )}
              {tb.opening_balances_recorded && tb.opening_included === false && !tb.carried_forward && (
                <p className="text-xs text-slate-600 bg-amber-50 border border-amber-200 rounded-xl p-3">
                  {pick('Amounts show this period\'s movement only: the opening balances are not part of this view.', 'المبالغ بتعرض حركة الفترة بس: الأرصدة الافتتاحية مش داخلة في العرض ده.')}
                </p>
              )}
              {tb.accounts.length === 0 ? (
                <p className="text-sm text-slate-500 p-6 text-center">{pick('No entries in this period.', 'مفيش قيود في الفترة دي.')}</p>
              ) : (
                <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
                  <table className="w-full">
                    <thead className="bg-slate-50"><tr>
                      <th className={th}>{pick('Code', 'الكود')}</th><th className={th}>{pick('Account', 'الحساب')}</th><th className={th}>{pick('Type', 'النوع')}</th>
                      {tb.carried_forward && <th className={th}>{pick('Opening', 'افتتاحي')}</th>}
                      <th className={th}>{pick('Debit', 'مدين')}</th><th className={th}>{pick('Credit', 'دائن')}</th><th className={th}>{pick('Balance', 'الرصيد')}</th>
                    </tr></thead>
                    <tbody className="divide-y divide-slate-100">
                      {tb.accounts.map((a) => (
                        <tr key={a.code}>
                          <td className={td}>{a.code}</td><td className="px-4 py-2.5 text-xs font-medium">{pick(a.name_en, a.name_ar)}</td>
                          <td className="px-4 py-2.5 text-xs">{pick(...(TYPES[a.type] || [a.type, a.type]))}</td>
                          {tb.carried_forward && <td className={td}>{money(a.opening_balance)}</td>}
                          <td className={td}>{money(a.debit)}</td><td className={td}>{money(a.credit)}</td><td className={`${td} font-bold`}>{money(a.balance)}</td>
                        </tr>
                      ))}
                    </tbody>
                    <tfoot className="bg-slate-50 font-bold"><tr>
                      <td className={td} colSpan={tb.carried_forward ? 4 : 3}>{pick('Totals', 'الإجمالي')}</td>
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
                      <span>{formatDate(e.date, lang)} · {pick(...(SOURCES[e.source] || [e.source, e.source]))}</span><span className="font-medium text-slate-500">{translateMemo(e.memo, lang)}</span>
                    </div>
                    <table className="w-full"><tbody>
                      {e.lines.map((l, j) => (
                        <tr key={j}><td className={td}>{l.account} {acctName(l.account)}</td><td className={`${td} text-end`}>{l.debit ? money(l.debit) : ''}</td><td className={`${td} text-end`}>{l.credit ? money(l.credit) : ''}</td></tr>
                      ))}
                    </tbody></table>
                  </div>
                ))}
              </div>
            )
          )}
          {tab === 'balance' && bs && (
            <div className="space-y-3">
              {selectedBranchId && (
                <p role="note" className="text-xs text-slate-600 bg-slate-50 border border-slate-200 rounded-xl p-3">
                  {pick('The balance sheet and the comparison below cover the whole shop, not only the selected branch.', 'الميزانية والمقارنة اللي تحتها بتغطي المحل كله، مش الفرع المختار بس.')}
                </p>
              )}
              {!bs.opening_balances_recorded && (
                <p className="text-xs text-slate-600 bg-amber-50 border border-amber-200 rounded-xl p-3">
                  {pick('No opening balances yet: the sheet starts from nothing. Enter them in the Opening balances tab.', 'مفيش أرصدة افتتاحية لسه: الميزانية بتبدأ من صفر. سجلها من تبويب الأرصدة الافتتاحية.')}
                </p>
              )}
              {(bs.warnings || []).map((w) => (
                <p key={w.code} role="alert" data-testid={`sheet-warning-${w.code}`}
                  className={`text-xs rounded-xl p-3 border ${w.severity === 'error' ? 'bg-rose-50 border-rose-200 text-rose-900' : 'bg-amber-50 border-amber-200 text-amber-900'}`}>
                  {pick(w.message_en, w.message_ar)}
                </p>
              ))}
              {bs.stock_reconciliation && (
                <div className="bg-white rounded-2xl border border-slate-200 p-3" data-testid="stock-reconciliation">
                  <h2 className="text-sm font-bold text-slate-800 mb-2">{pick('Stock on the shelf against the books', 'المخزون على الرف مقابل الدفتر')}</h2>
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs tabular-nums">
                    <div className={td}>{pick('Records say', 'السجلات بتقول')}: <span className="font-bold">{money(bs.stock_reconciliation.shelf_value)}</span></div>
                    <div className={td}>{pick('Ledger', 'الدفتر')}: <span className="font-bold">{money(bs.stock_reconciliation.ledger_value)}</span></div>
                    <div className={`${td} font-bold ${bs.stock_reconciliation.agrees ? 'text-emerald-700' : bs.stock_reconciliation.difference > 0 ? 'text-rose-700' : 'text-amber-700'}`}>
                      {pick('Difference', 'الفرق')}: {money(bs.stock_reconciliation.difference)}
                    </div>
                  </div>
                  <p className="text-[11px] text-slate-500 mt-1">
                    {bs.stock_reconciliation.agrees
                      ? pick(`The two agree within ${money(bs.stock_reconciliation.tolerance)}. The difference is printed even so: it is what the gap does over time that matters.`,
                             `الاتنين متطابقين في حدود ${money(bs.stock_reconciliation.tolerance)}. والفرق مطبوع برضه: اللي يهم هو الفرق بيكبر إزاي مع الوقت.`)
                      : pick('The two do not agree: the warning above says which number to look at.', 'الاتنين مش متطابقين: التحذير اللي فوق بيقول تبص على أنهي رقم.')}
                  </p>
                </div>
              )}
              <div className="grid md:grid-cols-2 gap-3">
                {([['Assets', 'الأصول', bs.assets, bs.total_assets], ['Liabilities', 'الالتزامات', bs.liabilities, bs.total_liabilities]] as const).map(([en, ar, rows, total]) => (
                  <div key={en} className="bg-white rounded-2xl border border-slate-200 p-3">
                    <h2 className="text-sm font-bold text-slate-800 mb-2">{pick(en, ar)}</h2>
                    <table className="w-full"><tbody>
                      {rows.map((r) => <tr key={r.code}><td className="px-2 py-1.5 text-xs">{r.code} {pick(r.name_en, r.name_ar)}</td><td className={`${td} text-end`}>{money(r.amount)}</td></tr>)}
                      <tr className="font-bold"><td className="px-2 py-1.5 text-xs">{pick('Total', 'الإجمالي')}</td><td className={`${td} text-end`}>{money(total)}</td></tr>
                    </tbody></table>
                  </div>
                ))}
              </div>
              <div className="bg-white rounded-2xl border border-slate-200 p-3">
                <h2 className="text-sm font-bold text-slate-800 mb-2">{pick('Equity', 'حقوق الملكية')}</h2>
                <table className="w-full"><tbody>
                  <tr><td className="px-2 py-1.5 text-xs">{pick('Opening equity', 'رأس المال الافتتاحي')}</td><td className={`${td} text-end`}>{money(bs.equity.opening_equity)}</td></tr>
                  <tr><td className="px-2 py-1.5 text-xs">{pick('Profit since opening', 'الربح منذ الافتتاح')}</td><td className={`${td} text-end`}>{money(bs.equity.profit_since_opening)}</td></tr>
                  <tr className="font-bold"><td className="px-2 py-1.5 text-xs">{pick('Total equity', 'إجمالي حقوق الملكية')}</td><td className={`${td} text-end`}>{money(bs.equity.total)}</td></tr>
                </tbody></table>
              </div>
              {rec && (
                <div className="bg-white rounded-2xl border border-slate-200 p-3">
                  <h2 className="text-sm font-bold text-slate-800 mb-2">{pick('Ledger against the records', 'الدفتر مقابل السجلات')}</h2>
                  <table className="w-full"><tbody>
                    {([['Suppliers owed', 'مستحق للموردين', rec.payables.ledger, rec.payables.suppliers, rec.payables], ['Customers owe', 'مستحق على العملاء', rec.receivables.ledger, rec.receivables.customers, rec.receivables], ['Insurers owe', 'مستحق على شركات التأمين', rec.insurance.ledger, rec.insurance.claims, rec.insurance]] as const).map(([en, ar, led, sub, r]) => (
                      <tr key={en}>
                        <td className="px-2 py-1.5 text-xs font-medium">{pick(en, ar)}</td>
                        <td className={td}>{pick('Ledger', 'الدفتر')}: {money(led)}</td>
                        <td className={td}>{pick('Records', 'السجلات')}: {money(sub)}</td>
                        <td className={`${td} font-bold ${r.matches ? 'text-emerald-700' : 'text-rose-700'}`}>{r.matches ? pick('Matches', 'متطابق') : `${pick('Difference', 'الفرق')}: ${money(r.difference)}`}</td>
                      </tr>
                    ))}
                  </tbody></table>
                </div>
              )}
              <div className="text-xs font-bold text-slate-700">{bs.balanced ? pick('Balanced', 'متزن') : pick('Not balanced', 'غير متزن')}</div>
            </div>
          )}
          {tab === 'opening' && opening && (
            <form onSubmit={saveOpening} className="bg-white rounded-2xl border border-slate-200 p-4 space-y-3 max-w-xl">
              <p className="text-xs text-slate-600">{opening.recorded ? pick(`Version ${opening.version}, as of ${formatDate(opening.as_of, lang)}. Saving creates a new version; older ones are kept.`, `النسخة ${formatNum(opening.version, lang)} بتاريخ ${formatDate(opening.as_of, lang)}. الحفظ بيعمل نسخة جديدة والقديمة بتتحفظ.`) : pick('Not recorded yet. Enter what the shop had on the opening date.', 'لسه متسجلتش. اكتب اللي كان موجود في المحل يوم الافتتاح.')}</p>
              <label className="block text-xs text-slate-600">{pick('As of date', 'بتاريخ')}
                <input type="date" required value={opForm.as_of} onChange={(e) => setOpForm({ ...opForm, as_of: e.target.value })} className="block w-full px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs" /></label>
              {([['cash', 'Cash in drawer and safe', 'النقدية'], ['bank', 'Bank and cards', 'البنك والبطاقات'], ['payables', 'Owed to suppliers', 'مستحق للموردين'], ['receivables', 'Owed by customers', 'مستحق على العملاء'], ['insurance_receivables', 'Owed by insurers and companies', 'مستحق على شركات التأمين']] as const).map(([k, en, ar]) => (
                <label key={k} className="block text-xs text-slate-600">{pick(en, ar)}
                  <input type="text" inputMode="decimal" value={opForm[k]} onChange={(e) => setOpForm({ ...opForm, [k]: e.target.value })} className="block w-full px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs" /></label>
              ))}
              <label className="block text-xs text-slate-600">{pick('Stock value at cost', 'قيمة المخزون بالتكلفة')}
                <input type="text" inputMode="decimal" value={opForm.inventory} onChange={(e) => setOpForm({ ...opForm, inventory: e.target.value })} className="block w-full px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs" /></label>
              {stockRecords === null
                ? <p className="text-xs text-rose-700">{pick('The item records could not be read for this date, so the opening balances cannot be saved yet.', 'سجلات الأصناف مقدرتش تتقرا في التاريخ ده، فالأرصدة الافتتاحية مش هتتحفظ دلوقتي.')}</p>
                : recordsFor === null
                  ? <p className="text-xs text-slate-500">{pick(`Reading the item records for ${formatDate(opForm.as_of, lang)}...`, `بيقرا سجلات الأصناف في ${formatDate(opForm.as_of, lang)}...`)}</p>
                  : !recordsFor.has
                    ? <p className="text-xs text-slate-500">{pick(`No item records exist for ${formatDate(opForm.as_of, lang)} yet, so there is nothing to compare this figure against. The figure is yours to state; the records agree with it once the shelf is counted.`, `مفيش سجلات أصناف في ${formatDate(opForm.as_of, lang)} لسه، فمفيش حاجة نقارن بيها الرقم. الرقم بتاعك إنت؛ والسجلات هتتفق معاه لما الرف يتجرد.`)}</p>
                    : <p className="text-xs text-slate-500">{pick(`The item records say ${money(recordsFor.value)} on ${formatDate(opForm.as_of, lang)}: ${formatNum(recordsFor.batches, lang)} batch rows at cost. The figure you save is the one you type.`, `سجلات الأصناف بتقول ${money(recordsFor.value)} في ${formatDate(opForm.as_of, lang)}: ${formatNum(recordsFor.batches, lang)} صف دفعة بالتكلفة. الرقم اللي بيتحفظ هو اللي بتكتبه إنت.`)}</p>}
              {recordsFor?.has && recordsFor.unvalued > 0 && (
                <p className="text-xs text-amber-700">{pick(`${formatNum(recordsFor.unvalued, lang)} batches hold stock with no purchase price, so the records carry them as worth nothing.`, `${formatNum(recordsFor.unvalued, lang)} دفعة فيها كمية من غير سعر شراء، فالسجلات شايلاها بصفر.`)}</p>
              )}
              {recordsFor?.has && typedStock !== null && typedStock !== recordsFor.value && (
                <p className="text-xs text-amber-700">{pick(`The figure you entered is ${money(typedStock)} and the item records say ${money(recordsFor.value)} - a difference of ${money(typedStock - recordsFor.value)}. Saving keeps your figure; the difference stays on the sheet until the shelf and the records agree.`,
                  `الرقم اللي كتبته ${money(typedStock)} وسجلات الأصناف بتقول ${money(recordsFor.value)} - الفرق ${money(typedStock - recordsFor.value)}. الحفظ بيسيب رقمك؛ والفرق بيفضل على الميزانية لحد ما الرف والسجلات يتفقوا.`)}</p>
              )}
              <label className="block text-xs text-slate-600">{pick('Note', 'ملاحظة')}
                <input type="text" maxLength={255} value={opForm.note} onChange={(e) => setOpForm({ ...opForm, note: e.target.value })} className="block w-full px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs" /></label>
              <button type="submit" disabled={busy} className="px-4 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer disabled:opacity-50">{pick('Save opening balances', 'حفظ الأرصدة الافتتاحية')}</button>
            </form>
          )}
          {tab === 'opening' && opening && <PartyOpeningPanel asOf={opForm.as_of} onSaved={() => setTick((t) => t + 1)} />}
          {tab === 'periods' && periods && (
            <div className="space-y-3">
              <div className="flex items-center gap-3">
                <span className="text-xs text-slate-600">{pick('Close a finished month freezes its expenses and keeps its figures.', 'قفل الشهر بيجمّد مصروفاته وبيحفظ أرقامه.')}</span>
                {!periods.some((p) => p.month === lastClosedMonth()) && (
                  <button type="button" disabled={busy} onClick={() => closeMonth(lastClosedMonth())} className="px-3 py-1.5 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer disabled:opacity-50">
                    {pick(`Close ${formatMonth(lastClosedMonth(), lang)}`, `قفل شهر ${formatMonth(lastClosedMonth(), lang)}`)}
                  </button>
                )}
              </div>
              {periods.length === 0 ? <p className="text-sm text-slate-500 p-6 text-center">{pick('No month has been closed yet.', 'لسه مفيش شهر اتقفل.')}</p> : (
                <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
                  <table className="w-full">
                    <thead className="bg-slate-50"><tr><th className={th}>{pick('Month', 'الشهر')}</th><th className={th}>{pick('Revenue', 'الإيرادات')}</th><th className={th}>{pick('Net income', 'صافي الدخل')}</th><th className={th}>{pick('Note', 'ملاحظة')}</th><th className={th}></th></tr></thead>
                    <tbody className="divide-y divide-slate-100">
                      {periods.map((p) => (
                        <tr key={p.month}><td className={td}>{formatMonth(p.month, lang)}</td><td className={td}>{money(p.summary.revenue ?? 0)}</td><td className={td}>{money(p.summary.net_income ?? 0)}</td><td className="px-4 py-2.5 text-xs">{p.note}</td>
                          <td className="px-4 py-2.5"><button type="button" disabled={busy} onClick={() => reopenMonth(p.month)} className="text-xs font-bold text-rose-700 cursor-pointer disabled:opacity-50">{pick('Reopen', 'إعادة فتح')}</button></td></tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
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

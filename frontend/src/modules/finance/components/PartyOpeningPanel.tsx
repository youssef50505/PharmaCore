import React, { useCallback, useEffect, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatNum } from '@/shared/i18n/i18n';
import { parseMoney } from '@/shared/lib/countInput';

interface Party { id: number; name_en: string; name_ar: string; balance: number }
interface Recorded { kind: 'supplier' | 'customer'; party_id: number; amount: number }
type Kind = 'supplier' | 'customer';

/** First-day step: what each supplier is owed and what each customer owes. Posts once per party; a recorded amount changes only through the correction (reason required). */
export const PartyOpeningPanel: React.FC<{ asOf: string; onSaved?: () => void }> = ({ asOf, onSaved }) => {
  const { lang } = useApp();
  const pick = (en: string, ar: string) => (lang === 'ar' ? ar : en);
  const [suppliers, setSuppliers] = useState<Party[]>([]);
  const [suppliersTotal, setSuppliersTotal] = useState(0);
  const [customers, setCustomers] = useState<Party[]>([]);
  const [recorded, setRecorded] = useState<Recorded[]>([]);
  const [vals, setVals] = useState<Record<string, string>>({});
  const [already, setAlready] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');

  const load = useCallback(async () => {
    try {
      const supMeta: { total?: number } = {};
      const [s, c, r] = await Promise.all([
        apiRequest<any[]>('/api/suppliers?limit=1000', {}, supMeta), apiRequest<any[]>('/api/customers'), apiRequest<any>('/api/ledger/opening-balances/parties'),
      ]);
      setSuppliers((Array.isArray(s) ? s : []).map((x) => ({ id: x.id, name_en: x.name_en, name_ar: x.name_ar, balance: Number(x.balance_due || 0) })));
      setSuppliersTotal(supMeta.total ?? (Array.isArray(s) ? s.length : 0));
      setCustomers((Array.isArray(c) ? c : []).map((x) => ({ id: x.id, name_en: x.name_en, name_ar: x.name_ar, balance: Number(x.debt_balance || 0) })));
      setRecorded(Array.isArray(r?.parties) ? r.parties : []);
    } catch { /* the tab still works without the list */ }
  }, []);
  useEffect(() => { load(); }, [load]);

  const done = (kind: Kind, id: number) => recorded.find((r) => r.kind === kind && r.party_id === id);
  const key = (kind: Kind, id: number) => `${kind}-${id}`;

  const save = async () => {
    const lines: Record<Kind, { id: number; amount: number }[]> = { supplier: [], customer: [] };
    for (const kind of ['supplier', 'customer'] as Kind[]) {
      for (const p of kind === 'supplier' ? suppliers : customers) {
        const raw = (vals[key(kind, p.id)] || '').trim();
        if (!raw || done(kind, p.id)) continue;
        const n = parseMoney(raw);
        if (n === null || n < 0) { setMsg(pick('Amounts must be zero or more.', 'المبالغ لازم تكون صفر أو أكتر.')); return; }
        if (n > 0) lines[kind].push({ id: p.id, amount: n });
      }
    }
    if (!lines.supplier.length && !lines.customer.length) { setMsg(pick('Type at least one amount.', 'اكتب مبلغ واحد على الأقل.')); return; }
    setBusy(true); setMsg('');
    try {
      await apiRequest('/api/ledger/opening-balances/parties', { method: 'POST', body: JSON.stringify({ as_of: asOf, suppliers: lines.supplier, customers: lines.customer, already_in_balance: already }) });
      setVals({});
      setMsg(pick('Saved. Reconciliation now includes these balances.', 'اتحفظ. المطابقة بقت شاملة الأرصدة دي.'));
      await load(); onSaved?.();
    } catch (e: any) { setMsg(e?.message || pick('Could not save.', 'تعذر الحفظ.')); } finally { setBusy(false); }
  };

  const correct = async (kind: Kind, p: Party) => {
    const cur = done(kind, p.id);
    const raw = window.prompt(pick(`New opening amount for ${p.name_en} (now ${cur?.amount}):`, `المبلغ الافتتاحي الجديد لـ ${p.name_ar || p.name_en} (دلوقتي ${cur?.amount}):`));
    if (raw === null) return;
    const n = parseMoney(raw);
    if (n === null || n < 0) { setMsg(pick('Amounts must be zero or more.', 'المبالغ لازم تكون صفر أو أكتر.')); return; }
    const reason = window.prompt(pick('Reason for the correction (required, it is kept in the audit log):', 'سبب التصحيح (مطلوب وبيتسجل في سجل المراجعة):'));
    if (!reason || reason.trim().length < 5) { setMsg(pick('Give a reason of at least 5 characters.', 'اكتب سبب مش أقل من ٥ حروف.')); return; }
    setBusy(true); setMsg('');
    try {
      await apiRequest('/api/ledger/opening-balances/parties/correct', { method: 'POST', body: JSON.stringify({ kind, party_id: p.id, amount: n, reason: reason.trim() }) });
      setMsg(pick('Corrected and written to the audit log.', 'اتصحح واتسجل في سجل المراجعة.'));
      await load(); onSaved?.();
    } catch (e: any) { setMsg(e?.message || pick('Could not correct.', 'تعذر التصحيح.')); } finally { setBusy(false); }
  };

  const block = (kind: Kind, rows: Party[], title: string) => (
    <div className="space-y-2" data-testid={`party-opening-${kind}`}>
      <h4 className="text-xs font-bold text-slate-800">{title}</h4>
      {rows.length === 0 && <p className="text-xs text-slate-500">{kind === 'supplier' ? pick('No suppliers yet. Add them on the Suppliers page first.', 'لا يوجد موردون بعد. ضيفهم من صفحة الموردين الأول.') : pick('No customers yet.', 'لا يوجد عملاء بعد.')}</p>}
      {rows.map((p) => {
        const r = done(kind, p.id);
        return (
          <div key={p.id} className="flex items-center gap-2 text-xs">
            <span className="flex-1 truncate">{lang === 'ar' ? p.name_ar || p.name_en : p.name_en}</span>
            {r ? (
              <>
                <span className="tabular-nums font-bold" data-testid={`party-recorded-${kind}-${p.id}`}>{formatNum(r.amount, lang)}</span>
                <button type="button" disabled={busy} onClick={() => correct(kind, p)} className="text-teal-700 font-bold cursor-pointer disabled:opacity-50">{pick('Correct', 'تصحيح')}</button>
              </>
            ) : (
              <input type="text" inputMode="decimal" aria-label={lang === 'ar' ? p.name_ar || p.name_en : p.name_en} value={vals[key(kind, p.id)] || ''}
                onChange={(e) => setVals({ ...vals, [key(kind, p.id)]: e.target.value })} className="w-28 px-2 py-1 rounded-lg border border-slate-200 bg-white text-xs text-end" />
            )}
          </div>
        );
      })}
    </div>
  );

  if (!suppliers.length && !customers.length) return null;
  return (
    <section data-testid="party-openings" className="bg-white rounded-2xl border border-slate-200 p-4 space-y-4 max-w-xl">
      <div>
        <h3 className="text-sm font-bold text-slate-900">{pick('Opening balance per supplier and customer', 'الرصيد الافتتاحي لكل مورد وعميل')}</h3>
        <p className="text-xs text-slate-600">{pick(`As of ${asOf}. Each one is saved once. Saving twice never doubles it; changing a saved amount needs a reason.`, `بتاريخ ${asOf}. كل واحد بيتسجل مرة واحدة. الحفظ مرتين مش بيضاعفه، وتغيير مبلغ متسجل محتاج سبب.`)}</p>
      </div>
      {block('supplier', suppliers, pick('What we owe each supplier', 'اللي علينا لكل مورد'))}
      {suppliersTotal > suppliers.length && (
        <p className="text-xs font-bold text-amber-700" data-testid="party-opening-supplier-cap">
          {pick(
            `Showing ${formatNum(suppliers.length, lang)} of ${formatNum(suppliersTotal, lang)} — search on the Suppliers page to reach the rest`,
            `المعروض ${formatNum(suppliers.length, lang)} من ${formatNum(suppliersTotal, lang)} — استخدم البحث في صفحة الموردين للوصول للباقي`,
          )}
        </p>
      )}
      {block('customer', customers, pick('What each customer owes us', 'اللي على كل عميل لينا'))}
      <label className="flex items-start gap-2 text-xs text-slate-600">
        <input type="checkbox" checked={already} onChange={(e) => setAlready(e.target.checked)} className="mt-0.5" />
        <span>{pick('These customer debts were already typed on the customer card before (do not add them again)', 'ديون العملاء دي كانت مكتوبة قبل كده على كارت العميل (متضيفهاش تاني)')}</span>
      </label>
      <div className="flex items-center gap-3">
        <button type="button" disabled={busy} onClick={save} className="px-4 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer disabled:opacity-50">{pick('Save these balances', 'حفظ الأرصدة دي')}</button>
        {msg && <span role="status" className="text-xs text-slate-700">{msg}</span>}
      </div>
    </section>
  );
};

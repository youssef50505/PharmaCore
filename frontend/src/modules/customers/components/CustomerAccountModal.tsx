import React, { useEffect, useRef, useState } from 'react';
import { parseMoney } from '@/shared/lib/countInput';
import { X } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { formatDate } from '@/shared/i18n/i18n';

interface Line { date: string | null; type: 'sale' | 'return' | 'refund' | 'payment' | 'delivery_shortfall'; reference: string; description: string; debit: number; credit: number; balance: number }
interface Statement { opening_balance: number; lines: Line[]; closing_balance: number; current_debt_balance: number; unreconciled: number }

const newKey = () => (typeof crypto !== 'undefined' && 'randomUUID' in crypto ? crypto.randomUUID() : `k-${Date.now()}-${Math.random().toString(36).slice(2)}`);

/** A customer's debt account: the statement, and taking a payment against the debt. */
export const CustomerAccountModal: React.FC<{ customer: { id: number; name_en?: string; name_ar?: string }; onClose: () => void; onChanged?: () => void }> = ({ customer, onClose, onChanged }) => {
  const { user, pick, money, selectedBranchId, notify, lang } = useApp();
  const guard = useSubmitGuard();
  const [st, setSt] = useState<Statement | null>(null);
  const [tick, setTick] = useState(0);
  const [amount, setAmount] = useState('');
  const [method, setMethod] = useState('cash');
  const [note, setNote] = useState('');
  const key = useRef(newKey());

  useEffect(() => {
    let alive = true;
    apiRequest<Statement>(`/api/customers/${customer.id}/statement`)
      .then((s) => { if (alive) setSt(s); })
      .catch((e: any) => { if (alive) notify(e.message, 'error'); });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [customer.id, tick]);

  const owed = st?.current_debt_balance ?? 0;
  const canPay = !!user && ['admin', 'pharmacist', 'assistant', 'cashier'].includes(user.role);
  const pay = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      const v = parseMoney(amount) ?? 0;
      if (!(v > 0)) { notify(pick('Type the amount received.', 'اكتب المبلغ المستلم.'), 'error'); return; }
      if (v > owed + 0.005) { notify(pick('That is more than the customer owes.', 'المبلغ أكبر من مديونية العميل.'), 'error'); return; }
      const branch = selectedBranchId ?? user?.branch_id;
      try {
        await apiRequest(`/api/customers/${customer.id}/payments`, { method: 'POST', body: JSON.stringify({ amount: v, method, branch_id: branch, note: note.trim(), idempotency_key: key.current }) });
        notify(pick('Payment recorded', 'تم تسجيل الدفعة'));
        key.current = newKey(); setAmount(''); setNote(''); setTick((t) => t + 1); onChanged?.();
      } catch (e2: any) { notify(e2.message, 'error'); }
    });
  };

  const typeLabel = (t: Line['type']) => ({ sale: pick('Credit sale', 'بيع آجل'), return: pick('Return', 'مرتجع'), refund: pick('Refund', 'استرجاع'), payment: pick('Payment', 'دفعة'), delivery_shortfall: pick('Door shortfall', 'تحصيل ناقص') })[t];
  const inp = 'block w-full px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs';
  const th = 'px-2 py-2 text-start text-xs font-bold text-slate-500 whitespace-nowrap';
  const td = 'px-2 py-2 text-xs tabular-nums';
  return (
    <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
      <div role="dialog" aria-label={pick('Customer account', 'حساب العميل')} className="bg-white rounded-3xl w-full max-w-3xl max-h-[85vh] overflow-y-auto p-6 shadow-2xl space-y-4">
        <div className="flex justify-between items-center">
          <h3 className="font-bold">{pick(customer.name_en || customer.name_ar || '', customer.name_ar || customer.name_en || '')} · {pick('Account', 'الحساب')}</h3>
          <button type="button" onClick={onClose} aria-label={pick('Close', 'إغلاق')}><X className="w-5 h-5" /></button>
        </div>
        {st && (
          <>
            <div className="grid grid-cols-3 gap-2 text-xs">
              <div className="rounded-xl bg-slate-50 p-3">{pick('Opening', 'الرصيد الافتتاحي')}<div className="font-extrabold tabular-nums text-sm">{money(st.opening_balance)}</div></div>
              <div className="rounded-xl bg-slate-50 p-3">{pick('Closing', 'الرصيد الختامي')}<div className="font-extrabold tabular-nums text-sm">{money(st.closing_balance)}</div></div>
              <div className="rounded-xl bg-amber-50 p-3">{pick('Owes now', 'المديونية الحالية')}<div className="font-extrabold tabular-nums text-sm text-amber-800">{money(st.current_debt_balance)}</div></div>
            </div>
            {st.unreconciled !== 0 && (
              <p className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-xl p-3">
                {pick('Part of this debt is not explained by the movements below (an older balance or a manual edit):', 'جزء من المديونية مش موضح في الحركات اللي تحت (رصيد قديم أو تعديل يدوي):')} <b className="tabular-nums">{money(st.unreconciled)}</b>
              </p>
            )}
            {st.lines.length === 0 ? <p className="text-xs text-slate-500 text-center py-3">{pick('No movements yet.', 'مفيش حركات لسه.')}</p> : (
              <div className="overflow-x-auto"><table className="w-full">
                <thead><tr><th className={th}>{pick('Date', 'التاريخ')}</th><th className={th}>{pick('Type', 'النوع')}</th><th className={th}>{pick('Reference', 'المرجع')}</th><th className={th}>{pick('Owed', 'عليه')}</th><th className={th}>{pick('Paid', 'له')}</th><th className={th}>{pick('Balance', 'الرصيد')}</th></tr></thead>
                <tbody className="divide-y divide-slate-100">
                  {st.lines.map((l, i) => (
                    <tr key={i}>
                      <td className={`${td} whitespace-nowrap`}>{l.date ? formatDate(l.date, lang) : ''}</td>
                      <td className="px-2 py-2 text-xs">{typeLabel(l.type)}</td>
                      <td className={`${td} font-mono`}>{l.reference}</td>
                      <td className={td}>{l.debit ? money(l.debit) : ''}</td>
                      <td className={td}>{l.credit ? money(l.credit) : ''}</td>
                      <td className={`${td} font-bold`}>{money(l.balance)}</td>
                    </tr>
                  ))}
                </tbody>
              </table></div>
            )}
            {canPay && owed > 0 && (
              <form onSubmit={pay} className="grid gap-2 grid-cols-2 md:grid-cols-4 items-end border-t border-slate-100 pt-3">
                <label className="text-xs text-slate-600">{pick('Amount received', 'المبلغ المستلم')}<input type="text" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} className={inp} /></label>
                <label className="text-xs text-slate-600">{pick('Method', 'الطريقة')}
                  <select value={method} onChange={(e) => setMethod(e.target.value)} className={inp}>
                    <option value="cash">{pick('Cash', 'كاش')}</option><option value="card">{pick('Card', 'كارت')}</option><option value="instapay">{pick('InstaPay', 'إنستا باي')}</option><option value="wallet">{pick('Wallet', 'محفظة')}</option>
                  </select></label>
                <label className="text-xs text-slate-600">{pick('Note', 'ملاحظة')}<input value={note} onChange={(e) => setNote(e.target.value)} className={inp} /></label>
                <button type="submit" className="px-4 py-2 rounded-xl bg-emerald-700 text-white text-xs font-bold cursor-pointer">{pick('Take payment', 'استلام دفعة')}</button>
              </form>
            )}
          </>
        )}
      </div>
    </div>
  );
};

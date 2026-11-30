import React from 'react';
import { useApp } from '@/shared/state/AppContext';
import { PAY_LABELS, type Pay } from '@/modules/pos/components/POSTotalsPanel';
import { parseMoney } from '@/shared/lib/countInput';

export interface PayLeg { method: Pay; amount: string }

/** Sum of the typed legs, to the piaster. */
const legNum = (a: string) => parseMoney(a) ?? 0;
export const legsTotal = (legs: PayLeg[]) => Math.round(legs.reduce((a, l) => a + legNum(l.amount), 0) * 100) / 100;

/** The legs the server gets: only legs with an amount. */
export const legsPayload = (legs: PayLeg[]) =>
  legs.filter((l) => legNum(l.amount) > 0).map((l) => ({ method: l.method, amount: legNum(l.amount) }));

/** The method of the biggest leg, kept in payment_method so old reports still read the sale. */
export const largestLegMethod = (legs: PayLeg[]): Pay =>
  legs.reduce((best, l) => (legNum(l.amount) > legNum(best.amount) ? l : best), legs[0]).method;

/** Split-tender editor: two or more legs (method + amount). Removing down to one leg leaves split mode. */
export const POSSplitPayments: React.FC<{ legs: PayLeg[]; setLegs: (l: PayLeg[]) => void; amountDue: number }> = ({ legs, setLegs, amountDue }) => {
  const { lang,  } = useApp();
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);
  const set = (i: number, patch: Partial<PayLeg>) => setLegs(legs.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  const remaining = Math.max(0, Math.round((amountDue - legsTotal(legs)) * 100) / 100);
  return (
    <div className="space-y-1.5" role="group" aria-label={L('تقسيم الدفع', 'Split payment')}>
      {legs.map((l, i) => (
        <div key={i} className="flex gap-1.5 items-center">
          <select
            aria-label={L(`طريقة الدفعة ${i + 1}`, `Payment ${i + 1} method`)}
            value={l.method}
            onChange={(e) => set(i, { method: e.target.value as Pay })}
            className="px-2 py-2 rounded-lg border border-slate-300 bg-white text-[11px] font-bold min-w-0 flex-1"
          >
            {(Object.keys(PAY_LABELS) as Pay[]).map((pm) => <option key={pm} value={pm}>{L(PAY_LABELS[pm].ar, PAY_LABELS[pm].en)}</option>)}
          </select>
          <input
            type="text" inputMode="decimal"
            aria-label={L(`مبلغ الدفعة ${i + 1}`, `Payment ${i + 1} amount`)}
            value={l.amount}
            placeholder={i === legs.length - 1 && remaining > 0 ? String(remaining) : '0'}
            onChange={(e) => set(i, { amount: e.target.value })}
            className="w-24 px-2 py-2 rounded-lg border border-slate-300 bg-white text-sm font-bold tabular-nums"
          />
          <button aria-label={L(`حذف الدفعة ${i + 1}`, `Remove payment ${i + 1}`)} onClick={() => setLegs(legs.length > 2 ? legs.filter((_, j) => j !== i) : [])}
            className="px-2 py-1 text-slate-500 hover:text-rose-700 cursor-pointer">✕</button>
        </div>
      ))}
      <div className="flex gap-2">
        {legs.length < 4 && (
          <button onClick={() => setLegs([...legs, { method: 'cash', amount: '' }])} className="text-[11px] font-bold text-teal-700 cursor-pointer">
            {L('+ دفعة أخرى', '+ Add payment')}
          </button>
        )}
        {remaining > 0 && (
          <button onClick={() => { const i = legs.length - 1; set(i, { amount: String(Math.round((legNum(legs[i].amount) + remaining) * 100) / 100) }); }} className="text-[11px] font-bold text-slate-600 cursor-pointer">
            {L('املأ المتبقي في آخر دفعة', 'Put the rest on the last payment')}
          </button>
        )}
      </div>
    </div>
  );
};

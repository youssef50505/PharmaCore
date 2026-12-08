import React, { useEffect, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatPct } from '@/shared/i18n/i18n';
import { localIsoDate } from '@/shared/i18n/localDate';

export interface EligiblePolicy { id: number; label: string; pct: number; limit: number | null; member_no: string }
interface Pol { id: number; company_id: number; company_name_en: string; company_name_ar: string; member_no: string; coverage_pct: number | null; per_invoice_limit: number | null; valid_from: string | null; valid_to: string | null; is_active: boolean }
interface Co { id: number; default_coverage_pct: number; is_active: boolean }

/** The company share the server will compute: pct of the total, capped by the invoice limit and the total. Display only. */
export const estimateShare = (total: number, p: { pct: number; limit: number | null } | undefined) => {
  if (!p || total <= 0) return 0;
  let s = Math.round(total * p.pct) / 100;
  if (p.limit != null) s = Math.min(s, p.limit);
  return Math.min(s, total);
};

/** Active, in-date policies of the chosen customer. Empty for walk-in customers.
 *
 * `ready` says the list for this customer has finished loading. Until it does, an empty list only means "not asked
 * yet": a cart resumed with an insurer must not lose it to the empty first render.
 */
export function useEligiblePolicies(customerId: number | ''): { policies: EligiblePolicy[]; ready: boolean } {
  const { pick } = useApp();
  const [rows, setRows] = useState<EligiblePolicy[]>([]);
  const [readyFor, setReadyFor] = useState<number | ''>('');
  useEffect(() => {
    if (!customerId) { setRows([]); setReadyFor(''); return; }
    let alive = true;
    setRows([]);  // the previous customer's policies are not this customer's
    Promise.all([apiRequest<Pol[]>(`/api/customers/${customerId}/policies`), apiRequest<Co[]>('/api/insurance/companies')])
      .then(([pols, cos]) => {
        if (!alive) return;
        const d = localIsoDate();
        setRows(pols.filter((p) => {
          const co = cos.find((c) => c.id === p.company_id);
          return p.is_active && co?.is_active && (!p.valid_from || d >= p.valid_from) && (!p.valid_to || d <= p.valid_to);
        }).map((p) => ({
          id: p.id, member_no: p.member_no, limit: p.per_invoice_limit,
          pct: p.coverage_pct ?? cos.find((c) => c.id === p.company_id)?.default_coverage_pct ?? 0,
          label: pick(p.company_name_en, p.company_name_ar || p.company_name_en),
        })));
        setReadyFor(customerId);
      })
      // a read that failed is a finished read: nothing to choose, and the till says so rather than holding a policy
      .catch(() => { if (alive) { setRows([]); setReadyFor(customerId); } });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [customerId]);
  return { policies: rows, ready: customerId !== '' && readyFor === customerId };
}

export const POSInsurancePicker: React.FC<{ policies: EligiblePolicy[]; value: number | ''; onChange: (id: number | '') => void; total: number; selectRef?: React.RefObject<HTMLSelectElement | null>; compact?: boolean }> = ({ policies, value, onChange, total, selectRef, compact = false }) => {
  const { lang, pick, money } = useApp();
  if (policies.length === 0) return null;
  const chosen = policies.find((p) => p.id === value);
  const share = estimateShare(total, chosen);
  // Short register (#2535): the picker keeps its own frame above the threshold; below it the row carries the same
  // four facts on one line - insurer, percentage, company share, customer share - with no card of its own.
  return (
    <div className={compact
      ? 'flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs'
      : 'bg-sky-50 border border-sky-200 rounded-2xl p-3 flex flex-wrap items-center gap-3 text-xs'}>
      <label className={`font-bold text-sky-900 flex items-center ${compact ? 'gap-1' : 'gap-2'}`}>{pick('Insurance', 'التأمين')}
        <select ref={selectRef} aria-label={pick('Insurance policy', 'البوليصة')} value={value} onChange={(e) => onChange(e.target.value ? Number(e.target.value) : '')} className={`px-2 rounded-lg border border-sky-200 bg-white text-xs font-normal ${compact ? 'py-0.5 max-w-[520px] min-w-0' : 'py-1.5'}`}>
          <option value="">{pick('No insurance', 'بدون تأمين')}</option>
          {policies.map((p) => <option key={p.id} value={p.id}>{p.label} · {p.member_no} · {formatPct(p.pct, lang)}</option>)}
        </select>
      </label>
      {chosen && total > 0 && (
        <span className={`tabular-nums text-sky-900 ${compact ? 'whitespace-nowrap' : ''}`}>
          {pick('Company pays', 'الشركة بتدفع')} <b>{money(share)}</b> · {pick('Customer pays', 'العميل بيدفع')} <b>{money(Math.round((total - share) * 100) / 100)}</b>
          {!compact && <span className="text-sky-700"> ({pick('estimate, the system confirms it at checkout', 'تقدير، والنظام بيأكده عند البيع')})</span>}
        </span>
      )}
    </div>
  );
};

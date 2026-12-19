import React, { useEffect, useState } from 'react';
import { parseMoney } from '@/shared/lib/countInput';
import { X } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { customerRecordName } from '@/shared/lib/customerName';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { formatDate, formatPct } from '@/shared/i18n/i18n';
import { isOwnerRole } from '@/shared/lib/roles';
import { DateField } from '@/shared/ui/DateField';

export interface Policy { id: number; customer_id: number; company_id: number; company_name_en: string; company_name_ar: string; member_no: string; coverage_pct: number | null; per_invoice_limit: number | null; valid_from: string | null; valid_to: string | null; is_active: boolean }
interface Company { id: number; name_en: string; name_ar: string; default_coverage_pct: number; is_active: boolean }

const EMPTY = { company_id: '', member_no: '', coverage_pct: '', per_invoice_limit: '', valid_from: '', valid_to: '' };

/** A customer's insurance policies. Everyone can read them; only the owner can add or change one. */
export const PoliciesModal: React.FC<{ customer: { id: number; name_en?: string; name_ar?: string }; onClose: () => void }> = ({ customer, onClose }) => {
  const { user, pick, money, notify, lang } = useApp();
  const guard = useSubmitGuard();
  const owner = isOwnerRole(user?.role);
  const [policies, setPolicies] = useState<Policy[] | null>(null);
  const [companies, setCompanies] = useState<Company[]>([]);
  const [form, setForm] = useState(EMPTY);
  const [editId, setEditId] = useState<number | null>(null);
  const [tick, setTick] = useState(0);
  // A failed read is not "this customer has no insurance": saying so would have the pharmacist bill an
  // insured customer as cash, and the customer paying for what their policy covers.
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    setFailed(false);
    Promise.all([apiRequest<Policy[]>(`/api/customers/${customer.id}/policies`), apiRequest<Company[]>('/api/insurance/companies')])
      .then(([p, c]) => { if (alive) { setPolicies(p); setCompanies(c); } })
      .catch((e: any) => { if (alive) { setFailed(true); notify(e.message, 'error'); } });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [customer.id, tick]);

  const body = (p: typeof EMPTY, active: boolean) => ({
    company_id: Number(p.company_id), member_no: p.member_no.trim(),
    coverage_pct: p.coverage_pct === '' ? null : parseMoney(p.coverage_pct) ?? NaN,
    per_invoice_limit: p.per_invoice_limit === '' ? null : parseMoney(p.per_invoice_limit) ?? NaN,
    valid_from: p.valid_from || null, valid_to: p.valid_to || null, is_active: active,
  });
  const save = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      const b = body(form, true);
      if (!b.company_id) { notify(pick('Choose the company.', 'اختار الشركة.'), 'error'); return; }
      if (b.coverage_pct != null && !(b.coverage_pct >= 0 && b.coverage_pct <= 100)) { notify(pick('Coverage must be between 0 and 100.', 'نسبة التغطية بين 0 و100.'), 'error'); return; }
      if (b.per_invoice_limit != null && !(b.per_invoice_limit >= 0)) { notify(pick('The limit cannot be negative.', 'الحد مينفعش يكون سالب.'), 'error'); return; }
      if (b.valid_from && b.valid_to && b.valid_to < b.valid_from) { notify(pick('The end date is before the start date.', 'تاريخ النهاية قبل البداية.'), 'error'); return; }
      try {
        await apiRequest(editId ? `/api/policies/${editId}` : `/api/customers/${customer.id}/policies`, { method: editId ? 'PUT' : 'POST', body: JSON.stringify(b) });
        notify(pick('Saved', 'تم الحفظ'));
        setForm(EMPTY); setEditId(null); setTick((t) => t + 1);
      } catch (e2: any) { notify(e2.message, 'error'); }
    });
  };
  const toggle = (p: Policy) => guard(async () => {
    try {
      await apiRequest(`/api/policies/${p.id}`, { method: 'PUT', body: JSON.stringify({ company_id: p.company_id, member_no: p.member_no, coverage_pct: p.coverage_pct, per_invoice_limit: p.per_invoice_limit, valid_from: p.valid_from, valid_to: p.valid_to, is_active: !p.is_active }) });
      setTick((t) => t + 1);
    } catch (e: any) { notify(e.message, 'error'); }
  });

  const inp = 'block w-full px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs';
  const td = 'px-2 py-2 text-xs tabular-nums';
  return (
    <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
      <div role="dialog" aria-label={pick('Insurance policies', 'بوالص التأمين')} className="bg-white rounded-3xl w-full max-w-2xl max-h-[85vh] overflow-y-auto p-6 shadow-2xl space-y-4">
        <div className="flex justify-between items-center">
          <h3 className="font-bold">{customerRecordName(customer, lang)} · {pick('Insurance policies', 'بوالص التأمين')}</h3>
          <button type="button" onClick={onClose} aria-label={pick('Close', 'إغلاق')}><X className="w-5 h-5" /></button>
        </div>
        {failed && (
          <div data-testid="policies-failed" className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800 space-y-2">
            <div>{pick('Could not read this customer\'s insurance policies.', 'مش قادرين نقرا بوالص تأمين العميل.')}</div>
            <button type="button" onClick={() => setTick((t) => t + 1)} className="px-3 py-1.5 rounded-lg border border-rose-300 bg-white text-xs font-bold cursor-pointer">
              {pick('Try again', 'جرّب تاني')}
            </button>
          </div>
        )}
        {!failed && policies && policies.length === 0 && <p className="text-xs text-slate-500 text-center py-4">{pick('No policies yet.', 'لا توجد بوالص بعد.')}</p>}
        {!failed && policies && policies.length > 0 && (
          <table className="w-full"><tbody className="divide-y divide-slate-100">
            {policies.map((p) => (
              <tr key={p.id} className={p.is_active ? '' : 'opacity-60'}>
                <td className="px-2 py-2 text-xs font-medium">{pick(p.company_name_en, p.company_name_ar || p.company_name_en)}</td>
                <td className={td}>{p.member_no}</td>
                <td className={td}>{p.coverage_pct == null ? pick('Company default', 'نسبة الشركة') : <bdi dir="ltr">{formatPct(p.coverage_pct, lang)}</bdi>}</td>
                <td className={td}>{p.per_invoice_limit == null ? '' : `${pick('Limit', 'الحد')} ${money(p.per_invoice_limit)}`}</td>
                <td className={`${td} whitespace-nowrap`}>{p.valid_from ? formatDate(p.valid_from, lang) : ''}{p.valid_to ? ` → ${formatDate(p.valid_to, lang)}` : ''}</td>
                {owner && (
                  <td className="px-2 py-2 flex gap-1">
                    <button type="button" onClick={() => { setEditId(p.id); setForm({ company_id: String(p.company_id), member_no: p.member_no, coverage_pct: p.coverage_pct == null ? '' : String(p.coverage_pct), per_invoice_limit: p.per_invoice_limit == null ? '' : String(p.per_invoice_limit), valid_from: p.valid_from || '', valid_to: p.valid_to || '' }); }} className="px-2 py-1 rounded-lg border border-slate-200 text-xs font-bold cursor-pointer">{pick('Edit', 'تعديل')}</button>
                    <button type="button" onClick={() => toggle(p)} className="px-2 py-1 rounded-lg text-xs font-bold text-slate-600 cursor-pointer">{p.is_active ? pick('Deactivate', 'إيقاف') : pick('Activate', 'تفعيل')}</button>
                  </td>
                )}
              </tr>
            ))}
          </tbody></table>
        )}
        {owner && (
          <form onSubmit={save} className="grid gap-2 grid-cols-2 md:grid-cols-3 items-end border-t border-slate-100 pt-3">
            <label className="text-xs text-slate-600">{pick('Company', 'الشركة')}
              <select value={form.company_id} onChange={(e) => setForm({ ...form, company_id: e.target.value })} className={inp}>
                <option value="">{pick('Choose...', 'اختار...')}</option>
                {companies.filter((c) => c.is_active || String(c.id) === form.company_id).map((c) => <option key={c.id} value={c.id}>{pick(c.name_en, c.name_ar || c.name_en)} ({formatPct(c.default_coverage_pct, lang)})</option>)}
              </select></label>
            <label className="text-xs text-slate-600">{pick('Member no', 'رقم العضوية')}<input value={form.member_no} onChange={(e) => setForm({ ...form, member_no: e.target.value })} className={inp} /></label>
            <label className="text-xs text-slate-600">{pick('Own coverage % (blank = company default)', 'نسبة خاصة % (فاضي = نسبة الشركة)')}<input type="text" inputMode="decimal" value={form.coverage_pct} onChange={(e) => setForm({ ...form, coverage_pct: e.target.value })} className={inp} /></label>
            <label className="text-xs text-slate-600">{pick('Limit per invoice', 'الحد للفاتورة')}<input type="text" inputMode="decimal" value={form.per_invoice_limit} onChange={(e) => setForm({ ...form, per_invoice_limit: e.target.value })} className={inp} /></label>
            <label className="text-xs text-slate-600">{pick('Valid from', 'سارية من')}<DateField value={form.valid_from} onChange={(v) => setForm({ ...form, valid_from: v })} className={inp} /></label>
            <label className="text-xs text-slate-600">{pick('Valid to', 'سارية حتى')}<DateField value={form.valid_to} onChange={(v) => setForm({ ...form, valid_to: v })} className={inp} /></label>
            <div className="flex gap-2">
              <button type="submit" className="px-4 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer">{editId ? pick('Save changes', 'حفظ التعديلات') : pick('Add policy', 'إضافة بوليصة')}</button>
              {editId && <button type="button" onClick={() => { setEditId(null); setForm(EMPTY); }} className="px-3 py-2 rounded-xl border border-slate-300 text-xs font-bold cursor-pointer">{pick('Cancel', 'إلغاء')}</button>}
            </div>
          </form>
        )}
      </div>
    </div>
  );
};

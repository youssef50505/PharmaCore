import React, { useEffect, useRef, useState } from 'react';
import { apiDownload, apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { parseMoney } from '@/shared/lib/countInput';
import { formatDate } from '@/shared/i18n/i18n';
import { LoadError } from '@/shared/ui/LoadError';
import { SkeletonList } from '@/shared/ui/Skeleton';
import { digitsToAscii } from '@/shared/lib/countInput';
import { FileDown } from 'lucide-react';

interface Company { id: number; name_en: string; name_ar: string; kind: 'insurer' | 'company'; phone: string; contact_person: string; default_coverage_pct: number; notes: string; is_active: boolean }
interface Line { claim_id: number; sale_id: number; invoice_number: string; date: string | null; customer: string; member_no: string; invoice_total: number; coverage_pct: number; company_share: number; reversed: number; settled: number; outstanding: number; credit?: number }
interface Drawer { id: number; branch_id: number; name: string; open_shift_id: number | null }
interface Statement { company: Company; lines: Line[]; totals: { opening: number; claimed: number; reversed: number; settled: number; closing: number; outstanding: number; credit?: number }; settlements: { id: number; amount: number; method: string; reference: string; note: string; created_at: string | null }[] }

const EMPTY = { name_en: '', name_ar: '', kind: 'insurer' as 'insurer' | 'company', phone: '', contact_person: '', default_coverage_pct: '80', notes: '' };
const EMPTY_PAY = { amount: '', method: 'bank', reference: '', note: '', drawer: '' };

/** The month the paper falls back to when no period was chosen, so a statement is never printed for "all time". */
const currentMonthRange = () => {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  const month = `${now.getFullYear()}-${pad(now.getMonth() + 1)}`;
  return { from: `${month}-01`, to: `${month}-${pad(new Date(now.getFullYear(), now.getMonth() + 1, 0).getDate())}` };
};

/** Insurance and company accounts (owner): who covers what, what each company still owes, and the money received. */
export const InsurancePage: React.FC = () => {
  const { pick, money, notify, lang, selectedBranchId } = useApp();
  const guard = useSubmitGuard();
  const [companies, setCompanies] = useState<Company[]>([]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState(false);
  const [tick, setTick] = useState(0);
  const [form, setForm] = useState(EMPTY);
  const [editId, setEditId] = useState<number | null>(null);
  const [stmt, setStmt] = useState<Statement | null>(null);
  const [stmtTick, setStmtTick] = useState(0);
  const [stmtId, setStmtId] = useState<number | null>(null);
  const [period, setPeriod] = useState({ from: '', to: '' });
  const [pay, setPay] = useState(EMPTY_PAY);
  const [drawers, setDrawers] = useState<Drawer[]>([]);
  const [editActive, setEditActive] = useState(true);
  // One key per exact payment (company + body): a retry after a dropped answer replays it instead of
  // recording the money twice. A map, not one slot: an uncertain payment on company A must survive the
  // user opening company B and coming back, so its key is never displaced by another company's key.
  const payKeys = useRef<Record<string, string>>({});

  useEffect(() => {
    let alive = true;
    setLoading(true); setErr(false);
    apiRequest<Company[]>('/api/insurance/companies?include_inactive=true')
      .then((c) => { if (alive) { setCompanies(c); setLoading(false); } })
      .catch(() => { if (alive) { setErr(true); setLoading(false); } });
    return () => { alive = false; };
  }, [tick]);

  useEffect(() => {
    if (stmtId == null) return;
    let alive = true;
    // The screen and the paper must cover the same period: a date the user picks here is the period the PDF prints.
    const q = new URLSearchParams();
    if (period.from) q.set('from', period.from);
    if (period.to) q.set('to', period.to);
    apiRequest<Statement>(`/api/insurance/companies/${stmtId}/statement${q.toString() ? `?${q}` : ''}`)
      .then((s) => { if (alive) setStmt(s); })
      .catch((e: any) => { if (alive) notify(e.message, 'error'); });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stmtId, stmtTick, period.from, period.to]);

  useEffect(() => {
    let alive = true;
    const q = selectedBranchId ? `?branch_id=${selectedBranchId}` : '';
    apiRequest<Drawer[]>(`/api/registers${q}`)
      .then((rows) => { if (alive) setDrawers(rows.filter((r) => r.open_shift_id)); })
      .catch(() => { if (alive) setDrawers([]); });
    return () => { alive = false; };
  }, [selectedBranchId, stmtId]);

  const save = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      const pct = parseMoney(form.default_coverage_pct);
      if (!form.name_en.trim() || pct == null || !(pct >= 0 && pct <= 100)) { notify(pick('Type the company name and a coverage between 0 and 100.', 'اكتب اسم الشركة ونسبة تغطية بين 0 و100.'), 'error'); return; }
      // editing keeps the company's own status: saving a deactivated insurer must not quietly switch it back on
      const body = { ...form, name_en: form.name_en.trim(), name_ar: form.name_ar.trim(), default_coverage_pct: pct, is_active: editId ? editActive : true };
      try {
        await apiRequest(editId ? `/api/insurance/companies/${editId}` : '/api/insurance/companies', { method: editId ? 'PUT' : 'POST', body: JSON.stringify(body) });
        notify(pick('Saved', 'تم الحفظ'));
        // The open statement shows the company header, so refresh it when that company was just edited.
        if (editId != null && editId === stmtId) setStmtTick((t) => t + 1);
        setForm(EMPTY); setEditId(null); setEditActive(true); setTick((t) => t + 1);
      } catch (e2: any) { notify(e2.message, 'error'); }
    });
  };
  const toggle = (c: Company) => guard(async () => {
    try {
      await apiRequest(`/api/insurance/companies/${c.id}`, { method: 'PUT', body: JSON.stringify({ ...c, is_active: !c.is_active }) });
      setTick((t) => t + 1);
    } catch (e: any) { notify(e.message, 'error'); }
  });
  const settle = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      const amount = parseMoney(pay.amount) ?? NaN;
      if (!(amount > 0)) { notify(pick('Type the amount received.', 'اكتب المبلغ المستلم.'), 'error'); return; }
      if (amount > (stmt?.totals.closing ?? 0) + 0.005) { notify(pick('That is more than the company owes.', 'المبلغ أكبر من المستحق على الشركة.'), 'error'); return; }
      if (!window.confirm(pick(`Record ${money(amount)} received from ${stmt?.company.name_en}? It is applied to the oldest open claims first.`, `تسجيل استلام ${money(amount)} من ${stmt?.company.name_ar || stmt?.company.name_en}؟ بيتخصم من أقدم المطالبات الأول.`))) return;
      try {
        // cash paid into a drawer: that drawer's expected cash counts it, so the close matches. Blank: the safe.
        const drawer = pay.method === 'cash' && pay.drawer ? drawers.find((d) => String(d.id) === pay.drawer) : undefined;
        const body = JSON.stringify({ amount, method: pay.method, reference: pay.reference.trim(), note: pay.note.trim(),
          ...(drawer ? { branch_id: drawer.branch_id, shift_id: drawer.open_shift_id } : {}) });
        const sig = `${stmtId}:${body}`;
        payKeys.current[sig] ||= `settle-${stmtId}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
        await apiRequest(`/api/insurance/companies/${stmtId}/settlements`, { method: 'POST', headers: { 'Idempotency-Key': payKeys.current[sig] }, body });
        delete payKeys.current[sig]; // confirmed: the next genuinely new payment mints a fresh key
        notify(pick('Payment recorded', 'تم تسجيل الدفعة'));
        setPay(EMPTY_PAY); setStmtTick((t) => t + 1);
      } catch (e2: any) { notify(e2.message, 'error'); }
    });
  };

  // Opening the statement of the company that is already open refreshes it instead of blanking the panel,
  // and the payment form never carries one company's typed amount over to another company. The retry key
  // stays: its signature holds the company id, so a kept key can only replay against its own company.
  const openStatement = (c: Company) => {
    setPay(EMPTY_PAY);
    if (stmtId === c.id) { setStmtTick((t) => t + 1); return; }
    setStmtId(c.id); setStmt(null);
  };
  const closeStatement = () => { setStmtId(null); setStmt(null); setPay(EMPTY_PAY); };

  // No period chosen: the paper covers the current month, and the screen is moved to it first so the two agree.
  const downloadStatement = (id: number) => {
    const chosen = period.from || period.to ? period : currentMonthRange();
    if (chosen !== period) setPeriod(chosen);
    const q = new URLSearchParams({ from: chosen.from, to: chosen.to, lang });
    apiDownload(`/api/insurance/companies/${id}/statement.pdf?${q}`, `insurance-${id}-statement.pdf`)
      .catch((e: any) => notify(e?.message || pick('The download failed. Try again.', 'التحميل فشل. حاول تاني.'), 'error'));
  };
  const th = 'px-3 py-2.5 text-start text-xs font-bold text-slate-500 whitespace-nowrap';
  const td = 'px-3 py-2.5 text-xs tabular-nums';
  const inp = 'block w-full px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs';
  const day = (s: string | null) => (s ? formatDate(s, lang) : '');
  const methodName = (m: string) => (m === 'bank' ? pick('Bank transfer', 'تحويل بنكي') : m === 'cash' ? pick('Cash', 'كاش') : m === 'cheque' ? pick('Cheque', 'شيك') : m);
  const kind = (k: string) => (k === 'insurer' ? pick('Insurer', 'شركة تأمين') : pick('Company', 'شركة متعاقدة'));
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-extrabold text-slate-800">{pick('Insurance and company accounts', 'التأمين وحسابات الشركات')}</h1>
      <form onSubmit={save} className="bg-white rounded-2xl border border-slate-200 p-3 grid gap-2 md:grid-cols-4 items-end">
        <label className="text-xs text-slate-600">{pick('Name (English)', 'الاسم (إنجليزي)')}<input value={form.name_en} onChange={(e) => setForm({ ...form, name_en: e.target.value })} className={inp} /></label>
        <label className="text-xs text-slate-600">{pick('Name (Arabic)', 'الاسم (عربي)')}<input value={form.name_ar} onChange={(e) => setForm({ ...form, name_ar: e.target.value })} className={inp} /></label>
        <label className="text-xs text-slate-600">{pick('Type', 'النوع')}
          <select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value as 'insurer' | 'company' })} className={inp}>
            <option value="insurer">{kind('insurer')}</option><option value="company">{kind('company')}</option>
          </select></label>
        <label className="text-xs text-slate-600">{pick('Default coverage %', 'نسبة التغطية %')}<input type="text" inputMode="decimal" value={form.default_coverage_pct} onChange={(e) => setForm({ ...form, default_coverage_pct: e.target.value })} className={inp} /></label>
        <label className="text-xs text-slate-600">{pick('Phone', 'التليفون')}<input inputMode="tel" value={form.phone} onChange={(e) => setForm({ ...form, phone: digitsToAscii(e.target.value) })} className={inp} dir="ltr" /></label>
        <label className="text-xs text-slate-600">{pick('Contact person', 'المسؤول')}<input value={form.contact_person} onChange={(e) => setForm({ ...form, contact_person: e.target.value })} className={inp} /></label>
        <label className="text-xs text-slate-600 md:col-span-1">{pick('Notes', 'ملاحظات')}<input value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} className={inp} /></label>
        <div className="flex gap-2">
          <button type="submit" className="px-4 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer">{editId ? pick('Save changes', 'حفظ التعديلات') : pick('Add company', 'إضافة شركة')}</button>
          {editId && <button type="button" onClick={() => { setEditId(null); setForm(EMPTY); setEditActive(true); }} className="px-3 py-2 rounded-xl border border-slate-300 text-xs font-bold cursor-pointer">{pick('Cancel', 'إلغاء')}</button>}
        </div>
      </form>
      {err ? <LoadError onRetry={() => setTick((t) => t + 1)} /> : loading ? <SkeletonList rows={3} label={pick('Loading companies', 'جاري تحميل الشركات')} /> : companies.length === 0 ? (
        <p className="text-sm text-slate-500 p-6 text-center">{pick('No insurance companies yet.', 'مفيش شركات تأمين لسه.')}</p>
      ) : (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
          <table className="w-full">
            <thead className="bg-slate-50"><tr>
              <th className={th}>{pick('Company', 'الشركة')}</th><th className={th}>{pick('Type', 'النوع')}</th><th className={th}>{pick('Coverage', 'التغطية')}</th>
              <th className={th}>{pick('Contact', 'التواصل')}</th><th className={th}>{pick('Status', 'الحالة')}</th><th className={th}><span className="sr-only">{pick('Actions', 'إجراءات')}</span></th>
            </tr></thead>
            <tbody className="divide-y divide-slate-100">
              {companies.map((c) => (
                <tr key={c.id} className={c.is_active ? '' : 'opacity-60'}>
                  <td className="px-3 py-2.5 text-xs font-medium">{pick(c.name_en, c.name_ar || c.name_en)}</td>
                  <td className={td}>{kind(c.kind)}</td>
                  <td className={td}><bdi dir="ltr">{c.default_coverage_pct}%</bdi></td>
                  <td className={td}>
                    <span className="inline-flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                      {c.contact_person && <span>{c.contact_person}</span>}
                      {c.phone && <bdi dir="ltr" className="text-slate-500">{c.phone}</bdi>}
                    </span>
                  </td>
                  <td className={td}>{c.is_active ? pick('Active', 'نشطة') : pick('Inactive', 'موقوفة')}</td>
                  <td className="px-3 py-2.5"><div className="flex flex-wrap gap-1.5">
                    <button type="button" onClick={() => openStatement(c)} aria-expanded={stmtId === c.id} aria-controls="insurance-statement"
                      className={`px-3 py-1.5 rounded-lg border text-xs font-bold cursor-pointer ${stmtId === c.id ? 'border-teal-700 bg-teal-700 text-white' : 'border-slate-200'}`}>{pick('Statement', 'كشف الحساب')}</button>
                    <button type="button" onClick={() => { setEditId(c.id); setEditActive(c.is_active); setForm({ name_en: c.name_en, name_ar: c.name_ar, kind: c.kind, phone: c.phone, contact_person: c.contact_person, default_coverage_pct: String(c.default_coverage_pct), notes: c.notes }); }} className="px-3 py-1.5 rounded-lg border border-slate-200 text-xs font-bold cursor-pointer">{pick('Edit', 'تعديل')}</button>
                    <button type="button" onClick={() => toggle(c)} className="px-3 py-1.5 rounded-lg text-xs font-bold text-slate-600 cursor-pointer">{c.is_active ? pick('Deactivate', 'إيقاف') : pick('Activate', 'تفعيل')}</button>
                  </div></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {stmt && (
        <section id="insurance-statement" aria-label={pick('Company statement', 'كشف حساب الشركة')} className="bg-white rounded-2xl border border-slate-200 p-4 space-y-3">
          <div className="flex flex-wrap items-end justify-between gap-2">
            <h2 className="text-sm font-bold text-slate-800">{pick(stmt.company.name_en, stmt.company.name_ar || stmt.company.name_en)}</h2>
            <div className="flex flex-wrap items-end gap-2">
              <label className="text-xs text-slate-600">{pick('From', 'من')}
                <input type="date" value={period.from} onChange={(e) => setPeriod((p) => ({ ...p, from: e.target.value }))} className={inp} /></label>
              <label className="text-xs text-slate-600">{pick('To', 'إلى')}
                <input type="date" value={period.to} onChange={(e) => setPeriod((p) => ({ ...p, to: e.target.value }))} className={inp} /></label>
              <button type="button" data-testid="download-insurance-statement-pdf" onClick={() => downloadStatement(stmt.company.id)} className="px-3 py-1.5 rounded-lg border border-teal-700 text-teal-800 text-xs font-bold cursor-pointer inline-flex items-center gap-1"><FileDown className="w-3.5 h-3.5" />{pick('Statement PDF', 'كشف الحساب PDF')}</button>
              <button type="button" onClick={closeStatement} aria-label={pick('Close statement', 'إغلاق كشف الحساب')} className="px-2.5 py-1 rounded-lg border border-slate-200 text-xs font-bold text-slate-600 cursor-pointer">{pick('Close', 'إغلاق')}</button>
            </div>
          </div>
          {/* The five cards are one running balance, the same one the printed statement prints: what was owed before
              the period, what moved inside it, and what is owed at its end. A card that answers a different window
              than the cards beside it cannot be reconciled with them (#1847). */}
          <div className="grid grid-cols-2 md:grid-cols-5 gap-2 text-xs">
            <div className="rounded-xl bg-slate-50 p-3">{pick('Opening', 'رصيد سابق')}<div className="font-extrabold tabular-nums text-sm">{money(stmt.totals.opening)}</div></div>
            <div className="rounded-xl bg-slate-50 p-3">{pick('Claimed', 'المطالبات')}<div className="font-extrabold tabular-nums text-sm">{money(stmt.totals.claimed)}</div></div>
            <div className="rounded-xl bg-slate-50 p-3">{pick('Reversed by returns', 'مرتجعات')}<div className="font-extrabold tabular-nums text-sm">{money(stmt.totals.reversed)}</div></div>
            <div className="rounded-xl bg-slate-50 p-3">{pick('Received', 'المستلم')}<div className="font-extrabold tabular-nums text-sm">{money(stmt.totals.settled)}</div></div>
            <div className="rounded-xl bg-amber-50 p-3">{stmt.totals.closing < -0.005
              ? pick('In credit', 'رصيد دائن') : pick('Still owed', 'المتبقي')}<div className="font-extrabold tabular-nums text-sm text-amber-800">{stmt.totals.closing < -0.005
              ? money(-stmt.totals.closing) : money(stmt.totals.closing)}</div></div>
          </div>
          {stmt.lines.length === 0 ? <p className="text-xs text-slate-500">{pick('No claims yet.', 'مفيش مطالبات لسه.')}</p> : (
            <div className="overflow-x-auto"><table className="w-full">
              <thead><tr>
                <th className={th}>{pick('Invoice', 'الفاتورة')}</th><th className={th}>{pick('Date', 'التاريخ')}</th><th className={th}>{pick('Customer', 'العميل')}</th><th className={th}>{pick('Member no', 'رقم العضوية')}</th>
                <th className={th}>{pick('Coverage', 'التغطية')}</th><th className={th}>{pick('Company share', 'حصة الشركة')}</th><th className={th}>{pick('Received', 'المستلم')}</th><th className={th}>{pick('Owed', 'المتبقي')}</th>
              </tr></thead>
              <tbody className="divide-y divide-slate-100">
                {stmt.lines.map((l) => (
                  <tr key={l.claim_id}>
                    <td className={`${td} font-mono`}><bdi dir="ltr">{l.invoice_number}</bdi></td><td className={`${td} whitespace-nowrap`}>{day(l.date)}</td><td className="px-3 py-2.5 text-xs">{l.customer}</td>
                    <td className={td}><bdi dir="ltr">{l.member_no}</bdi></td><td className={td}><bdi dir="ltr">{l.coverage_pct}%</bdi></td><td className={td}>{money(l.company_share)}</td><td className={td}>{money(l.settled)}</td>
                    <td className={`${td} font-bold`}>{l.credit && l.credit > 0
                      ? `${money(l.credit)} ${pick('credit', 'دائن')}` : money(l.outstanding)}</td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          )}
          <form onSubmit={settle} className="grid gap-2 md:grid-cols-5 items-end border-t border-slate-100 pt-3">
            <label className="text-xs text-slate-600">{pick('Amount received', 'المبلغ المستلم')}<input type="text" inputMode="decimal" value={pay.amount} onChange={(e) => setPay({ ...pay, amount: e.target.value })} className={inp} /></label>
            <label className="text-xs text-slate-600">{pick('Method', 'الطريقة')}
              <select value={pay.method} onChange={(e) => setPay({ ...pay, method: e.target.value })} className={inp}>
                <option value="bank">{pick('Bank transfer', 'تحويل بنكي')}</option><option value="cash">{pick('Cash', 'كاش')}</option><option value="cheque">{pick('Cheque', 'شيك')}</option>
              </select></label>
            <label className="text-xs text-slate-600">{pick('Reference', 'المرجع')}<input value={pay.reference} onChange={(e) => setPay({ ...pay, reference: e.target.value })} className={inp} /></label>
            <label className="text-xs text-slate-600">{pick('Note', 'ملاحظة')}<input value={pay.note} onChange={(e) => setPay({ ...pay, note: e.target.value })} className={inp} /></label>
            <button type="submit" className="px-4 py-2 rounded-xl bg-emerald-700 text-white text-xs font-bold cursor-pointer">{pick('Record payment', 'تسجيل الدفعة')}</button>
          </form>
          {pay.method === 'cash' && (
            <div className="grid gap-2">
              <label className="text-xs text-slate-600">{pick('Cash paid into', 'الكاش اتحفظ فين')}
                <select value={pay.drawer} onChange={(e) => setPay({ ...pay, drawer: e.target.value })} className={inp}>
                  <option value="">{pick('The safe (not a drawer)', 'الخزنة (مش الدرج)')}</option>
                  {drawers.map((d) => <option key={d.id} value={String(d.id)}>{pick(`Drawer: ${d.name}`, `الدرج: ${d.name}`)}</option>)}
                </select></label>
              {!pay.drawer && (
                <p className="text-[11px] text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-2 py-1.5">
                  {pick('Cash from a company goes to the safe, never the till: a drawer count cannot include money it did not take. Pick a drawer only if the cash went into that drawer.',
                        'كاش الشركة بيتحفظ في الخزنة، مش في الدرج: جرد الدرج مش بيعرف فلوس هو ماخدهاش. اختار درج بس لو الكاش دخل الدرج ده.')}
                </p>
              )}
            </div>
          )}
          {stmt.settlements.length > 0 && (
            <div>
              <h3 className="text-xs font-bold text-slate-500 mb-1">{pick('Payments received', 'الدفعات المستلمة')}</h3>
              <table className="w-full"><tbody>
                {stmt.settlements.map((s) => (
                  <tr key={s.id}><td className={`${td} whitespace-nowrap`}>{day(s.created_at)}</td><td className={`${td} font-bold`}>{money(s.amount)}</td><td className={td}>{methodName(s.method)}</td><td className={td}><bdi dir="ltr">{s.reference}</bdi></td><td className="px-3 py-2.5 text-xs">{s.note}</td></tr>
                ))}
              </tbody></table>
            </div>
          )}
        </section>
      )}
    </div>
  );
};

import React, { useEffect, useRef, useState } from 'react';
import { printPage } from '@/shared/lib/print';
import { localizeDigits } from '@/shared/i18n/i18n';
import { formatDateTime } from '@/shared/i18n/dateFormat';
import { Wallet, PlayCircle, Lock, Repeat, Printer, ReceiptText } from 'lucide-react';
import { apiRequest, retryKeyFor } from '@/shared/api/api';
import { parseMoney } from '@/shared/lib/countInput';
import { useApp } from '@/shared/state/AppContext';
import { useAbortSignal, useMountSignal } from '@/shared/hooks/useAbortSignal';
import { LoadError } from '@/shared/ui/LoadError';
import { SkeletonList } from '@/shared/ui/Skeleton';
import { isOwnerRole } from '@/shared/lib/roles';

const methodLabel: Record<string, { en: string; ar: string }> = {
  cash: { en: 'Cash', ar: 'كاش' },
  card: { en: 'Card', ar: 'كارت' },
  instapay: { en: 'InstaPay', ar: 'إنستاباي' },
  wallet: { en: 'Wallet', ar: 'محفظة' },
  credit: { en: 'Credit', ar: 'آجل' },
};

const isResponsible = (shift: any, id: number) => !!(shift?.members || []).find((m: any) => m.id === id && m.is_responsible);

/** Whether this person holds the drawer: the owner, or a member of the shift (after a handover, the one responsible).
 *  The server refuses a count, a cash-out or a handover from anyone else, so the page must not offer them. */
const holdsDrawer = (shift: any, user: any) => {
  if (!shift || !user) return false;
  if (['admin', 'owner'].includes(String(user.role || ''))) return true;
  const me = (shift.members || []).find((m: any) => m.id === user.id);
  if (!me) return false;
  const handedOver = (shift.handovers || []).length > 0;
  return handedOver ? !!me.is_responsible : true;
};

/** Cash that came into the drawer but is not a sale: driver collections, a customer paying off debt, company cash.
 *  The person's net counts all of it, so the column shows it and every row adds up to the drawer. */
const otherCashIn = (p: any) =>
  Number(p.cash_delivery_remittances || 0) + Number(p.cash_debt_collections || 0) + Number(p.cash_claim_settlements || 0);

export const ShiftsPage: React.FC = () => {
  const { user, lang, money, pick, notify, selectedBranchId } = useApp();
  const nextSignal = useAbortSignal();
  const getMountSignal = useMountSignal();
  const ar = lang === 'ar';
  const fmtDT = (v: string | null) => formatDateTime(v, lang);
  const isOwner = !!user?.permissions?.see_expected_cash;
  // the variance of the whole shift, not only its last tenure: a shortage handed over mid-shift is in the handover
  // rows and has to show in the list too, or it reads as a drawer that matched (#1705)
  const shiftVariance = (h: any) => Number(h.shift_difference ?? h.difference ?? 0);
  const [cur, setCur] = useState<any>(null);
  const [history, setHistory] = useState<any[]>([]);
  // Typed digits may be Arabic-Indic; '' means zero (same as the old number inputs).
  const cash = (raw: string): number => parseMoney(raw) ?? 0;
  const cashOk = (raw: string): boolean => raw.trim() === '' || parseMoney(raw) !== null;
  const [opening, setOpening] = useState('0');
  const [regId, setRegId] = useState('');
  const [newDrawer, setNewDrawer] = useState('');
  const [counted, setCounted] = useState('');
  const [notes, setNotes] = useState('');
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState('');
  const [needReason, setNeedReason] = useState(false);
  const [closeReason, setCloseReason] = useState('');
  const [needCloseReason, setNeedCloseReason] = useState(false);
  const [staff, setStaff] = useState<any[]>([]);
  const [members, setMembers] = useState<number[]>([]);
  const [summary, setSummary] = useState('');
  // the drawer is opened at what it was last counted at unless the cashier changes it, and a change is named
  const [floatNotice, setFloatNotice] = useState<any>(null);
  const openingTouched = useRef(false);
  const [handTo, setHandTo] = useState('');
  const [handCounted, setHandCounted] = useState('');
  const [handReason, setHandReason] = useState('');
  const [handNeedReason, setHandNeedReason] = useState(false);
  const [slip, setSlip] = useState<any>(null);
  const [co, setCo] = useState({ category: 'utilities', description: '', amount: '', reference_no: '' });
  const coCats: Record<string, [string, string]> = { utilities: ['Utilities (electricity, water, internet)', 'مرافق (كهرباء، مياه، إنترنت)'], maintenance: ['Maintenance', 'صيانة'], supplies: ['Supplies (bags, paper, cleaning)', 'مستلزمات (أكياس، ورق، نضافة)'], transport: ['Transport / delivery', 'مواصلات وتوصيل'], purchases: ['Purchases (stock bought for the pharmacy)', 'مشتريات'], hawader: ['Hawader', 'هوادر'], other: ['Other', 'أخرى'] };
  const [rejectNote, setRejectNote] = useState<Record<number, string>>({});

  const qs = isOwner && selectedBranchId ? `?branch_id=${selectedBranchId}` : '';
  const [err, setErr] = useState('');
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  const retry = () => { setErr(''); setTick((t) => t + 1); };
  const load = async () => {
    const signal = nextSignal();
    try {
      setErr('');
      const [c, h] = await Promise.all([apiRequest<any>(`/api/shifts/current${qs}`, { signal }), apiRequest<any[]>(`/api/shifts${qs}`, { signal })]);
      setCur(c);
      setHistory(h);
    } catch (e: any) {
      if (e?.name === 'AbortError') return;
      setErr(e?.message || 'تعذر تحميل الشفتات');
    } finally {
      if (!signal.aborted) setLoading(false);
    }
  };
  useEffect(() => {
    load();
  }, [selectedBranchId, tick]);
  // the opener confirms the drawer's last count instead of remembering it: prefill once, never over typing
  useEffect(() => {
    if (!cur || cur.shift || openingTouched.current) return;
    const regs = (cur.registers || []).filter((r: any) => r.is_active !== false);
    const target = regs.length === 1 ? regs[0] : regs.find((r: any) => String(r.id) === regId);
    if (target?.last_closed) setOpening(String(target.last_closed.counted_cash));
  }, [cur, regId]);
  useEffect(() => {
    // only roles that may list staff ask for the list (the others would get 403)
    if (!user?.permissions?.view_staff || !user?.permissions?.close_shift) return;
    apiRequest<any[]>('/api/users', { signal: getMountSignal() }).then((u) => setStaff(u.filter((x) => x.is_active !== false))).catch((e) => { if (e?.name !== 'AbortError') setStaff([]); });
  }, [user?.permissions?.view_staff, user?.permissions?.close_shift]);

  const cashOutKeys = useRef<Record<string, string>>({}); // a retry after a dropped connection reuses the key: the drawer is charged once
  const busyRef = useRef(false);
  const onHand = useRef(false);
  const act = async (fn: () => Promise<any>, okIn: string | ((r: any) => string), extra?: (r: any) => string) => {
    // ref guard: a second activation in the same tick (double-click, Enter key) must not fire twice
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    try {
      const res = await fn();
      const ok = typeof okIn === 'function' ? okIn(res) : okIn;
      const more = extra ? extra(res) : '';
      // One place says it. The banner below stays on the page after a toast would have gone, so toasting the same
      // sentence as well made the page show it twice for four seconds: the pharmacist read one sentence twice, and a
      // strict selector for it resolved to two elements. The toast is kept for refusals, which the banner never shows.
      const done = more ? `${ok}. ${more}` : ok;
      setSummary(done);
      setCounted('');
      setNotes('');
      setReason('');
      setNeedReason(false);
      setCloseReason('');
      setNeedCloseReason(false);
      setMembers([]);
      setHandTo('');
      setHandCounted('');
      setHandReason('');
      setHandNeedReason(false);
      await load();
      return res;
    } catch (e: any) {
      const msg = String(e.message);
      // a refusal the api layer knows is said in Arabic, which drops the code prefix the server puts in front of
      // its detail; the thrown error carries the code itself, so branch on that and keep the prefix as a fallback
      const refusal = String(e?.code || msg);
      if (refusal.startsWith('close_reason_required')) {
        // the owner is closing a drawer they did not hold: that asks why, not why the count is short
        setNeedCloseReason(true);
        notify(ar ? 'انت بتقفل درج حد تاني. اكتب السبب.' : 'You are closing someone else\'s drawer. Write why.', 'error');
      } else if (refusal.startsWith('handover_reason_required')) {
        // the drawer does not change hands until the reason is written: ask for it on the handover box, not the close
        setNeedReason(false);
        setHandNeedReason(true);
        notify(ar ? 'عدد التسليم مش مطابق. اكتب السبب قبل ما تسلم الدرج.' : 'The handover count does not match. Write the reason before you hand the drawer over.', 'error');
      } else if (refusal.startsWith('reason_required')) {
        setNeedReason(!onHand.current);
        setHandNeedReason(onHand.current);
        notify(ar ? 'الدرج مش مطابق. اكتب السبب.' : 'The drawer does not match. Write the reason.', 'error');
      } else notify(msg, 'error');
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };

  const shift = cur?.shift;
  const regList = (cur?.registers || []).filter((r: any) => r.is_active !== false);
  const chosenReg = regList.length === 1 ? regList[0] : regList.find((r: any) => String(r.id) === regId);
  const lastCount = chosenReg?.last_closed || null;
  const fig = shift?.figures;
  const expected: number | undefined = fig?.expected_cash;
  const diffPreview = isOwner && expected !== undefined && counted !== '' ? cash(counted) - expected : null;
  const closerRoles = ['shift_manager', 'pharmacist', 'admin'];
  const handoverTargets: any[] = (staff.length ? staff : (shift?.members || []).map((m: any) => ({ id: m.id, name: m.name, role: m.role })))
    .filter((u: any) => u.id !== user?.id && closerRoles.includes(u.role) && (staff.length ? true : !isResponsible(shift, u.id)));
  const card = 'bg-white rounded-2xl border border-slate-200';

  // the close slip lists the delivery cash per person; the total is their sum (older slips carry no such field)
  const slipDoorCash = slip ? Number(slip.cash_delivery_remittances ?? (slip.by_person || []).reduce((t: number, p: any) => t + Number(p.cash_delivery_remittances || 0), 0)) : 0;
  return (
    <div className="space-y-5 max-w-4xl">
      <div>
        <h3 className="font-bold text-slate-900 flex items-center gap-2"><Wallet className="w-5 h-5 text-teal-700" />{ar ? 'الشفت والدرج' : 'Shift & Cash Drawer'}</h3>
        <p className="text-xs text-slate-500">{ar ? 'افتح الشفت، وفي آخره عدّ الدرج واقفل' : 'Open the shift, count the drawer at the end and close it'}</p>
      </div>
      {err && <LoadError onRetry={retry} />}
      {!err && loading && !cur && <SkeletonList label={ar ? 'جاري تحميل الشفت' : 'Loading shift'} />}

      {summary && <div data-testid="close-summary" className="rounded-2xl bg-emerald-50 border border-emerald-200 text-emerald-900 text-sm font-semibold p-4">{summary}</div>}

      {floatNotice && (
        <div data-testid="float-notice" className="rounded-2xl bg-amber-50 border border-amber-200 text-amber-900 p-4">
          <div className="font-bold text-sm">{ar ? 'الدرج اتفتح بمبلغ مختلف عن آخر عدّ' : 'The drawer was opened at a different amount than it was counted at'}</div>
          <p className="text-xs mt-1">
            {ar
              ? `آخر عدّ للدرج كان ${money(floatNotice.last_counted_cash)}${floatNotice.last_closed_by ? ` (${pick(floatNotice.last_closed_by.en, floatNotice.last_closed_by.ar)})` : ''}، وانت فتحته بـ${money(floatNotice.opening_cash)}. لو الفكة اتحطت في الخزنة، ده طبيعي.`
              : `It was counted at ${money(floatNotice.last_counted_cash)}${floatNotice.last_closed_by ? ` (${pick(floatNotice.last_closed_by.en, floatNotice.last_closed_by.ar)})` : ''} when the last shift closed, and you opened it at ${money(floatNotice.opening_cash)}. If the float went to the safe, that is expected.`}
          </p>
          <button onClick={() => setFloatNotice(null)} className="mt-2 text-xs font-bold underline">{ar ? 'تمام' : 'Got it'}</button>
        </div>
      )}

      {!shift && (
        <div className={`${card} p-5 space-y-3`}>
          <div className="font-bold text-sm">{ar ? 'مفيش شفت مفتوح' : 'No shift is open'}</div>
          {cur?.can_open ? (
            <div className="flex items-end gap-3 flex-wrap">
              {(cur?.registers?.length || 0) > 0 && (
                <label className="text-xs text-slate-500">
                  {ar ? 'الدرج (الكاشير)' : 'Drawer (cashier)'}
                  <select aria-label={ar ? 'الدرج' : 'Drawer'} value={regId} onChange={(e) => {
                    setRegId(e.target.value);
                    openingTouched.current = false;
                    const r = (cur?.registers || []).find((x: any) => String(x.id) === e.target.value);
                    setOpening(r?.last_closed ? String(r.last_closed.counted_cash) : '0');
                  }} className="max-lg:min-h-[44px] block mt-1 px-3 py-2 rounded-xl border border-slate-200 text-sm w-48 bg-white">
                    {(cur.registers.length > 1 || !regId) && <option value="">{ar ? 'اختار الدرج...' : 'Choose a drawer...'}</option>}
                    {cur.registers.filter((r: any) => r.is_active).map((r: any) => <option key={r.id} value={String(r.id)}>{r.name}</option>)}
                  </select>
                </label>
              )}
              <label className="text-xs text-slate-500">
                {ar ? 'الكاش في الدرج عند الفتح (ج.م)' : 'Cash in the drawer at opening (EGP)'}
                <input max={100000000} inputMode="decimal" type="text" value={opening} onChange={(e) => { if (cashOk(e.target.value)) { openingTouched.current = true; setOpening(e.target.value); } }} className="max-lg:min-h-[44px] block mt-1 px-3 py-2 rounded-xl border border-slate-200 text-sm w-48" />
                {lastCount && (
                  <span data-testid="last-count" className="block mt-1 text-[11px] text-slate-500">
                    {ar ? 'آخر عدّ للدرج' : 'Last drawer count'} {money(lastCount.counted_cash)}
                    {lastCount.closed_by ? ` · ${pick(lastCount.closed_by.en, lastCount.closed_by.ar)}` : ''}
                    {lastCount.closed_at ? ` · ${fmtDT(lastCount.closed_at)}` : ''}
                  </span>
                )}
              </label>
              <button disabled={busy || ((cur?.registers?.length || 0) > 1 && !regId)} onClick={async () => {
                const res = await act(() => apiRequest('/api/shifts/open', { method: 'POST', body: JSON.stringify({ opening_cash: cash(opening), branch_id: cur?.branch_id, register_id: regId ? Number(regId) : undefined, member_ids: members }) }), ar ? 'تم فتح الشفت' : 'Shift opened');
                setFloatNotice(res?.float_notice || null);
              }} className="max-lg:min-h-[44px] inline-flex items-center gap-1.5 px-4 py-2.5 min-h-10 rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-xs font-bold cursor-pointer">
                <PlayCircle className="w-4 h-4" />{ar ? 'فتح الشفت' : 'Open shift'}
              </button>
              {staff.length > 0 && (
                <div className="w-full">
                  <div className="text-xs text-slate-500 mb-1">{ar ? 'الموظفين في الشفت (أنت المسؤول)' : 'Staff in this shift (you are responsible)'}</div>
                  <div className="flex flex-wrap gap-2">
                    {staff.filter((u) => !isOwnerRole(u.role)).map((u) => (
                      <label key={u.id} className={`px-3 py-1.5 rounded-full border text-xs cursor-pointer has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-teal-600 has-[:focus-visible]:ring-offset-1 ${members.includes(u.id) ? 'bg-teal-700 text-white border-teal-700' : 'bg-white border-slate-200'}`}>
                        <input type="checkbox" className="sr-only" checked={members.includes(u.id)} onChange={() => setMembers(members.includes(u.id) ? members.filter((x) => x !== u.id) : [...members, u.id])} />
                        {pick(u.full_name_en, u.full_name_ar)}
                      </label>
                    ))}
                  </div>
                </div>
              )}
            </div>
          ) : (
            <p className="text-xs text-slate-500">{ar ? 'مش مسموحلك تفتح الشفت. اطلب من المالك يفتحه أو يدّيك الصلاحية.' : 'You are not allowed to open the shift. Ask the owner to open it or give you permission.'}</p>
          )}
        </div>
      )}

      {(cur?.open_shifts?.length || 0) > 1 && (
        <div className={`${card} p-4`} data-testid="open-drawers">
          <div className="text-sm font-bold text-slate-800 mb-2">{ar ? 'الأدراج المفتوحة دلوقتي' : 'Drawers open now'}</div>
          <ul className="text-xs space-y-1">
            {cur.open_shifts.map((o: any) => (
              <li key={o.id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-slate-50 px-3 py-2">
                <span className="font-bold text-slate-700">{o.register_name || (ar ? 'درج بدون اسم' : 'Unnamed drawer')}</span>
                <span className="text-slate-500">{o.opened_by ? pick(o.opened_by.en, o.opened_by.ar) : ''} • {fmtDT(o.opened_at)}</span>
              </li>
            ))}
          </ul>
          <p className="text-[11px] text-slate-500 mt-2">{ar ? 'الفاتورة بتتسجل على درج شفتك.' : 'A sale is recorded on the drawer of your shift.'}</p>
        </div>
      )}

      {isOwner && (
        <div className={`${card} p-4`} data-testid="add-drawer">
          <div className="text-sm font-bold text-slate-800 mb-1">{ar ? 'أدراج الفرع' : 'Branch drawers'}</div>
          <p className="text-[11px] text-slate-500 mb-2">
            {ar ? 'درج لكل كاشير. العدّ آخر اليوم لكل درج لوحده.' : 'One drawer per cashier. The end-of-day count is per drawer.'}
          </p>
          <div className="flex items-end gap-2 flex-wrap">
            <label className="text-xs text-slate-500">
              {ar ? 'درج جديد (مثلاً: كاشير 2)' : 'New drawer (e.g. Counter 2)'}
              <input aria-label={ar ? 'اسم الدرج الجديد' : 'New drawer name'} maxLength={60} value={newDrawer} onChange={(e) => setNewDrawer(e.target.value)} className="max-lg:min-h-[44px] block mt-1 px-3 py-2 rounded-xl border border-slate-200 text-sm w-56" />
            </label>
            <button disabled={busy || !newDrawer.trim()} onClick={() => act(() => apiRequest('/api/registers', { method: 'POST', body: JSON.stringify({ name: newDrawer.trim(), branch_id: cur?.branch_id }) }), ar ? 'تمت إضافة الدرج' : 'Drawer added').then(() => setNewDrawer(''))} className="max-lg:min-h-[44px] px-4 py-2 min-h-10 rounded-xl border border-teal-700 text-teal-800 hover:bg-teal-50 disabled:opacity-50 text-xs font-bold cursor-pointer">
              {ar ? 'إضافة درج' : 'Add drawer'}
            </button>
          </div>
        </div>
      )}

      {shift && (
        <div className={`${card} p-5 space-y-4`}>
          <div className="flex justify-between flex-wrap gap-2">
            <div>
              <div className="font-bold text-sm text-emerald-700">{ar ? 'الشفت مفتوح' : 'Shift is open'}</div>
              <div className="text-xs text-slate-500">{ar ? 'فتحه' : 'Opened by'} {pick(shift.opened_by.en, shift.opened_by.ar)} • {fmtDT(shift.opened_at)}</div>
            </div>
            <div className="text-xs text-slate-500 text-end">
              {pick(shift.branch_name_en, shift.branch_name_ar)}
              {shift.register_name ? <span data-testid="shift-drawer" className="ms-2 inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-teal-50 text-teal-800 font-bold">{ar ? 'درج' : 'Drawer'}: {shift.register_name}</span> : null}
            </div>
          </div>
          {shift.members?.length > 0 && (
            <div className="flex flex-wrap gap-2 text-[11px]">
              {shift.members.map((m: any) => (
                <span key={m.id} className={`px-2.5 py-1 rounded-full ${m.is_responsible ? 'bg-teal-700 text-white' : 'bg-slate-100 text-slate-700'}`}>
                  {pick(m.name.en, m.name.ar)}{m.is_responsible ? (ar ? ' (المسؤول)' : ' (responsible)') : ''}
                </span>
              ))}
            </div>
          )}

          {fig && (
            <>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                <div className="p-3 rounded-xl bg-slate-50"><div className="text-[11px] text-slate-500">{ar ? 'مبيعات الشفت' : 'Shift sales'}</div><div className="font-extrabold whitespace-nowrap">{money(fig.sales_total)}</div></div>
                <div className="p-3 rounded-xl bg-slate-50"><div className="text-[11px] text-slate-500">{ar ? 'عدد الفواتير' : 'Invoices'}</div><div className="font-extrabold">{fig.invoices}</div></div>
                {fig.by_method.map((m: any) => (
                  <div key={m.method} className="p-3 rounded-xl bg-slate-50"><div className="text-[11px] text-slate-500">{methodLabel[m.method] ? (ar ? methodLabel[m.method].ar : methodLabel[m.method].en) : m.method}</div><div className="font-bold">{money(m.amount)}</div></div>
                ))}
              </div>
              {isOwner && expected !== undefined && (
                <div className="p-4 rounded-2xl bg-teal-50 border border-teal-200">
                  <div className="text-xs text-teal-800 font-bold">{ar ? 'الكاش المتوقع في الدرج الآن' : 'Expected cash in the drawer now'}</div>
                  <div className="text-2xl sm:text-3xl font-extrabold text-teal-800 mt-1">{money(expected)}</div>
                  <div className="text-[11px] text-teal-700 mt-1" data-testid="drawer-breakdown">
                    {ar ? 'افتتاح' : 'Opening'} {money(shift.opening_cash)} + {ar ? 'مبيعات كاش' : 'cash sales'} {money(fig.cash_sales)}{fig.cash_delivery_remittances > 0 ? <> + {ar ? 'تحصيلات التوصيل' : 'delivery collections'} {money(fig.cash_delivery_remittances)}</> : null}{fig.cash_debt_collections > 0 ? <> + {ar ? 'تحصيل ديون' : 'debt collections'} {money(fig.cash_debt_collections)}</> : null}{fig.cash_claim_settlements > 0 ? <> + {ar ? 'كاش شركات' : 'company cash'} {money(fig.cash_claim_settlements)}</> : null} − {ar ? 'مرتجعات' : 'refunds'} {money(fig.cash_refunds)} − {ar ? 'مصروفات' : 'expenses'} {money(fig.cash_expenses + fig.cash_supplier_payments)}{(fig.cash_statutory_settlements || 0) > 0 ? <> − {ar ? 'مدفوع للتأمينات والضرائب' : 'paid to the authority'} {money(fig.cash_statutory_settlements)}</> : null}
                  </div>
                </div>
              )}
              {isOwner && (shift.by_person || []).length > 0 && (
                <div className="rounded-2xl border border-slate-200 overflow-x-auto" data-testid="drawer-by-person">
                  <div className="px-4 py-2 text-xs font-bold text-slate-700 bg-slate-50">{ar ? 'حركة الدرج حسب الشخص' : 'Drawer movement by person'}</div>
                  <table className="w-full text-xs">
                    <thead className="text-slate-500">
                      <tr>
                        <th className="px-3 py-2 text-start">{ar ? 'الموظف' : 'Person'}</th>
                        <th className="px-3 py-2 text-end">{ar ? 'كاش مبيعات' : 'Cash sales'}</th>
                        <th className="px-3 py-2 text-end">{ar ? 'تحصيلات أخرى' : 'Other cash in'}</th>
                        <th className="px-3 py-2 text-end">{ar ? 'مرتجعات كاش' : 'Cash refunds'}</th>
                        <th className="px-3 py-2 text-end">{ar ? 'مصروفات' : 'Expenses'}</th>
                        <th className="px-3 py-2 text-end">{ar ? 'الصافي' : 'Net'}</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {shift.by_person.map((p: any) => (
                        <tr key={p.user_id}>
                          <td className="px-3 py-2 font-bold whitespace-nowrap">{pick(p.name.en, p.name.ar)} <span className="text-slate-500 font-mono" dir="ltr">{p.session_ids.map((x: number) => `#${localizeDigits(String(x), lang)}`).join(' ')}</span></td>
                          <td className="px-3 py-2 text-end whitespace-nowrap">{money(p.cash_sales)}</td>
                          <td className="px-3 py-2 text-end whitespace-nowrap">{money(otherCashIn(p))}</td>
                          <td className="px-3 py-2 text-end whitespace-nowrap">{money(p.cash_refunds)}</td>
                          <td className="px-3 py-2 text-end whitespace-nowrap">{money(p.cash_expenses + p.cash_supplier_payments)}</td>
                          <td className="px-3 py-2 text-end font-bold whitespace-nowrap">{money(p.net)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}

          {shift.can_close && holdsDrawer(shift, user) && (isOwner || isResponsible(shift, user!.id)) && (
            <div className="border-t border-slate-100 pt-4 space-y-3" data-testid="handover-panel">
              <div className="font-bold text-sm flex items-center gap-1.5"><Repeat className="w-4 h-4 text-teal-700" />{ar ? 'تسليم الدرج لزميل' : 'Hand the drawer to a colleague'}</div>
              <p className="text-xs text-slate-500">{isOwner ? (ar ? 'المتوقع ظاهر لك كمالك.' : 'You see the expected amount as the owner.') : (ar ? 'عدّ الكاش اللي في الدرج واكتبه من غير ما تعرف المتوقع. الشيفت يفضل مفتوح.' : 'Count the cash in the drawer without seeing the expected amount. The shift stays open.')}</p>
              <div className="flex gap-3 flex-wrap items-end">
                <label className="text-xs text-slate-500">
                  {ar ? 'المستلم' : 'Taking over'}
                  <select value={handTo} onChange={(e) => setHandTo(e.target.value)} className="block mt-1 px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200 text-sm w-48">
                    <option value="">{ar ? 'اختار' : 'Choose'}</option>
                    {handoverTargets.map((u: any) => <option key={u.id} value={u.id}>{pick(u.full_name_en ?? u.name?.en, u.full_name_ar ?? u.name?.ar)}</option>)}
                  </select>
                </label>
                <label className="text-xs text-slate-500">
                  {ar ? 'المعدود للتسليم (ج.م)' : 'Drawer count to hand over (EGP)'}
                  <input max={100000000} inputMode="decimal" type="text" value={handCounted} onChange={(e) => { if (cashOk(e.target.value)) setHandCounted(e.target.value); }} className="max-lg:min-h-[44px] block mt-1 px-3 py-2 rounded-xl border border-slate-200 text-sm w-40" />
                </label>
                <button
                  disabled={busy || handCounted === '' || !handTo}
                  onClick={() => { onHand.current = true; return act(() => apiRequest(`/api/shifts/${shift.id}/handover`, { method: 'POST', body: JSON.stringify({ to_user_id: Number(handTo), counted_cash: cash(handCounted), difference_reason: handReason }) }), ar ? 'تم تسليم الدرج' : 'Drawer handed over'); }}
                  className="px-5 py-2.5 max-lg:min-h-[44px] rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-xs font-bold cursor-pointer"
                >
                  {ar ? 'تسليم الدرج' : 'Hand over'}
                </button>
              </div>
              {handNeedReason && (
                <label className="text-xs text-slate-500 block">
                  {ar ? 'سبب العجز أو الزيادة (مطلوب)' : 'Reason for the shortage or surplus (required)'}
                  <input value={handReason} maxLength={255} onChange={(e) => setHandReason(e.target.value)} className="block mt-1 px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200 text-sm w-full" />
                </label>
              )}
            </div>
          )}
          {(shift.handovers || []).length > 0 && (
            <div className="text-[11px] text-slate-600 space-y-1" data-testid="handover-log">
              <div className="font-bold">{ar ? 'تسليمات الدرج' : 'Drawer handovers'}</div>
              {shift.handovers.map((h: any) => (
                <div key={h.id}>
                  {fmtDT(h.at)} • {pick(h.from.en, h.from.ar)} → {pick(h.to.en, h.to.ar)}
                  {isOwner && h.counted_cash !== undefined && ` • ${ar ? 'معدود' : 'counted'} ${money(h.counted_cash)} • ${ar ? 'متوقع' : 'expected'} ${money(h.expected_cash)} • ${ar ? 'فرق' : 'diff'} ${money(h.difference)}${h.reason ? ` (${h.reason})` : ''}`}
                </div>
              ))}
            </div>
          )}

          {shift.can_close && user?.permissions?.manage_drawer && (
            <div className="border-t border-slate-100 pt-4 space-y-3" data-testid="cashout-panel">
              <div className="font-bold text-sm flex items-center gap-1.5"><ReceiptText className="w-4 h-4 text-amber-600" />{ar ? 'مصروف من الدرج (فاتورة كهرباء، إنترنت...)' : 'Paid from the drawer (electricity, internet...)'}</div>
              <p className="text-xs text-slate-500">{ar ? 'سجّل أي فلوس خرجت من الدرج هنا. بتتخصم من المتوقع فمش هيظهر عجز، وبتتكتب في إيصال القفل والمدير بيشوفها.' : 'Record cash paid out of the drawer here. It lowers the expected cash so no shortage shows, appears on the closing slip, and the owner sees it.'}</p>
              {!holdsDrawer(shift, user) ? (
                <p className="text-xs text-slate-500" data-testid="drawer-not-yours">
                  {ar ? 'الدرج مش بتاعك، فمش من حقك تسجل مصروف منه. اللي ماسك الدرج أو المالك يسجله.' : 'This is not your drawer, so you cannot record cash out of it. The person holding it or the owner records it.'}
                </p>
              ) : (
                <>
              <div className="flex gap-2 flex-wrap items-end">
                <select aria-label={ar ? 'نوع المصروف' : 'Cash-out category'} value={co.category} onChange={(e) => setCo({ ...co, category: e.target.value })} className="px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200 bg-white text-xs">
                  {Object.keys(coCats).map((k) => <option key={k} value={k}>{ar ? coCats[k][1] : coCats[k][0]}</option>)}
                </select>
                <input aria-label={ar ? 'سبب المصروف' : 'Cash-out description'} placeholder={ar ? 'السبب (مثلا فاتورة كهرباء)' : 'Reason (e.g. electricity bill)'} value={co.description} maxLength={255} onChange={(e) => setCo({ ...co, description: e.target.value })} className="max-lg:min-h-[44px] px-3 py-2 rounded-xl border border-slate-200 text-xs flex-1 min-w-[160px]" />
                <input max={1000000} inputMode="decimal" aria-label={ar ? 'مبلغ المصروف' : 'Cash-out amount'} type="text" placeholder={ar ? 'المبلغ' : 'Amount'} value={co.amount} onChange={(e) => { if (cashOk(e.target.value)) setCo({ ...co, amount: e.target.value }); }} className="max-lg:min-h-[44px] px-3 py-2 rounded-xl border border-slate-200 text-xs w-28" />
                <input aria-label={ar ? 'رقم الإيصال' : 'Receipt no.'} placeholder={ar ? 'رقم الإيصال' : 'Receipt no.'} value={co.reference_no} maxLength={80} onChange={(e) => setCo({ ...co, reference_no: e.target.value })} className="max-lg:min-h-[44px] px-3 py-2 rounded-xl border border-slate-200 text-xs w-32" />
                <button
                  disabled={busy || co.description.trim().length < 3 || !(cash(co.amount) > 0)}
                  onClick={() => act(async () => { const body = JSON.stringify({ category: co.category, description: co.description, amount: cash(co.amount), reference_no: co.reference_no }); const sig = `${shift.id}:${body}`; const r = await apiRequest<any>(`/api/shifts/${shift.id}/cash-out`, { method: 'POST', headers: { 'Idempotency-Key': retryKeyFor(cashOutKeys.current, sig) }, body }); delete cashOutKeys.current[sig]; setCo({ category: co.category, description: '', amount: '', reference_no: '' }); return r; }, (r: any) => r?.pending ? (ar ? `المبلغ فوق ${money(r.threshold)}، اتبعت للمالك للموافقة ومش هيتخصم من المتوقع غير لما يوافق` : `Above ${money(r.threshold)}: sent to the owner for approval, expected cash is unchanged until approved`) : (ar ? 'اتسجل المصروف من الدرج' : 'Drawer payment recorded'))}
                  className="px-4 py-2 max-lg:min-h-[44px] rounded-xl bg-amber-600 hover:bg-amber-700 disabled:opacity-50 text-white text-xs font-bold cursor-pointer"
                >
                  {ar ? 'تسجيل' : 'Record'}
                </button>
              </div>
              {shift.cash_out_threshold > 0 && !isOwner && (
                <p className="text-[11px] text-slate-500" data-testid="cashout-threshold-hint">{ar ? `أي مبلغ فوق ${money(shift.cash_out_threshold)} لازم المالك يوافق عليه، واكتب رقم الإيصال أو ملاحظة.` : `Anything above ${money(shift.cash_out_threshold)} needs the owner's approval. Add the receipt number or a note.`}</p>
              )}
                </>
              )}
              {(shift.cash_out_requests || []).length > 0 && (
                <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 space-y-2" data-testid="cashout-requests">
                  <div className="text-xs font-bold text-amber-800">{ar ? 'مصروفات مستنية موافقة المالك' : 'Cash-outs waiting for the owner'}</div>
                  {shift.cash_out_requests.map((r: any) => (
                    <div key={r.id} className="flex flex-wrap items-center gap-2 text-xs">
                      <span className="font-medium flex-1 min-w-[140px]">{r.description} <span className="text-slate-500">({pick(r.by.en, r.by.ar)}{r.reference_no ? ` • ${ar ? 'إيصال' : 'receipt'} ${r.reference_no}` : ''})</span></span>
                      <span className="font-bold text-rose-600">{money(r.amount)}</span>
                      {isOwner ? (
                        <>
                          <button disabled={busy} onClick={() => act(() => apiRequest(`/api/cash-out-requests/${r.id}/approve`, { method: 'POST' }), ar ? 'اتوافق على المصروف' : 'Approved')} className="px-3 py-1 rounded-lg bg-teal-700 text-white font-bold cursor-pointer">{ar ? 'موافقة' : 'Approve'}</button>
                          <input maxLength={255} aria-label={ar ? 'سبب الرفض' : 'Reject reason'} placeholder={ar ? 'سبب الرفض' : 'Reason'} value={rejectNote[r.id] || ''} onChange={(e) => setRejectNote({ ...rejectNote, [r.id]: e.target.value })} className="px-2 py-1 rounded-lg border border-slate-200 w-28" />
                          <button disabled={busy || (rejectNote[r.id] || '').trim().length < 3} onClick={() => act(() => apiRequest(`/api/cash-out-requests/${r.id}/reject`, { method: 'POST', body: JSON.stringify({ note: rejectNote[r.id] }) }), ar ? 'اترفض المصروف' : 'Rejected')} className="px-3 py-1 rounded-lg bg-rose-600 disabled:opacity-50 text-white font-bold cursor-pointer">{ar ? 'رفض' : 'Reject'}</button>
                        </>
                      ) : (
                        <button disabled={busy} onClick={() => act(() => apiRequest(`/api/cash-out-requests/${r.id}`, { method: 'DELETE' }), ar ? 'اتلغى الطلب' : 'Request cancelled')} className="text-[11px] font-bold text-rose-600 cursor-pointer max-lg:min-h-[44px] max-lg:inline-flex max-lg:items-center">{ar ? 'إلغاء الطلب' : 'Cancel request'}</button>
                      )}
                    </div>
                  ))}
                </div>
              )}
              {(shift.cash_outs || []).length > 0 && (
                <table className="w-full text-xs" data-testid="cashout-list">
                  <tbody className="divide-y divide-slate-100">
                    {shift.cash_outs.map((c: any) => (
                      <tr key={c.id}>
                        <td className="py-1.5 text-slate-500">{fmtDT(c.at)}</td>
                        <td className="py-1.5 text-slate-500">{coCats[c.category] ? (ar ? coCats[c.category][1].split(' (')[0] : coCats[c.category][0].split(' (')[0]) : c.category}</td>
                        <td className="py-1.5 font-medium">{c.description}</td>
                        <td className="py-1.5 text-slate-500">{c.reference_no ? `${ar ? 'إيصال' : 'Receipt'} ${c.reference_no}` : (ar ? 'بدون إيصال' : 'no receipt')}</td>
                        <td className="py-1.5 text-slate-500">{pick(c.by.en, c.by.ar)}</td>
                        <td className="py-1.5 text-end font-bold text-rose-600">{money(c.amount)}</td>
                        <td className="max-lg:min-h-[44px] py-1.5 text-end">{(isOwner || c.by_id === user?.id) && <button disabled={busy} onClick={() => window.confirm(ar ? 'إلغاء التسجيل ده؟' : 'Cancel this entry?') && act(() => apiRequest(`/api/shifts/${shift.id}/cash-out/${c.id}`, { method: 'DELETE' }), ar ? 'اتلغى' : 'Cancelled')} className="text-[11px] font-bold text-rose-600 disabled:opacity-50 cursor-pointer">{ar ? 'إلغاء' : 'Cancel'}</button>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}

          {shift.can_close && !holdsDrawer(shift, user) ? (
            <p className="border-t border-slate-100 pt-4 text-xs text-slate-500" data-testid="close-not-yours">
              {ar ? 'الدرج مش بتاعك، فمش من حقك تقفله. اللي ماسكه أو المالك يقفله.' : 'This is not your drawer, so you cannot close it. The person holding it or the owner closes it.'}
            </p>
          ) : shift.can_close ? (
            <div className="border-t border-slate-100 pt-4 space-y-3">
              <div className="font-bold text-sm flex items-center gap-1.5"><Lock className="w-4 h-4 text-rose-600" />{ar ? 'قفل الشفت' : 'Close the shift'}</div>
              {!isOwner && <p className="text-xs text-slate-500">{ar ? 'عدّ الكاش اللي في الدرج واكتبه. الفرق بيوصل للمدير.' : 'Count the cash in the drawer and type it. The owner sees the difference.'}</p>}
              <div className="flex gap-3 flex-wrap items-end">
                <label className="text-xs text-slate-500">
                  {ar ? 'الكاش المعدود (ج.م)' : 'Counted cash (EGP)'}
                  <input max={100000000} inputMode="decimal" type="text" value={counted} onChange={(e) => { if (cashOk(e.target.value)) setCounted(e.target.value); }} className="max-lg:min-h-[44px] block mt-1 px-3 py-2 rounded-xl border border-slate-200 text-sm w-48" />
                </label>
                <label className="text-xs text-slate-500 flex-1 min-w-[180px]">
                  {ar ? 'ملاحظات' : 'Notes'}
                  <input value={notes} maxLength={255} onChange={(e) => setNotes(e.target.value)} className="block mt-1 px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200 text-sm w-full" />
                </label>
                <button
                  disabled={busy || counted === ''}
                  onClick={() => window.confirm(ar ? 'تأكيد قفل الشفت؟' : 'Close the shift?') && (onHand.current = false, act(async () => { const r = await apiRequest<any>(`/api/shifts/${shift.id}/close`, { method: 'POST', body: JSON.stringify({ counted_cash: cash(counted), notes, difference_reason: reason, close_reason: closeReason }) }); setSlip(r.slip || null); return r; }, ar ? 'تم قفل الشفت' : 'Shift closed', (r) => r?.sessions_ended?.length ? (ar ? `انتهت جلسات: ${r.sessions_ended.map((n: any) => n.ar || n.en).join('، ')}` : `Sessions ended: ${r.sessions_ended.map((n: any) => n.en || n.ar).join(', ')}`) : ''))}                  className="px-5 py-2.5 max-lg:min-h-[44px] rounded-xl bg-rose-600 hover:bg-rose-700 disabled:opacity-50 text-white text-xs font-bold cursor-pointer"
                >
                  {ar ? 'قفل الشفت' : 'Close shift'}
                </button>
              </div>
              {(needCloseReason || (isOwner && !(shift.members || []).some((m: any) => m.id === user!.id))) && (
                <label className="text-xs text-slate-500 block">
                  {ar ? 'انت بتقفل درج مش بتاعك، اكتب السبب (مطلوب)' : 'You did not open this drawer: write why you are closing it (required)'}
                  <input value={closeReason} maxLength={255} onChange={(e) => setCloseReason(e.target.value)} data-testid="close-reason" className="block mt-1 px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200 text-sm w-full" />
                </label>
              )}
              {(needReason || (diffPreview !== null && Math.abs(diffPreview) >= 0.005)) && (
                <label className="text-xs text-slate-500 block">
                  {ar ? 'سبب العجز أو الزيادة (مطلوب)' : 'Reason for the shortage or surplus (required)'}
                  <input value={reason} maxLength={255} onChange={(e) => setReason(e.target.value)} className="block mt-1 px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200 text-sm w-full" />
                </label>
              )}
              {counted !== '' && shift.opening_cash !== undefined && (
                <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200" data-testid="net-earned-preview">
                  <div className="text-[11px] text-emerald-800 font-bold">{ar ? 'الكسب الصافي (بعد المشتريات والمصروفات)' : 'Net earned (after purchases and expenses)'}</div>
                  <div className="text-xl font-extrabold text-emerald-800">{money(cash(counted) - Number(shift.opening_cash))}</div>
                  <div className="text-[11px] text-emerald-700">{ar ? 'الكاش المعدود' : 'Counted cash'} {money(cash(counted))} − {ar ? 'العهدية' : 'opening float'} {money(Number(shift.opening_cash))}</div>
                </div>
              )}
              {diffPreview !== null && (
                <div className={`text-sm font-bold ${Math.abs(diffPreview) < 0.005 ? 'text-emerald-700' : 'text-rose-700'}`}>
                  {Math.abs(diffPreview) < 0.005 ? (ar ? 'الدرج مضبوط' : 'Drawer matches') : diffPreview < 0 ? `${ar ? 'عجز' : 'Short by'} ${money(-diffPreview)}` : `${ar ? 'زيادة' : 'Over by'} ${money(diffPreview)}`}
                </div>
              )}
            </div>
          ) : (
            <p className="text-xs text-slate-500 border-t border-slate-100 pt-3">{ar ? 'أي حد شغال في الشفت يقدر يقفله، إلا لو المالك منع ده.' : 'Anyone working the shift can close it, unless the owner turned that off.'}</p>
          )}
        </div>
      )}

      {slip && (
        <div className={`${card} p-5 space-y-3`} data-testid="closing-slip">
          <div className="flex items-center justify-between">
            <div className="font-bold text-sm text-emerald-700">{ar ? 'إيصال القفل جاهز للطباعة' : 'Closing slip ready to print'}</div>
            <div className="flex gap-2">
              <button onClick={() => printPage(lang)} className="px-3 py-1.5 rounded-lg bg-teal-700 text-white text-xs font-bold cursor-pointer inline-flex items-center gap-1"><Printer className="w-3.5 h-3.5" />{ar ? 'طباعة' : 'Print'}</button>
              <button onClick={() => setSlip(null)} className="px-3 py-1.5 rounded-lg border border-slate-200 text-xs font-bold cursor-pointer">{ar ? 'إغلاق' : 'Dismiss'}</button>
            </div>
          </div>
          <div className={`print-area mx-auto w-full ${slip.by_person ? 'a4-slip max-w-3xl' : 'max-w-sm'} bg-white border border-dashed border-slate-300 rounded-lg p-4 text-xs space-y-2 text-slate-800`} dir={ar ? 'rtl' : 'ltr'}>
            <div className="text-center font-extrabold text-sm">{ar ? 'إيصال قفل شفت' : 'Shift closing slip'} #{localizeDigits(String(slip.shift_id), lang)}</div>
            <div className="text-center text-slate-500">{pick(slip.branch_name_en, slip.branch_name_ar)}</div>
            {slip.register_name ? <div className="text-center text-slate-600 font-bold">{ar ? 'الدرج' : 'Drawer'}: {slip.register_name}</div> : null}
            <div className="border-t border-dashed border-slate-300 pt-2 space-y-1">
              <div className="flex justify-between"><span>{ar ? 'فتح' : 'Opened'}</span><span>{fmtDT(slip.opened_at)} • {pick(slip.opened_by.en, slip.opened_by.ar)}</span></div>
              <div className="flex justify-between"><span>{ar ? 'قفل' : 'Closed'}</span><span>{fmtDT(slip.closed_at)} • {pick(slip.closed_by.en, slip.closed_by.ar)}</span></div>
              {/* What the till rang, then what came back, then the net. "1 invoice, 46.00" for a shift that rang
                  four invoices and 161.00 read as a drawer that lost money; each line now says which it is (#1613). */}
              <div className="flex justify-between" data-testid="slip-invoices-rung"><span>{ar ? 'فواتير اتقالت في الشفت' : 'Invoices rung'}</span><span>{slip.invoices_rung ?? slip.invoices}</span></div>
              <div className="flex justify-between" data-testid="slip-gross-sales"><span>{ar ? 'إجمالي المبيعات (قبل المرتجعات)' : 'Gross sales (before returns)'}</span><span><span className="amount">{money(slip.gross_sales ?? slip.sales_total)}</span></span></div>
            </div>
            {slipDoorCash > 0 && (
              <div className="flex justify-between" data-testid="slip-delivery-cash"><span>{ar ? 'تحصيلات التوصيل' : 'Delivery collections'}</span><span><span className="amount">{money(slipDoorCash)}</span></span></div>
            )}
            {(slip.returns_total ?? 0) > 0 && (
              <div className="border-t border-dashed border-slate-300 pt-2 space-y-1" data-testid="slip-returns">
                <div className="flex justify-between font-bold"><span>{ar ? 'مرتجعات الشفت (كلها)' : 'Returns in the shift (all)'}</span><span><span className="amount">{money(slip.returns_total)}</span></span></div>
                <div className="flex justify-between text-slate-600" data-testid="slip-returns-cash"><span>{ar ? 'منها نقدي رجع من الدرج' : 'of it, cash paid out of the drawer'}</span><span><span className="amount">{money(slip.returns?.cash ?? slip.cash_refunds ?? 0)}</span></span></div>
                {(slip.returns?.debt_cancelled ?? 0) > 0 && (
                  <div className="flex justify-between text-slate-600" data-testid="slip-returns-debt"><span>{ar ? 'منها ديون عملاء اتلغت (مش من الدرج)' : 'of it, customer debt cancelled (not from the drawer)'}</span><span><span className="amount">{money(slip.returns.debt_cancelled)}</span></span></div>
                )}
                {(slip.returns?.insurance ?? 0) > 0 && (
                  <div className="flex justify-between text-slate-600" data-testid="slip-returns-insurance"><span>{ar ? 'منها حصة التأمين (مش من الدرج)' : 'of it, the insurer share (not from the drawer)'}</span><span><span className="amount">{money(slip.returns.insurance)}</span></span></div>
                )}
              </div>
            )}
            <div className="border-t border-dashed border-slate-300 pt-2 space-y-1">
              <div className="flex justify-between font-bold" data-testid="slip-sales-total"><span>{ar ? 'صافي المبيعات بعد المرتجعات' : 'Net sales after returns'}</span><span><span className="amount">{money(slip.sales_total)}</span></span></div>
              <div className="text-[10px] text-slate-500">{ar ? 'إجمالي المبيعات ناقص المرتجعات اللي على فواتير الشفت. مرتجع على فاتورة شفت أقدم بيتخصم في شفته هو.' : 'gross sales minus the returns on this shift invoices; a return on an earlier shift invoice is netted in that shift.'}</div>
              <div className="text-[10px] text-slate-500 font-bold pt-1">{ar ? 'صافي المبيعات بطريقة الدفع' : 'Net sales by payment method'}</div>
              {slip.by_method.map((m: any) => <div key={m.method} className="flex justify-between text-slate-600"><span>{methodLabel[m.method] ? (ar ? methodLabel[m.method].ar : methodLabel[m.method].en) : m.method}</span><span><span className="amount">{money(m.amount)}</span></span></div>)}
            </div>
            {slip.top_items && slip.top_items.length > 0 && (
              <div className="border-t border-dashed border-slate-300 pt-2 space-y-1" data-testid="slip-top-items">
                <div className="font-bold">{ar ? 'الأصناف الأعلى مبيعًا' : 'Top-selling items'}</div>
                {slip.top_items.map((t: any, i: number) => (
                  <div key={i} className="flex justify-between gap-2"><span>{pick(t.name_en, t.name_ar)}</span><span className="tabular-nums"><span className="amount">{money(t.total)}</span></span></div>
                ))}
              </div>
            )}
            {slip.shift_difference !== undefined && slip.shift_difference !== null && (
              <div className="border-t border-dashed border-slate-300 pt-2 space-y-1" data-testid="slip-closing-variance">
                <div className={`flex justify-between font-extrabold ${Math.abs(Number(slip.shift_difference)) < 0.005 ? 'text-emerald-700' : 'text-rose-700'}`}>
                  <span>{ar ? 'فرق الإقفال (الشفت كله من الفتح للقفل)' : 'Closing variance (the whole shift, open to close)'}</span>
                  <span><span className="amount">{money(slip.shift_difference)}</span></span>
                </div>
                <div className="text-[10px] text-slate-500">{ar ? 'ده فرق الشفت كله: المعدود ناقص متوقع الشفت من عهدية أوله. فرق الدرج تحت مقاس على آخر عدّ.' : 'This is the whole shift: the counted cash against the shift expected from its opening float. The drawer figure below is measured at the last count.'}</div>
              </div>
            )}
            {slip.drawer && (
              <div className="border-t border-dashed border-slate-300 pt-2 space-y-1" data-testid="slip-drawer-recon">
                <div className="font-bold">{ar ? 'من إيه للمتوقع: الدرج سطر سطر' : 'How the drawer gets to Expected'}</div>
                <div className="flex justify-between"><span>{ar ? 'العهدية (أول الشيفت)' : 'Opening float'}</span><span data-testid="slip-drawer-opening"><span className="amount">{money(slip.drawer.opening)}</span></span></div>
                <div className="flex justify-between"><span>{ar ? '+ كاش مبيعات دخل الدرج' : '+ Cash taken into the drawer (sales)'}</span><span data-testid="slip-drawer-cash-sales"><span className="amount">{money(slip.drawer.cash_sales)}</span></span></div>
                {Number(slip.drawer.other_cash_in) !== 0 && (
                  <div className="flex justify-between"><span>{ar ? '+ كاش دخل الدرج مش مبيعات (سداد عملاء، توصيل، مطالبات)' : '+ Other cash into the drawer (debt paid, driver remittances, company claims)'}</span><span data-testid="slip-drawer-other-in"><span className="amount">{money(slip.drawer.other_cash_in)}</span></span></div>
                )}
                <div className="flex justify-between"><span>{ar ? '- مرتجعات نقدية خرجت من الدرج' : '- Refunds paid out of the drawer'}</span><span data-testid="slip-drawer-refunds"><span className="amount">{money(slip.drawer.refunds_cash)}</span></span></div>
                {Number(slip.drawer.expenses_cash) !== 0 && (
                  <div className="flex justify-between"><span>{ar ? '- مصروفات مدفوعة من الدرج' : '- Expenses paid from the drawer'}</span><span data-testid="slip-drawer-expenses"><span className="amount">{money(slip.drawer.expenses_cash)}</span></span></div>
                )}
                {Number(slip.drawer.supplier_cash) !== 0 && (
                  <div className="flex justify-between"><span>{ar ? '- مدفوعات موردين من الدرج' : '- Supplier payments from the drawer'}</span><span data-testid="slip-drawer-suppliers"><span className="amount">{money(slip.drawer.supplier_cash)}</span></span></div>
                )}
                {Number(slip.drawer.statutory_cash) !== 0 && (
                  <div className="flex justify-between"><span>{ar ? '- تأمينات وضرائب مدفوعة من الدرج' : '- Insurance and tax paid from the drawer'}</span><span data-testid="slip-drawer-statutory"><span className="amount">{money(slip.drawer.statutory_cash)}</span></span></div>
                )}
                <div className="flex justify-between font-bold border-t border-slate-200 pt-1"><span>{ar ? '= المتوقع في الدرج' : '= Expected in the drawer'}</span><span data-testid="slip-drawer-expected"><span className="amount">{money(slip.drawer.expected)}</span></span></div>
                <div className="flex justify-between"><span>{ar ? 'الكاش المعدود' : 'Counted cash'}</span><span><span className="amount">{money(slip.counted_cash)}</span></span></div>
                <div className={`flex justify-between font-extrabold ${Math.abs(Number(slip.counted_cash) - Number(slip.drawer.expected)) < 0.005 ? 'text-emerald-700' : 'text-rose-700'}`} data-testid="slip-drawer-variance">
                  <span>{Math.abs(Number(slip.counted_cash) - Number(slip.drawer.expected)) < 0.005 ? (ar ? 'الدرج مضبوط عند آخر عدّ' : 'Drawer matches at the last count') : Number(slip.counted_cash) - Number(slip.drawer.expected) < 0 ? (ar ? 'عجز عند آخر عدّ' : 'Shortage at the last count') : (ar ? 'زيادة عند آخر عدّ' : 'Surplus at the last count')}</span>
                  <span><span className="amount">{money(Math.abs(Number(slip.counted_cash) - Number(slip.drawer.expected)))}</span></span>
                </div>
                <div className="text-[10px] text-slate-500">{ar ? 'المتوقع = العهدية + اللي دخل - اللي خرج. مفيش سطر معروض على الإيصال مستثنى من الحساب.' : 'Expected = opening float + cash in - cash out. No line printed on this slip is left out of the sum.'}</div>
                {/* the drawer is measured from the shift's own opening float, so a shortage handed over mid-shift
                    cannot vanish behind the last count: it is one of the lines above, and the split below says so */}
                {Number(slip.drawer.handover_difference_total || 0) !== 0 && (
                  <div className="space-y-1" data-testid="slip-drawer-handover-split">
                    <div className="flex justify-between text-slate-600"><span>{ar ? 'منها فروق تسليمات جوه الشفت' : 'of it, handover differences inside the shift'}</span><span><span className="amount">{money(slip.drawer.handover_difference_total)}</span></span></div>
                    <div className="flex justify-between text-slate-600"><span>{ar ? 'وفرق آخر قطاع (اللي قفل الدرج)' : 'and the last tenure the closer counted'}</span><span><span className="amount">{money(slip.drawer.last_segment_difference ?? 0)}</span></span></div>
                    <div className="text-[10px] text-slate-500">{ar ? 'العهدية فوق هي عهدية أول الشفت، والفرق مقاس على متوقع الشفت كله. مجموع فروق التسليمات + فرق آخر قطاع = الفرق اللي فوق.' : 'The opening above is the shift opening float and the variance is measured against the whole shift. Handover differences plus the last tenure equal the variance above.'}</div>
                  </div>
                )}
              </div>
            )}
            {slip.segments && slip.segments.length > 1 && (
              <div className="border-t border-dashed border-slate-300 pt-2 space-y-1" data-testid="slip-segments">
                <div className="font-bold">{ar ? 'الشفت من الفتح للقفل: كل قطاع لوحده' : 'The shift from open to close: every tenure on its own'}</div>
                <div className="text-[10px] text-slate-500">{ar ? 'التسليم بيقسم الدرج لقطاعات، وكل قطاع معدود لوحده. الشفت مقفول على الشفت كله مش على آخر قطاع بس.' : 'A handover splits the drawer into tenures, each counted on its own. The shift closes on the whole shift, not only the last tenure.'}</div>
                <table className="w-full text-[11px]">
                  <thead className="text-slate-500"><tr>
                    <th className="text-start py-1">#</th>
                    <th className="text-start">{ar ? 'مين كان ماسك الدرج' : 'Held by'}</th>
                    <th className="text-start">{ar ? 'من' : 'From'}</th>
                    <th className="text-start">{ar ? 'إلى' : 'To'}</th>
                    <th className="text-end">{ar ? 'فواتير' : 'Invoices'}</th>
                    <th className="text-end">{ar ? 'كاش دخل' : 'Cash in'}</th>
                    {slip.drawer && <><th className="text-end">{ar ? 'متوقع' : 'Expected'}</th><th className="text-end">{ar ? 'معدود' : 'Counted'}</th><th className="text-end">{ar ? 'الفرق' : 'Difference'}</th></>}
                  </tr></thead>
                  <tbody>{slip.segments.map((s: any) => (
                    <tr key={s.index} className="border-t border-slate-100">
                      <td className="py-1">{localizeDigits(String(s.index), lang)}</td>
                      <td>{pick(s.holder?.en, s.holder?.ar)}{s.next ? <span className="text-slate-400"> → {pick(s.next.en, s.next.ar)}</span> : null}</td>
                      <td className="whitespace-nowrap">{fmtDT(s.started_at)}</td>
                      <td className="whitespace-nowrap">{fmtDT(s.ended_at)}</td>
                      <td className="text-end">{s.invoices}</td>
                      <td className="text-end"><span className="amount">{money(s.cash_sales)}</span></td>
                      {slip.drawer && <>
                        <td className="text-end"><span className="amount">{money(s.expected_cash)}</span></td>
                        <td className="text-end"><span className="amount">{s.counted_cash === null || s.counted_cash === undefined ? '-' : money(s.counted_cash)}</span></td>
                        <td className={`text-end font-bold ${Math.abs(Number(s.difference || 0)) < 0.005 ? 'text-emerald-700' : 'text-rose-700'}`}>{s.difference === null || s.difference === undefined ? '-' : money(s.difference)}</td>
                      </>}
                    </tr>
                  ))}</tbody>
                </table>
                {slip.drawer && (slip.handovers || []).filter((h: any) => h.reason).length > 0 && (
                  <div className="text-[10px] text-slate-600 space-y-0.5" data-testid="slip-handover-reasons">
                    {(slip.handovers || []).filter((h: any) => h.reason).map((h: any) => (
                      <div key={h.handover_id}>{fmtDT(h.at)} • {pick(h.from?.en, h.from?.ar)} → {pick(h.to?.en, h.to?.ar)}: {h.reason}</div>
                    ))}
                  </div>
                )}
              </div>
            )}
            {slip.previous_close && (
              <div className="border-t border-dashed border-slate-300 pt-2 space-y-1" data-testid="slip-previous-close">
                <div className="font-bold">{ar ? 'الإقفال اللي قبله (الشفت اتفتح تاني بعده)' : 'The close before this one (the shift was reopened after it)'}</div>
                <div className="flex justify-between"><span>{ar ? 'المتوقع' : 'Expected'}</span><span><span className="amount">{money(slip.previous_close.expected_cash)}</span></span></div>
                <div className="flex justify-between"><span>{ar ? 'المعدود' : 'Counted'}</span><span><span className="amount">{money(slip.previous_close.counted_cash)}</span></span></div>
                <div className="flex justify-between font-bold"><span>{ar ? 'الفرق' : 'Difference'}</span><span><span className="amount">{money(slip.previous_close.difference)}</span></span></div>
                {slip.previous_close.reopen_reason && <div className="text-slate-600">{ar ? 'سبب الفتح التاني: ' : 'Reopen reason: '}{slip.previous_close.reopen_reason}</div>}
                <div className="text-[10px] text-slate-500">{ar ? 'الفرق ده اتسجل وقت الإقفال الأول وفضل على الشفت بعد الفتح التاني، عشان ما يضيعش.' : 'This variance was recorded at the first close and stays on the shift through the reopen, so it is not lost.'}</div>
              </div>
            )}
            {!slip.drawer && slip.opening_cash !== undefined && slip.counted_cash !== null && slip.counted_cash !== undefined && (
              <div className="border-t border-dashed border-slate-300 pt-2 space-y-1" data-testid="slip-net-earned">
                <div className="flex justify-between"><span>{ar ? 'العهدية (أول الشيفت)' : 'Opening float'}</span><span><span className="amount">{money(slip.opening_cash)}</span></span></div>
                <div className="flex justify-between"><span>{ar ? 'الكاش المعدود' : 'Counted cash'}</span><span><span className="amount">{money(slip.counted_cash)}</span></span></div>
                <div className="flex justify-between font-extrabold text-sm"><span>{ar ? 'الكسب الصافي' : 'Net earned'}</span><span><span className="amount">{money(Number(slip.counted_cash) - Number(slip.opening_cash))}</span></span></div>
              </div>
            )}
            {slip.cash_outs.length > 0 && (
              <div className="border-t border-dashed border-slate-300 pt-2 space-y-1">
                <div className="font-bold">{ar ? 'مصروفات مدفوعة من الدرج' : 'Paid from the drawer'}</div>
                {slip.cash_outs.map((c: any) => <div key={c.id} className="flex justify-between gap-2"><span>{c.description}{c.reference_no ? ` (${ar ? 'إيصال' : 'rcpt'} ${c.reference_no})` : ` (${ar ? 'بدون إيصال' : 'no receipt'})`}</span><span>{money(c.amount)}</span></div>)}
              </div>
            )}
            {slip.by_person && slip.by_person.length > 0 && (
              <div className="border-t border-dashed border-slate-300 pt-2 space-y-1" data-testid="slip-by-person">
                <div className="font-bold">{ar ? 'حركة الدرج لكل شخص' : 'Drawer movements per person'}</div>
                <div className="text-[10px] text-slate-500">{ar ? 'الصافي = اللي دخل ناقص اللي خرج، وكل عمود معروض هنا داخل في الصافي. عمود المرتجعات هنا هو الكاش اللي خرج من الدرج بس، مش كل المرتجعات المطبوعة فوق.' : 'Net = cash in minus cash out, and every column printed here is in that net. The refunds column here is only the cash paid out of the drawer, not every return printed above.'}</div>
                <table className="w-full text-[11px]">
                  <thead className="text-slate-500"><tr>
                    <th className="text-start py-1">{ar ? 'الاسم' : 'Name'}</th>
                    <th className="text-end">{ar ? 'كاش دخل (مبيعات)' : 'Cash in (sales)'}</th>
                    <th className="text-end">{ar ? 'كاش دخل (مش مبيعات)' : 'Cash in (not sales)'}</th>
                    <th className="text-end">{ar ? 'خرج كاش (مرتجعات)' : 'Cash out (refunds)'}</th>
                    <th className="text-end">{ar ? 'خرج (مصروفات)' : 'Out (expenses)'}</th>
                    <th className="text-end">{ar ? 'خرج (موردين)' : 'Out (suppliers)'}</th>
                    <th className="text-end">{ar ? 'الصافي' : 'Net'}</th>
                  </tr></thead>
                  <tbody>{slip.by_person.map((p: any) => (
                    <tr key={p.user_id} className="border-t border-slate-100"><td className="py-1">{pick(p.name.en, p.name.ar)}</td><td className="text-end"><span className="amount">{money(p.cash_sales)}</span></td><td className="text-end"><span className="amount">{money(otherCashIn(p))}</span></td><td className="text-end"><span className="amount">{money(p.cash_refunds)}</span></td><td className="text-end"><span className="amount">{money(p.cash_expenses)}</span></td><td className="text-end"><span className="amount">{money(p.cash_supplier_payments)}</span></td><td className="text-end font-bold"><span className="amount">{money(p.net)}</span></td></tr>
                  ))}</tbody>
                </table>
              </div>
            )}
            {slip.cash_out_requests && slip.cash_out_requests.length > 0 && (
              <div className="border-t border-dashed border-slate-300 pt-2 space-y-1" data-testid="slip-requests">
                <div className="font-bold">{ar ? 'طلبات مصروفات الدرج (موافقة المالك)' : 'Drawer cash-out requests (owner approval)'}</div>
                {slip.cash_out_requests.map((q: any) => (
                  <div key={q.id} className="flex justify-between gap-2">
                    <span>{q.description} • {pick(q.by.en, q.by.ar)}{q.decision_note ? ` • ${q.decision_note}` : ''}</span>
                    <span className="whitespace-nowrap"><span className="amount">{money(q.amount)}</span> • {({ pending: ['معلق', 'Pending'], approved: ['اتوافق', 'Approved'], rejected: ['اترفض', 'Rejected'], cancelled: ['اتلغى', 'Cancelled'], expired: ['انتهى من غير موافقة (مش محسوب)', 'Expired unapproved (not counted)'] } as any)[q.status]?.[ar ? 0 : 1] || q.status}</span>
                  </div>
                ))}
              </div>
            )}
            <div className="border-t border-dashed border-slate-300 pt-2 space-y-1">
              {/* the owner's copy already printed opening, expected and the variance line by line above; printing
                  them twice is how a reader starts wondering which pair is the real one */}
              {!slip.drawer && slip.opening_cash !== undefined && <div className="flex justify-between"><span>{ar ? 'افتتاح الدرج' : 'Opening cash'}</span><span><span className="amount">{money(slip.opening_cash)}</span></span></div>}
              {!slip.drawer && slip.expected_cash !== undefined && <div className="flex justify-between"><span>{ar ? 'المتوقع' : 'Expected'}</span><span><span className="amount">{money(slip.expected_cash)}</span></span></div>}
              {!slip.drawer && <div className="flex justify-between font-bold"><span>{ar ? 'الكاش المعدود' : 'Counted cash'}</span><span><span className="amount">{money(slip.counted_cash)}</span></span></div>}
              {!slip.drawer && slip.difference !== undefined && (
                <div className={`flex justify-between font-extrabold ${Math.abs(slip.difference) < 0.005 ? 'text-emerald-700' : 'text-rose-700'}`}>
                  <span>{Math.abs(slip.difference) < 0.005 ? (ar ? 'الدرج مضبوط' : 'Drawer matches') : slip.difference < 0 ? (ar ? 'عجز' : 'Shortage') : (ar ? 'زيادة' : 'Surplus')}</span>
                  <span>{Math.abs(slip.difference) < 0.005 ? money(0) : money(Math.abs(slip.difference))}</span>
                </div>
              )}
              {slip.difference_reason && <div className="text-slate-600">{ar ? 'السبب: ' : 'Reason: '}{slip.difference_reason}</div>}
              {slip.notes && <div className="text-slate-600">{ar ? 'ملاحظات: ' : 'Notes: '}{slip.notes}</div>}
            </div>
            {slip.expected_cash === undefined && <div className="text-center text-[11px] text-slate-500 border-t border-dashed border-slate-300 pt-2">{ar ? 'تم تسليم الكاش المعدود للمدير. المراجعة والفرق عند المدير.' : 'The counted cash is handed to the owner. Review and variance are with the owner.'}</div>}
            <div className="flex justify-between pt-4 text-[11px] text-slate-500"><span>{ar ? 'توقيع المسؤول' : 'Responsible signature'}: ________</span><span>{ar ? 'توقيع المدير' : 'Owner signature'}: ________</span></div>
          </div>
        </div>
      )}

      <div className={`${card} overflow-x-auto`}>
        <div className="p-4 border-b border-slate-100 font-bold text-sm">{ar ? 'الشفتات السابقة' : 'Previous shifts'}</div>
        <table className="w-full text-xs">
          <thead className="bg-slate-50 text-slate-500">
            <tr>
              <th className="px-4 py-2 text-start">{ar ? 'الفتح' : 'Opened'}</th>
              <th className="px-4 py-2 text-start">{ar ? 'القفل' : 'Closed'}</th>
              <th className="px-4 py-2 text-start">{ar ? 'قفله' : 'Closed by'}</th>
              {isOwner && <><th className="px-4 py-2 text-end">{ar ? 'المتوقع' : 'Expected'}</th><th className="px-4 py-2 text-end">{ar ? 'المعدود' : 'Counted'}</th><th className="px-4 py-2 text-end">{ar ? 'الفرق' : 'Difference'}</th><th className="px-4 py-2 text-end">{ar ? 'مصروفات الدرج' : 'Drawer payments'}</th><th className="px-4 py-2 text-start">{ar ? 'السبب' : 'Reason'}</th><th className="px-4 py-2"></th></>}
              {!isOwner && <th className="px-4 py-2"></th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {history.filter((h) => h.status === 'closed').map((h) => (
              <tr key={h.id}>
                <td className="px-4 py-2 whitespace-nowrap">{fmtDT(h.opened_at)}</td>
                <td className="px-4 py-2 whitespace-nowrap">{fmtDT(h.closed_at)}</td>
                <td className="px-4 py-2 whitespace-nowrap">{pick(h.closed_by.en, h.closed_by.ar)}</td>
                {isOwner && (
                  <>
                    <td className="px-4 py-2 whitespace-nowrap text-end">{money(h.expected_cash)}</td>
                    <td className="px-4 py-2 whitespace-nowrap text-end">{money(h.counted_cash)}</td>
                    <td className={`px-4 py-2 whitespace-nowrap text-end font-bold ${Math.abs(shiftVariance(h)) < 0.005 ? 'text-emerald-700' : 'text-rose-700'}`}>{Math.abs(shiftVariance(h)) < 0.005 ? (ar ? 'مضبوط' : 'Matches') : `${shiftVariance(h) < 0 ? (ar ? 'عجز' : 'Short') : (ar ? 'زيادة' : 'Over')} ${money(Math.abs(shiftVariance(h)))}`}{Number(h.handover_difference_total || 0) !== 0 ? <span className="block text-[10px] font-normal text-slate-500">{ar ? 'منها تسليم' : 'incl. handover'} {money(h.handover_difference_total)}</span> : null}</td>
                    <td className="px-4 py-2 whitespace-nowrap text-end text-slate-600">{money((h.cash_outs || []).reduce((a: number, c: any) => a + c.amount, 0))}</td>
                    <td className="px-4 py-2 text-slate-600">{h.difference_reason || '-'}{h.reopen_reason ? ` • ${ar ? 'اتفتح تاني' : 'reopened'}${h.reopened_by ? (ar ? ' بواسطة ' : ' by ') + pick(h.reopened_by.en, h.reopened_by.ar) : ''}: ${h.reopen_reason}` : ''}</td>
                    <td className="px-4 py-2 text-end">
                      <button disabled={busy} className="max-lg:min-h-[44px] text-[11px] font-bold text-teal-700 disabled:opacity-50 cursor-pointer me-2 min-w-10 min-h-10 inline-flex items-center justify-center" data-testid="print-a4" onClick={() => act(async () => { const r = await apiRequest<any>(`/api/shifts/${h.id}/summary`); setSlip(r); return r; }, ar ? 'ملخص القفل جاهز للطباعة' : 'Close summary ready to print')}>{ar ? 'ملخص A4' : 'A4 summary'}</button>
                      {h.can_reopen && (
                        <button disabled={busy} className="max-lg:min-h-[44px] text-[11px] font-bold text-rose-600 disabled:opacity-50 cursor-pointer min-h-10 inline-flex items-center" onClick={() => {
                          const r = window.prompt(ar ? 'سبب إعادة فتح الشفت المقفول (إجباري):' : 'Reason for reopening this locked shift (required):');
                          if (r && r.trim().length >= 5) act(() => apiRequest(`/api/shifts/${h.id}/reopen`, { method: 'POST', body: JSON.stringify({ reason: r.trim() }) }), ar ? 'اتفتح الشفت' : 'Shift reopened');
                        }}>{ar ? 'إعادة فتح' : 'Reopen'}</button>
                      )}
                    </td>
                  </>
                )}
                {!isOwner && (
                  <td className="px-4 py-2 text-end">
                    <button disabled={busy} className="max-lg:min-h-[44px] text-[11px] font-bold text-teal-700 disabled:opacity-50 cursor-pointer me-2 min-w-10 min-h-10 inline-flex items-center justify-center" data-testid="print-slip" onClick={() => act(async () => { const r = await apiRequest<any>(`/api/shifts/${h.id}/summary`); setSlip(r); return r; }, ar ? 'ملخص القفل جاهز للطباعة' : 'Close summary ready to print')}>{ar ? 'ملخص' : 'Summary'}</button>
                  </td>
                )}
              </tr>
            ))}
            {history.filter((h) => h.status === 'closed').length === 0 && <tr><td colSpan={8} className="px-4 py-5 text-center text-slate-500">{ar ? 'لا توجد شفتات مقفولة' : 'No closed shifts yet'}</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
  );
};

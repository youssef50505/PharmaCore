import React, { useEffect, useState } from 'react';
import { apiRequest, fetchAllMedicines } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { matchesSearch } from '@/shared/lib/searchText';
import { digitsToAscii, parseCount } from '@/shared/lib/countInput';
import { MedicineItem } from '@/shared/types';
import { LoadError } from '@/shared/ui/LoadError';
import { formatDate, formatNum } from '@/shared/i18n/i18n';
import { SkeletonList } from '@/shared/ui/Skeleton';
import { isOwnerRole } from '@/shared/lib/roles';
import { EmptyState } from '@/shared/ui/EmptyState';
import { noData } from '@/shared/ui/emptyStateText';

interface Transfer {
  id: number; transfer_number: string; status: string; from_branch_id: number; from_branch_en: string; from_branch_ar: string;
  to_branch_id: number; to_branch_en: string; to_branch_ar: string; medicine_name_en: string; medicine_name_ar: string; quantity: number;
  unit?: string; notes: string; created_at: string | null; batches: { batch_number: string; expiry_date: string | null; quantity: number }[];
  // what the goods on this transfer are worth: cost, so the server sends it only to a user who may see cost
  quantity_boxes?: number; value?: number | null;
}

/** Transfers that travel: ship stock from one branch, see what is in transit, confirm receipt at the other end or cancel and return it. */
export const TransfersPage: React.FC = () => {
  const { pick, lang, branches, user, notify, refreshGlobal, money } = useApp();
  const guard = useSubmitGuard();
  const [rows, setRows] = useState<Transfer[]>([]);
  const [meds, setMeds] = useState<MedicineItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [tick, setTick] = useState(0);
  const [from, setFrom] = useState(0);
  const [to, setTo] = useState(0);
  const [filter, setFilter] = useState('');
  const [medId, setMedId] = useState('');
  const [qty, setQty] = useState('1');
  // a lot whose boxes are all opened still holds tablets, and those can be sent on too
  const [unit, setUnit] = useState<'box' | 'tablet'>('box');
  const [notes, setNotes] = useState('');

  const active = branches.filter((b) => b.is_active !== false);
  // The backend lets only the destination branch (or the owner) confirm receipt and only the sender
  // (or the owner) cancel; render the matching buttons so nobody is offered an action that must fail.
  const isAdmin = isOwnerRole(user?.role); // mirrors OWNER_ROLES in permissions.py
  const canReceive = (t: Transfer) => isAdmin || (user?.branch_id != null && user.branch_id === t.to_branch_id);
  const canCancel = (t: Transfer) => isAdmin || (user?.branch_id != null && user.branch_id === t.from_branch_id);
  const fromId = active.some((b) => b.id === from) ? from : (user?.branch_id && active.some((b) => b.id === user.branch_id) ? user.branch_id : active[0]?.id ?? 0);
  const toId = active.some((b) => b.id === to) && to !== fromId ? to : active.find((b) => b.id !== fromId)?.id ?? 0;
  const shownMeds = meds.filter((m) => !filter || matchesSearch(`${m.name_en} ${m.name_ar} ${m.barcode || ''}`, filter)).slice(0, 200);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        setLoading(true); setErr('');
        const [t, m] = await Promise.all([apiRequest<Transfer[]>('/api/transfers/in-transit'), meds.length ? Promise.resolve(meds) : fetchAllMedicines<MedicineItem>()]);
        if (!alive) return;
        setRows(t); setMeds(m);
      } catch (e: any) {
        if (alive) setErr(e?.message || pick('Could not load the data.', 'تعذر تحميل البيانات'));
      } finally { if (alive) setLoading(false); }
    })();
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tick]);

  const ship = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      const parsed = parseCount(qty);
      const q = 'value' in parsed ? parsed.value : NaN;
      if (!medId) { notify(pick('Choose a medicine.', 'اختار الدواء.'), 'error'); return; }
      if (!Number.isInteger(q) || q <= 0) { notify(pick('Quantity must be a whole number above zero.', 'الكمية لازم تكون رقم صحيح أكبر من صفر.'), 'error'); return; }
      if (!fromId || !toId || fromId === toId) { notify(pick('Choose two different branches.', 'اختار فرعين مختلفين.'), 'error'); return; }
      try {
        const r = await apiRequest<{ transfer_number: string }>('/api/transfers/ship', { method: 'POST', body: JSON.stringify({ from_branch_id: fromId, to_branch_id: toId, medicine_id: Number(medId), quantity: q, unit, notes: notes.trim() }) });
        notify(pick(`Shipped ${r.transfer_number}. Stock is in transit until the other branch confirms.`, `تم شحن ${r.transfer_number}. المخزون في الطريق لحد ما الفرع التاني يأكد.`));
        setQty('1'); setNotes(''); setTick((t) => t + 1); refreshGlobal();
      } catch (e2: any) { notify(e2.message, 'error'); }
    });
  };
  const act = (t: Transfer, what: 'receive' | 'cancel') => guard(async () => {
    if (what === 'cancel' && !window.confirm(pick(`Cancel ${t.transfer_number}? The stock goes back to ${pick(t.from_branch_en, t.from_branch_ar)}.`, `إلغاء ${t.transfer_number}؟ المخزون هيرجع لفرع ${pick(t.from_branch_en, t.from_branch_ar)}.`))) return;
    try {
      await apiRequest(`/api/transfers/${t.id}/${what}`, { method: 'POST' });
      notify(what === 'receive' ? pick(`${t.transfer_number} received`, `تم استلام ${t.transfer_number}`) : pick(`${t.transfer_number} cancelled, stock returned`, `تم إلغاء ${t.transfer_number} ورجوع المخزون`));
      setTick((x) => x + 1); refreshGlobal();
    } catch (e2: any) { notify(e2.message, 'error'); }
  });

  const th = 'px-3 py-2.5 text-start text-xs font-bold text-slate-500 whitespace-nowrap';
  const td = 'px-3 py-2.5 text-xs';
  const sel = 'block w-full px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs';
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-extrabold text-slate-800">{pick('Stock transfers in transit', 'تحويلات المخزون في الطريق')}</h1>
      <form onSubmit={ship} className="bg-white rounded-2xl border border-slate-200 p-4 grid gap-3 md:grid-cols-3">
        <label className="text-xs text-slate-600">{pick('From branch', 'من فرع')}
          <select value={fromId} onChange={(e) => setFrom(Number(e.target.value))} className={sel}>{active.map((b) => <option key={b.id} value={b.id}>{pick(b.name_en, b.name_ar)}</option>)}</select></label>
        <label className="text-xs text-slate-600">{pick('To branch', 'إلى فرع')}
          <select value={toId} onChange={(e) => setTo(Number(e.target.value))} className={sel}>{active.filter((b) => b.id !== fromId).map((b) => <option key={b.id} value={b.id}>{pick(b.name_en, b.name_ar)}</option>)}</select></label>
        <label className="text-xs text-slate-600">{unit === 'box' ? pick('Quantity (boxes)', 'الكمية (علب)') : pick('Quantity (tablets)', 'الكمية (أقراص)')}
          <input type="text" inputMode="numeric" value={qty} onChange={(e) => setQty(digitsToAscii(e.target.value))} className={sel} /></label>
        <label className="text-xs text-slate-600">{pick('Unit', 'الوحدة')}
          <select aria-label={pick('Unit', 'الوحدة')} value={unit} onChange={(e) => setUnit(e.target.value === 'tablet' ? 'tablet' : 'box')} className={sel}>
            <option value="box">{pick('boxes', 'علب')}</option>
            <option value="tablet">{pick('tablets', 'أقراص')}</option>
          </select></label>
        <label className="text-xs text-slate-600">{pick('Find medicine', 'ابحث عن الدواء')}
          <input type="search" value={filter} onChange={(e) => setFilter(e.target.value)} className={sel} /></label>
        <label className="text-xs text-slate-600">{pick('Medicine', 'الدواء')}
          <select value={medId} onChange={(e) => setMedId(e.target.value)} className={sel}>
            <option value="">{pick('Choose...', 'اختار...')}</option>
            {shownMeds.map((m) => <option key={m.id} value={m.id}>{pick(m.name_en, m.name_ar)}</option>)}
          </select></label>
        <label className="text-xs text-slate-600">{pick('Notes', 'ملاحظات')}
          <input type="text" maxLength={255} value={notes} onChange={(e) => setNotes(e.target.value)} className={sel} /></label>
        <div className="md:col-span-3"><button type="submit" className="px-4 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer">{pick('Ship stock', 'شحن المخزون')}</button></div>
      </form>
      {err ? <LoadError onRetry={() => setTick((t) => t + 1)} /> : loading ? <SkeletonList rows={4} label={pick('Loading transfers', 'جاري تحميل التحويلات')} /> : rows.length === 0 ? (
        <EmptyState
          title={noData(lang, { ar: 'تحويلات في الطريق', en: 'transfers in transit' })}
          hint={lang === 'ar' ? 'التحويل بيظهر هنا من لحظة الشحن لحد ما الفرع التاني يستلمه.' : 'A transfer shows here from the moment it ships until the other branch receives it.'}
          data-testid="transfers-empty"
        />
      ) : (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
          <table className="w-full">
            <thead className="bg-slate-50"><tr>
              <th className={th}>{pick('Number', 'الرقم')}</th><th className={th}>{pick('Medicine', 'الدواء')}</th><th className={th}>{pick('Qty', 'الكمية')}</th>
              <th className={th}>{pick('Value (EGP)', 'القيمة (ج.م)')}</th>
              <th className={th}>{pick('From', 'من')}</th><th className={th}>{pick('To', 'إلى')}</th><th className={th}>{pick('Shipped', 'تاريخ الشحن')}</th><th className={th}></th>
            </tr></thead>
            <tbody className="divide-y divide-slate-100">
              {rows.map((t) => (
                <tr key={t.id}>
                  <td className={`${td} font-mono font-bold text-teal-700`}>{t.transfer_number}</td>
                  <td className={`${td} font-medium`}>{pick(t.medicine_name_en, t.medicine_name_ar)}</td>
                  <td className={`${td} tabular-nums whitespace-nowrap`}>
                    {formatNum(t.quantity, lang)} {t.unit === 'tablet'
                      ? (t.quantity === 1 ? pick('tablet', 'قرص') : pick('tablets', 'أقراص'))
                      : (t.quantity === 1 ? pick('box', 'علبة') : pick('boxes', 'علب'))}
                  </td>
                  <td className={`${td} tabular-nums whitespace-nowrap`} title={pick('What the goods on the road cost', 'تكلفة البضاعة اللي في الطريق')}>
                    {t.value == null ? '—' : money(t.value)}
                  </td>
                  <td className={`${td} whitespace-nowrap`}>{pick(t.from_branch_en, t.from_branch_ar)}</td>
                  <td className={`${td} whitespace-nowrap`}>{pick(t.to_branch_en, t.to_branch_ar)}</td>
                  <td className={`${td} tabular-nums whitespace-nowrap`}>{formatDate(t.created_at, lang, true)}</td>
                  <td className="px-3 py-2.5 whitespace-nowrap space-x-2 rtl:space-x-reverse">
                    {canReceive(t) && (
                      <button type="button" onClick={() => act(t, 'receive')} className="px-3 py-1.5 rounded-lg bg-emerald-700 text-white text-xs font-bold cursor-pointer">{pick('Confirm receipt', 'تأكيد الاستلام')}</button>
                    )}
                    {canCancel(t) && (
                      <button type="button" onClick={() => act(t, 'cancel')} className="px-3 py-1.5 rounded-lg border border-rose-200 text-rose-700 text-xs font-bold cursor-pointer">{pick('Cancel', 'إلغاء')}</button>
                    )}
                    {!canReceive(t) && !canCancel(t) && <span className="text-xs text-slate-400">—</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};

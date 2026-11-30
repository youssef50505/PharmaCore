import React, { useEffect, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { LoadError } from '@/shared/ui/LoadError';
import { SkeletonList } from '@/shared/ui/Skeleton';

interface Order {
  id: number; invoice_number: string; total_amount: number; payment_method: string; delivery_status: string; driver_id: number | null; driver_name: string;
  customer_name: string; customer_phone: string; customer_address: string; created_at: string;
  delivery_events: { id: number; event: string; driver_name: string; note: string; amount: number | null; created_at: string | null }[];
}
interface Driver { id: number; name: string; is_active: boolean }

/** The delivery queue: staff assign and cancel, the driver starts, delivers or fails his own orders. */
export const DeliveryPage: React.FC = () => {
  const { user, pick, money, selectedBranchId, notify } = useApp();
  const guard = useSubmitGuard();
  const staff = !!user && ['admin', 'pharmacist'].includes(user.role);
  const branch = selectedBranchId ?? user?.branch_id ?? null;
  const [rows, setRows] = useState<Order[]>([]);
  const [drivers, setDrivers] = useState<Driver[]>([]);
  const [pick_, setPick] = useState<Record<number, string>>({});
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState(false);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (!branch) return;
    let alive = true;
    setLoading(true); setErr(false);
    Promise.all([
      apiRequest<Order[]>(`/api/delivery/queue?branch_id=${branch}`),
      staff ? apiRequest<Driver[]>('/api/drivers') : Promise.resolve([] as Driver[]),
    ]).then(([q, d]) => { if (alive) { setRows(q); setDrivers(d.filter((x) => x.is_active)); setLoading(false); } })
      .catch(() => { if (alive) { setErr(true); setLoading(false); } });
    return () => { alive = false; };
  }, [branch, staff, tick]);

  const act = (o: Order, step: 'assign' | 'start' | 'deliver' | 'fail' | 'cancel', body: Record<string, unknown> = {}) => guard(async () => {
    if (step === 'cancel' && !window.confirm(pick('Cancel this delivery order? The invoice stays; refund it from Returns if needed.', 'إلغاء طلب التوصيل؟ الفاتورة بتفضل، والاسترجاع من المرتجعات لو لزم.'))) return;
    let payload = body;
    if (step === 'fail') {
      const note = window.prompt(pick('Why did the delivery fail?', 'ليه التوصيل فشل؟'));
      if (!note || !note.trim()) { notify(pick('Give a reason.', 'اكتب السبب.'), 'error'); return; }
      payload = { note: note.trim() };
    }
    if (step === 'cancel') payload = { note: pick('Cancelled', 'اتلغى') };
    try {
      await apiRequest(`/api/sales/${o.id}/delivery/${step}`, { method: 'POST', body: JSON.stringify(payload) });
      notify(pick('Updated', 'تم التحديث'));
      setTick((t) => t + 1);
    } catch (e: any) { notify(e.message, 'error'); }
  });

  const label: Record<string, [string, string]> = {
    assigned: ['Assigned', 'اتسند'], out_for_delivery: ['Out for delivery', 'في الطريق'], failed: ['Failed', 'فشل'],
  };
  const color: Record<string, string> = { assigned: 'bg-sky-50 text-sky-800', out_for_delivery: 'bg-amber-50 text-amber-800', failed: 'bg-rose-50 text-rose-800' };
  const btn = 'px-3 py-1.5 rounded-lg text-xs font-bold cursor-pointer';
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-extrabold text-slate-800">{pick('Delivery orders', 'طلبات التوصيل')}</h1>
      {err ? <LoadError onRetry={() => setTick((t) => t + 1)} /> : loading ? <SkeletonList rows={3} label={pick('Loading deliveries', 'جاري تحميل الطلبات')} /> : rows.length === 0 ? (
        <p className="text-sm text-slate-500 p-6 text-center">{pick('No open delivery orders.', 'مفيش طلبات توصيل مفتوحة.')}</p>
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {rows.map((o) => {
            const st = o.delivery_status;
            const [en, ar] = label[st] || [st, st];
            const last = o.delivery_events[o.delivery_events.length - 1];
            return (
              <article key={o.id} className="bg-white rounded-2xl border border-slate-200 p-4 space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs font-bold">{o.invoice_number}</span>
                  <span className={`px-2 py-0.5 rounded-full text-[11px] font-bold ${color[st] || 'bg-slate-100 text-slate-700'}`}>{pick(en, ar)}</span>
                </div>
                <div className="text-sm font-bold text-slate-800">{o.customer_name}</div>
                <div className="text-xs text-slate-600"><bdi dir="ltr">{o.customer_phone}</bdi></div>
                <div className="text-xs text-slate-600">{o.customer_address}</div>
                <div className="flex items-center justify-between text-xs">
                  <span>{pick('Driver', 'السائق')}: <b>{o.driver_name || '-'}</b></span>
                  <span className="font-bold tabular-nums">{money(o.total_amount)} · {o.payment_method === 'cash' ? pick('cash', 'كاش') : o.payment_method}</span>
                </div>
                {last?.note && st === 'failed' && <p className="text-xs text-rose-700">{last.note}</p>}
                <div className="flex flex-wrap gap-2 items-center pt-1">
                  {staff && (st === 'assigned' || st === 'failed') && (
                    <>
                      <select aria-label={pick('Driver', 'السائق')} value={pick_[o.id] ?? ''} onChange={(e) => setPick({ ...pick_, [o.id]: e.target.value })} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs">
                        <option value="">{pick('Choose a driver', 'اختار سائق')}</option>
                        {drivers.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                      </select>
                      <button type="button" disabled={!pick_[o.id]} onClick={() => act(o, 'assign', { driver_id: Number(pick_[o.id]) })} className={`${btn} border border-slate-300 disabled:opacity-40`}>{st === 'failed' ? pick('Reassign', 'إعادة إسناد') : pick('Assign', 'إسناد')}</button>
                    </>
                  )}
                  {st === 'assigned' && <button type="button" onClick={() => act(o, 'start')} className={`${btn} bg-teal-700 text-white`}>{pick('Start delivery', 'بدء التوصيل')}</button>}
                  {st === 'out_for_delivery' && (
                    <>
                      <button type="button" onClick={() => act(o, 'deliver')} className={`${btn} bg-emerald-700 text-white`}>{pick('Delivered', 'تم التسليم')}</button>
                      <button type="button" onClick={() => act(o, 'fail')} className={`${btn} border border-rose-300 text-rose-700`}>{pick('Failed', 'فشل')}</button>
                    </>
                  )}
                  {staff && (st === 'assigned' || st === 'failed') && <button type="button" onClick={() => act(o, 'cancel')} className={`${btn} text-rose-700`}>{pick('Cancel order', 'إلغاء الطلب')}</button>}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
};

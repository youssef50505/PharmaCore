import React, { useEffect, useRef, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { customerDisplayName } from '@/shared/lib/customerName';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { LoadError } from '@/shared/ui/LoadError';
import { SkeletonList } from '@/shared/ui/Skeleton';
import { digitsToAscii } from '@/shared/lib/countInput';
import { hasAnyRole } from '@/shared/lib/roles';
import { EmptyState } from '@/shared/ui/EmptyState';
import { noData } from '@/shared/ui/emptyStateText';
import { drawerName } from '@/shared/i18n/drawerName';

interface Order {
  id: number; invoice_number: string; total_amount: number; payment_method: string; delivery_status: string; driver_id: number | null; driver_name: string;
  cash_at_door?: boolean; delivery_collected?: number; delivery_remitted?: number; delivery_unremitted?: number;
  delivery_expected?: number;
  customer_name: string; customer_name_en?: string; customer_name_ar?: string; customer_phone: string; customer_address: string; created_at: string;
  delivery_events: { id: number; event: string; driver_name: string; note: string; amount: number | null; created_at: string | null }[];
}
interface Driver { id: number; name: string; is_active: boolean }

const PAY: Record<string, [string, string]> = { cash: ['cash', 'كاش'], card: ['card', 'فيزا'], instapay: ['InstaPay', 'إنستاباي'], wallet: ['wallet', 'محفظة'], credit: ['credit', 'آجل'] };

/** The delivery queue: staff assign and cancel, the driver starts, delivers or fails his own orders. */
export const DeliveryPage: React.FC = () => {
  const { user, lang, pick, money, selectedBranchId, notify } = useApp();
  const guard = useSubmitGuard();
  const staff = !!user && hasAnyRole(user.role, ['admin', 'pharmacist']);
  // start/deliver/fail are staff-only or the assigned driver's; anyone else would only get a 403
  const canDrive = staff || user?.role === 'delivery';
  const branch = selectedBranchId ?? user?.branch_id ?? null;
  const [rows, setRows] = useState<Order[]>([]);
  const [drivers, setDrivers] = useState<Driver[]>([]);
  const [pick_, setPick] = useState<Record<number, string>>({});
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState(false);
  const [tick, setTick] = useState(0);
  const [drawer, setDrawer] = useState('');
  const [amt, setAmt] = useState<Record<number, string>>({});
  const [got, setGot] = useState<Record<number, string>>({}); // cash the driver says he took at the door, per order
  const keys = useRef<Record<number, string>>({}); // one key per remit attempt, so a retried tap cannot take the cash twice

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

  useEffect(() => {
    if (!branch || (user && user.role === 'delivery')) return;
    apiRequest<any>(`/api/shifts/current?branch_id=${branch}`).then((c) => setDrawer(c?.shift?.register_name || '')).catch(() => setDrawer(''));
  }, [branch, user]);

  // What the driver should come back with. It is not the invoice total once something was returned while the order
  // was still with the pharmacist: the server nets those returns into delivery_expected, and the page must ask for
  // the same money the door accepts (a gross figure is refused as delivery_overcollected).
  const expectedAtDoor = (o: Order): number => o.delivery_expected ?? o.total_amount;

  const collectedValue = (o: Order): number => {
    const raw = (got[o.id] ?? String(expectedAtDoor(o))).trim();
    // an emptied box is not "the driver collected nothing": reading it as 0 would book the whole bill as
    // the customer's debt and leave the cash with the driver. Zero has to be typed on purpose.
    if (raw === '') return NaN;
    return Number(digitsToAscii(raw).replace(/[٫,]/g, '.'));
  };

  const deliver = (o: Order) => {
    if (!o.cash_at_door) return act(o, 'deliver');
    const value = collectedValue(o);
    if (!Number.isFinite(value) || value < 0) { notify(pick('Type the cash the driver took at the door.', 'اكتب الكاش اللي السائق خده عند الباب.'), 'error'); return Promise.resolve(); }
    return act(o, 'deliver', { collected_amount: value });
  };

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

  const remit = (o: Order) => guard(async () => {
    const owed = o.delivery_unremitted ?? 0;
    const raw = (amt[o.id] ?? String(owed)).trim();
    const value = Number(digitsToAscii(raw).replace(/[٫,]/g, '.'));
    if (!(value > 0) || !Number.isFinite(value)) { notify(pick('Type the amount the driver handed over.', 'اكتب المبلغ اللي السائق سلّمه.'), 'error'); return; }
    if (value > owed + 0.0001) { notify(pick(`The driver only owes ${money(owed)}.`, `السائق عليه ${money(owed)} بس.`), 'error'); return; }
    keys.current[o.id] ||= `remit-${o.id}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    try {
      await apiRequest(`/api/sales/${o.id}/delivery/remit`, { method: 'POST', headers: { 'Idempotency-Key': keys.current[o.id] }, body: JSON.stringify({ amount: value }) });
      delete keys.current[o.id];
      setAmt((a) => { const n = { ...a }; delete n[o.id]; return n; });
      notify(pick(`Took ${money(value)} from the driver${drawer ? ` into drawer ${drawer}` : ''}`, `تم استلام ${money(value)} من السائق${drawer ? ` في درج ${drawer}` : ''}`));
      setTick((t) => t + 1);
    } catch (e: any) { notify(e.message, 'error'); }
  });

  const label: Record<string, [string, string]> = {
    assigned: ['Assigned', 'اتسند'], delivered: ['Delivered', 'اتسلّم'], out_for_delivery: ['Out for delivery', 'في الطريق'], failed: ['Failed', 'فشل'],
  };
  const color: Record<string, string> = { assigned: 'bg-sky-50 text-sky-800', delivered: 'bg-amber-50 text-amber-800', out_for_delivery: 'bg-amber-50 text-amber-800', failed: 'bg-rose-50 text-rose-800' };
  const btn = 'px-3 py-1.5 rounded-lg text-xs font-bold cursor-pointer';
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-extrabold text-slate-800">{pick('Delivery orders', 'طلبات التوصيل')}</h1>
      {err ? <LoadError onRetry={() => setTick((t) => t + 1)} /> : loading ? <SkeletonList rows={3} label={pick('Loading deliveries', 'جاري تحميل الطلبات')} /> : rows.length === 0 ? (
        <EmptyState
          title={noData(lang, { ar: 'طلبات توصيل مفتوحة', en: 'open delivery orders' })}
          hint={lang === 'ar' ? 'لما الطلب يتحول للتوصيل من الكاشير هيظهر هنا.' : 'Orders appear here once the register sends them out for delivery.'}
          data-testid="delivery-empty"
        />
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {rows.map((o) => {
            const st = o.delivery_status;
            const [en, ar] = st === 'delivered' && o.cash_at_door && (o.delivery_unremitted ?? 0) > 0 ? ['Delivered, cash not handed over', 'اتسلّم والكاش لسه معاه'] : label[st] || [st, st];
            const last = o.delivery_events[o.delivery_events.length - 1];
            return (
              <article key={o.id} className="bg-white rounded-2xl border border-slate-200 p-4 space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <bdi dir="ltr" className="font-mono text-xs font-bold">{o.invoice_number}</bdi>
                  <span className={`px-2 py-0.5 rounded-full text-[11px] font-bold ${color[st] || 'bg-slate-100 text-slate-700'}`}>{pick(en, ar)}</span>
                </div>
                <div className="text-sm font-bold text-slate-800">{customerDisplayName(o, lang)}</div>
                <div className="text-xs text-slate-600"><bdi dir="ltr">{o.customer_phone}</bdi></div>
                <div className="text-xs text-slate-600">{o.customer_address}</div>
                <div className="flex items-center justify-between text-xs">
                  <span>{pick('Driver', 'السائق')}: <b>{o.driver_name || '-'}</b></span>
                  <span className="font-bold tabular-nums"><bdi dir="ltr">{money(o.total_amount)}</bdi> · {PAY[o.payment_method] ? pick(...PAY[o.payment_method]) : o.payment_method}</span>
                </div>
                {o.cash_at_door && (
                  <div data-testid="door-cash" className="rounded-xl bg-amber-50 border border-amber-200 px-3 py-2 text-xs text-amber-900 space-y-1">
                    <div className="font-bold">{pick('Pay on delivery', 'الدفع عند التسليم')}: <bdi dir="ltr" className="tabular-nums">{money(expectedAtDoor(o))}</bdi></div>
                    {(o.delivery_unremitted ?? 0) > 0 && (
                      <div>{pick('Driver still holds', 'لسه مع السائق')}: <b className="tabular-nums"><bdi dir="ltr">{money(o.delivery_unremitted ?? 0)}</bdi></b></div>
                    )}
                  </div>
                )}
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
                  {canDrive && st === 'assigned' && <button type="button" onClick={() => act(o, 'start')} className={`${btn} bg-teal-700 text-white`}>{pick('Start delivery', 'بدء التوصيل')}</button>}
                  {st === 'out_for_delivery' && o.cash_at_door && (
                    <div className="w-full space-y-1">
                      <label className="text-xs text-slate-600">{pick('Cash collected at the door', 'الكاش المحصّل عند الباب')}
                        <input dir="ltr" inputMode="decimal" autoComplete="off" value={got[o.id] ?? String(expectedAtDoor(o))} onFocus={(e) => e.target.select()}
                          onChange={(e) => setGot({ ...got, [o.id]: digitsToAscii(e.target.value) })}
                          className="block w-28 mt-1 px-2 py-1.5 rounded-lg border border-slate-200 text-xs tabular-nums" />
                      </label>
                      {collectedValue(o) < expectedAtDoor(o) && (
                        <p data-testid="door-shortfall" className="text-[11px] text-rose-700">
                          {pick(`Short by ${money(Math.max(0, expectedAtDoor(o) - (Number.isFinite(collectedValue(o)) ? collectedValue(o) : 0)))}. The difference is added to the customer's debt.`,
                            `ناقص ${money(Math.max(0, expectedAtDoor(o) - (Number.isFinite(collectedValue(o)) ? collectedValue(o) : 0)))}. الفرق بيتسجل دين على العميل.`)}
                        </p>
                      )}
                    </div>
                  )}
                  {canDrive && st === 'out_for_delivery' && (
                    <>
                      <button type="button" onClick={() => deliver(o)} className={`${btn} bg-emerald-700 text-white`}>{pick('Delivered', 'تم التسليم')}</button>
                      <button type="button" onClick={() => act(o, 'fail')} className={`${btn} border border-rose-300 text-rose-700`}>{pick('Failed', 'فشل')}</button>
                    </>
                  )}
                  {user?.role !== 'delivery' && o.cash_at_door && st === 'delivered' && (o.delivery_unremitted ?? 0) > 0 && (
                    <div className="flex flex-wrap items-end gap-2 w-full">
                      <label className="text-xs text-slate-600">{pick('Amount handed over', 'المبلغ المسلّم')}
                        <input dir="ltr" inputMode="decimal" autoComplete="off" value={amt[o.id] ?? String(o.delivery_unremitted)} onFocus={(e) => e.target.select()}
                          onChange={(e) => setAmt({ ...amt, [o.id]: digitsToAscii(e.target.value) })}
                          className="block w-28 mt-1 px-2 py-1.5 rounded-lg border border-slate-200 text-xs tabular-nums" />
                      </label>
                      <button type="button" onClick={() => remit(o)} className={`${btn} bg-emerald-700 text-white`}>{pick('Collect delivery cash', 'تحصيل كاش التوصيل')}</button>
                      <span className="text-[11px] text-slate-500">{drawer ? pick(`Goes into drawer: ${drawerName(drawer, 'en')}`, `هيدخل درج: ${drawerName(drawer, 'ar')}`) : pick('Goes into your open drawer', 'هيدخل الدرج المفتوح بتاعك')}</span>
                    </div>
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

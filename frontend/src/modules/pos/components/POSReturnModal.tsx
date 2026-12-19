import React, { useEffect, useRef, useState } from 'react';
import { Layers, Package, Pill, X } from 'lucide-react';
import { apiRequest, newIdempotencyKey } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatNum } from '@/shared/i18n/i18n';
import { SaleRecord } from '@/shared/types';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { digitsToAscii } from '@/shared/lib/countInput';

/** What the server will post for a return: its own split of the money (see POST /api/sales/{id}/return-preview). */
export interface ReturnSplit {
  refund_amount: number;
  company_part: number;
  debt_part: number;
  net_to_customer: number;
  /** The rail the money actually goes back on, and how much of it on each: {card: 68.00} on a card sale. */
  refund_method?: string | null;
  rails?: Record<string, number> | null;
}

export interface POSReturnModalProps {
  sale: SaleRecord | null;
  onClose: () => void;
  onDone: (ret?: any) => void;
}

export const POSReturnModal: React.FC<POSReturnModalProps> = ({ sale, onClose, onDone }) => {
  const { lang, pick, money, notify } = useApp();
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);

  const title = L('مرتجع فاتورة', 'Return items');
  // The money goes back on the rail the server recorded, and the dialog says which one: a card refund read as cash
  // sends the cashier to the drawer for money the card already returned (#1505).
  const railLabel = (method: string) => {
    switch ((method || '').toLowerCase()) {
      case 'cash': return L('كاش للعميل', 'Cash to customer');
      case 'card': return L('يرجع على الفيزا', 'Refunded to the card');
      case 'wallet': return L('يرجع على المحفظة', 'Refunded to the wallet');
      case 'instapay': return L('يرجع على إنستاباي', 'Refunded to InstaPay');
      case 'bank_transfer': return L('يرجع على التحويل البنكي', 'Refunded by bank transfer');
      case 'credit': return L('خصم من المديونية', 'Credited to the account');
      default: return method || L('طريقة غير معروفة', 'Unknown rail');  // an unknown rail prints as stored, never as cash
    }
  };
  const returnRails = (split: ReturnSplit): { method: string; amount: number }[] =>
    Object.entries(split.rails || {})
      .filter(([, amount]) => Number(amount) > 0)
      .map(([method, amount]) => ({ method, amount: Number(amount) }));
  const [returnQty, setReturnQty] = useState<Record<number, number>>({});
  // what condition each returned line came back in: the server refuses a line that does not say (#2014), and a
  // unit that came back opened or expired must not go back on the sellable shelf
  const [returnCondition, setReturnCondition] = useState<Record<number, string>>({});
  // the unit each line is being handed back in: a customer who bought a box often brings two strips of it
  const [returnUnit, setReturnUnit] = useState<Record<number, string>>({});
  const [returnReason, setReturnReason] = useState('');
  // The money split the server will record, and the exact request it belongs to (see the effect below).
  const [preview, setPreview] = useState<{ key: string; split: ReturnSplit | null; failed: boolean } | null>(null);
  const returnGuard = useSubmitGuard();
  // One stable key per invoice being returned: a retry after a dropped
  // connection replays the SAME key so the backend dedupes instead of
  // recording the return twice.
  const idemKeyRef = useRef(newIdempotencyKey());

  useEffect(() => {
    setReturnQty({});
    setReturnUnit({});
    setReturnReason('');
    idemKeyRef.current = newIdempotencyKey();
  }, [sale?.id]);

  // The lines being returned right now, and the request they make. The answer is keyed to this, so a split
  // computed for two boxes cannot stay on screen after the cashier changes the quantity: a stale figure is the
  // same defect as a made-up one.
  const previewLines = sale
    ? Object.entries(returnQty)
        .filter(([, q]) => q > 0)
        .map(([id, q]) => ({
          sale_item_id: Number(id),
          quantity: q,
          unit: returnUnit[Number(id)] || sale.items.find((it) => it.id === Number(id))?.unit || 'box',
        }))
    : [];
  const previewKey = `${sale?.id ?? 0}:${JSON.stringify(previewLines)}`;

  // The split is the server's own: on an insured invoice the company's share of the returned line is not the
  // customer's money, and debt the customer has already paid comes back as cash instead of cancelling debt. Asking
  // the server as the quantity changes keeps the figure on screen the same one the return will record.
  useEffect(() => {
    if (previewLines.length === 0) {
      setPreview(null);
      return;
    }
    const key = previewKey;
    let alive = true;
    const timer = setTimeout(() => {
      apiRequest(`/api/sales/${sale?.id}/return-preview`, { method: 'POST', body: JSON.stringify({ items: previewLines }) })
        .then((r: any) => {
          if (!alive) return;
          const ok = r && typeof r.refund_amount === 'number';
          setPreview({ key, split: ok ? r : null, failed: !ok });
        })
        .catch(() => {
          if (alive) setPreview({ key, split: null, failed: true });
        });
    }, 200);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [previewKey]);

  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', k);
    return () => window.removeEventListener('keydown', k);
  }, [onClose]);

  if (!sale) return null;

  // Only the answer for the lines on screen counts. While it is missing the counter shows no split and the
  // confirm button stays shut: a return hands money out of a drawer, and the old fallback printed the screen's
  // own arithmetic - on an insured sale of 100.00 it said 100.00 to the customer where the server posts 34.00.
  const split = preview && preview.key === previewKey ? preview.split : null;
  const splitFailed = !!(preview && preview.key === previewKey && preview.failed);
  const canConfirm = previewLines.length > 0 && !!split;

  // Units are counted in tablets throughout: a line sold as boxes still has to allow two strips back.
  const boxTabs = (it: SaleRecord['items'][number]) => Math.max(1, it.tablets_per_box || 1);
  const stripTabs = (it: SaleRecord['items'][number]) => Math.max(1, it.tablets_per_strip || 1);
  const sizeOf = (it: SaleRecord['items'][number], unit: string) =>
    unit === 'tablet' ? 1 : unit === 'strip' ? stripTabs(it) : boxTabs(it);
  const lineUnit = (it: SaleRecord['items'][number]) => it.unit || 'box';
  const lineTabs = (it: SaleRecord['items'][number]) =>
    it.line_tablets || Math.max(1, it.quantity) * sizeOf(it, lineUnit(it));
  const returnedTabs = (it: SaleRecord['items'][number]) =>
    it.returned_tablets ?? Math.round((it.returned_quantity || 0) * sizeOf(it, lineUnit(it)));
  const leftTabs = (it: SaleRecord['items'][number]) => Math.max(0, lineTabs(it) - returnedTabs(it));
  const unitOf = (it: SaleRecord['items'][number]) => returnUnit[it.id] || lineUnit(it);
  const leftIn = (it: SaleRecord['items'][number], unit: string) => Math.floor(leftTabs(it) / sizeOf(it, unit));
  const canUse = (it: SaleRecord['items'][number], unit: string) =>
    unit === 'tablet' ? boxTabs(it) > 1 : unit === 'strip' ? (it.tablets_per_box || 1) > stripTabs(it) : true;
  const unitWord = (unit: string) =>
    unit === 'tablet' ? L('قرص', 'tabs') : unit === 'strip' ? L('شريط', 'strip') : L('علبة', 'box');

  // The customer paid total_amount (invoice discount and tax included): each line returns its share of that,
  // pro-rated to the tablets coming back.
  const linesSum = sale.items.reduce((a, it) => a + it.line_total, 0);
  const returnRefund = sale.items.reduce((sum, it) => {
    const q = returnQty[it.id] || 0;
    const tabs = lineTabs(it);
    return sum + (tabs && linesSum ? (sale.total_amount * (it.line_total / linesSum) * (q * sizeOf(it, unitOf(it)))) / tabs : 0);
  }, 0);

  // A credit sale hands back the money already paid and cancels the rest of the debt (the owner's rule), so the
  // cashier is told what leaves the drawer - not the whole refund share, which is what the voucher splits.
  const creditSale = sale.payment_method === 'credit';
  const round2 = (v: number) => Math.round(v * 100) / 100;
  const paidSoFar = Math.min(Number(sale.amount_paid) || 0, Number(sale.total_amount) || 0);
  const debtCancelled = creditSale ? round2(Math.min(returnRefund, Math.max(0, (Number(sale.total_amount) || 0) - paidSoFar))) : 0;
  const cashBack = round2(Math.max(0, returnRefund - debtCancelled));

  const submitReturn = () => {
    const lines = Object.entries(returnQty)
      .filter(([, q]) => q > 0)
      .map(([id, q]) => {
        const line = sale.items.find((it) => it.id === Number(id));
        return {
          sale_item_id: Number(id),
          quantity: q,
          unit: line ? unitOf(line) : '',
          condition: returnCondition[Number(id)] || '',
        };
      });
    if (lines.length === 0) {
      notify(L('اختار كمية للمرتجع', 'Pick a quantity to return'), 'error');
      return;
    }
    if (lines.some((l) => !l.condition)) {
      // no default: "sellable" is a decision the pharmacist makes about the goods in their hand, not a guess
      notify(L('اختار حالة كل صنف راجع: سليم، مفتوح، تالف، منتهي',
               'Say what condition each returned item is in: sellable, opened, damaged or expired'), 'error');
      return;
    }
    if (!canConfirm) {
      // no server split for these lines: the drawer figure would be the screen's guess, so nothing goes out
      notify(L('استنى أرقام السيرفر للتقسيم قبل التأكيد', 'Wait for the server\'s split before confirming'), 'error');
      return;
    }
    return returnGuard(async () => {
      try {
        const res = await apiRequest(`/api/sales/${sale.id}/returns`, {
          method: 'POST',
          headers: { 'Idempotency-Key': idemKeyRef.current },
          body: JSON.stringify({ items: lines, reason: returnReason }),
        });
        idemKeyRef.current = newIdempotencyKey();
        if (res?.pending) {
          // above the owner's approval limit: the return waits for the owner, so nothing was refunded and no stock moved
          notify(L(`المرتجع فوق حد الموافقة (${money(res.total)} من الدرج). اتبعت للمالك للموافقة، ومفيش كاش خرج ولا مخزون رجع لسه.`,
                   `The ${money(res.total)} that would leave the drawer is above the owner's limit. It was sent to the owner for approval; no cash has gone back and no stock has moved yet.`), 'success');
          onClose();
          onDone();
          return;
        }
        notify(L('تم تسجيل المرتجع', 'Return saved'), 'info');
        onClose();
        onDone(res);
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };

  return (
    <div className="fixed inset-0 bg-slate-900/60 z-50 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label={title}>
      <div className="bg-white rounded-3xl w-full max-w-lg p-6 shadow-2xl">
        <div className="flex items-center justify-between mb-1">
          <h3 className="font-bold text-slate-900">
            {title} {sale.invoice_number}
          </h3>
          <button type="button" onClick={onClose} aria-label={L('إغلاق', 'Close')} className="p-1 rounded-lg hover:bg-slate-100 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>
        <p className="text-xs text-slate-500 mb-4">
          {L('اختار الكمية اللي هترجع من كل صنف.', 'Choose how much of each item comes back.')}{' '}
          <span className="text-slate-400">({formatDate(sale.created_at, lang, true)})</span>
        </p>
        <div className="space-y-2 max-h-72 overflow-y-auto">
          {sale.items.map((it) => {
            const unit = unitOf(it);
            const left = leftIn(it, unit);
            const leftNow = leftTabs(it);
            const soldTabs = lineTabs(it);
            const units: { id: string; icon: React.ReactNode; label: string }[] = [
              { id: 'box', icon: <Package className="w-3.5 h-3.5" />, label: L('علبة', 'Box') },
              { id: 'strip', icon: <Layers className="w-3.5 h-3.5" />, label: L('شريط', 'Strip') },
              { id: 'tablet', icon: <Pill className="w-3.5 h-3.5" />, label: L('قرص', 'Tablet') },
            ];
            return (
              <div key={it.id} className="border border-slate-200 rounded-xl px-3 py-2 space-y-2">
                <div className="flex items-center justify-between gap-3">
                  <div className="min-w-0">
                    <div className="text-sm font-semibold truncate">{pick(it.medicine_name_en, it.medicine_name_ar)}</div>
                    <div className="text-[11px] text-slate-400">
                      {L('اتباع', 'Sold')} {formatNum(it.quantity, lang)} {unitWord(lineUnit(it))}
                      {soldTabs > it.quantity &&
                        ` (${formatNum(soldTabs, lang)} ${L('قرص', 'tabs')})`}
                      {!!returnedTabs(it) &&
                        ` - ${L('مرتجع قبل كده', 'returned before')} ${formatNum(returnedTabs(it), lang)} ${L('قرص', 'tabs')}`}
                    </div>
                  </div>
                  <span className="text-[11px] text-slate-500 whitespace-nowrap" data-testid={`left-${it.id}`}>
                    {L('متبقي', 'Left')} {formatNum(leftNow, lang)} {L('قرص', 'tabs')}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <div className="flex gap-1" role="group" aria-label={`${L('وحدة المرتجع', 'Return unit')}: ${pick(it.medicine_name_en, it.medicine_name_ar)}`}>
                    {units.map((u) => {
                      const usable = canUse(it, u.id) && leftIn(it, u.id) > 0;
                      const active = unit === u.id;
                      return (
                        <button
                          key={u.id}
                          type="button"
                          disabled={!usable && !active}
                          aria-pressed={active}
                          aria-label={`${u.label}: ${pick(it.medicine_name_en, it.medicine_name_ar)}`}
                          onClick={() => {
                            // switching the unit re-clamps: one box of a 30-tablet pack is not 30 boxes
                            const q = Math.min(returnQty[it.id] || 0, leftIn(it, u.id));
                            setReturnUnit({ ...returnUnit, [it.id]: u.id });
                            setReturnQty({ ...returnQty, [it.id]: q });
                          }}
                          className={`flex items-center gap-1 px-2 py-1 rounded-lg border text-[11px] cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed ${
                            active ? 'bg-teal-600 text-white border-teal-600' : 'bg-white text-slate-600 border-slate-300'
                          }`}
                        >
                          {u.icon}
                          {u.label}
                        </button>
                      );
                    })}
                  </div>
                  <input
                    type="text"
                    inputMode="numeric"
                    dir="ltr"
                    aria-label={`${L('كمية المرتجع', 'Return quantity')}: ${pick(it.medicine_name_en, it.medicine_name_ar)}`}
                    disabled={left === 0}
                    value={returnQty[it.id] || 0}
                    onChange={(e) => {
                      // text so an Arabic keyboard works (٣); clamp to what is left to return in this unit
                      const raw = digitsToAscii(e.target.value).replace(/[^0-9]/g, '');
                      const v = Math.max(0, Math.min(left, Number(raw) || 0));
                      setReturnQty({ ...returnQty, [it.id]: v });
                    }}
                    className="w-20 border border-slate-300 rounded-lg px-2 py-1 text-center text-sm"
                  />
                  {(returnQty[it.id] || 0) > 0 && (
                    <select
                      aria-label={`${L('حالة الصنف الراجع', 'Condition')}: ${pick(it.medicine_name_en, it.medicine_name_ar)}`}
                      value={returnCondition[it.id] || ''}
                      onChange={(e) => setReturnCondition({ ...returnCondition, [it.id]: e.target.value })}
                      className="w-32 border border-slate-300 rounded-lg px-2 py-1 text-sm"
                    >
                      <option value="">{L('اختار الحالة', 'Condition…')}</option>
                      <option value="sellable">{L('سليم', 'Sellable')}</option>
                      <option value="opened">{L('مفتوح', 'Opened')}</option>
                      <option value="damaged">{L('تالف', 'Damaged')}</option>
                      <option value="expired">{L('منتهي', 'Expired')}</option>
                    </select>
                  )}
                </div>
              </div>
            );
          })}
        </div>
        <input
          value={returnReason}
          onChange={(e) => setReturnReason(e.target.value)}
          placeholder={L('سبب المرتجع (اختياري)', 'Reason (optional)')}
          className="mt-3 w-full border border-slate-300 rounded-xl px-3 py-2 text-sm"
        />
        <div className="mt-4 flex items-center justify-between">
          <div className="text-sm space-y-0.5" data-testid="return-preview">
            {split ? (
              <>
                <div>
                  {L('المرتجع', 'Refund')}: <b data-testid="preview-refund">{money(split.refund_amount)}</b>
                </div>
                {split.company_part > 0 && (
                  <div className="text-[11px] text-sky-800" data-testid="preview-insurer">
                    {L('حصة التأمين', 'Insurer share')}: <b>-{money(split.company_part)}</b>
                  </div>
                )}
                {split.debt_part > 0 && (
                  <div className="text-[11px] text-slate-500" data-testid="preview-debt">
                    {L('منها إلغاء مديونية', 'Of it debt cancelled')}: <b>{money(split.debt_part)}</b>
                  </div>
                )}
                {returnRails(split).length > 1 ? (
                  returnRails(split).map(({ method, amount }) => (
                    <div key={method} data-testid={`preview-rail-${method}`}>
                      {railLabel(method)}: <b>{money(amount)}</b>
                    </div>
                  ))
                ) : (
                  // one rail, or a server that did not send its split: the label comes from the rail the response
                  // names, never from an assumption that money leaving the till is cash (#1505)
                  <div data-testid={`preview-rail-${returnRails(split)[0]?.method || split.refund_method || 'unknown'}`}>
                    {railLabel(returnRails(split)[0]?.method || split.refund_method || '')}:{' '}
                    <b data-testid="preview-net">{money(split.net_to_customer)}</b>
                  </div>
                )}
              </>
            ) : splitFailed ? (
              <>
                <div className="text-[11px] text-rose-700" data-testid="preview-unavailable">
                  {L('السيرفر ما ردّش بتقسيم المرتجع. غيّر الكمية أو اقفل وافتح المرتجع تاني — مش هينفع يتأكد من غير أرقامه.',
                     'The server did not answer with the split. Change the quantity or reopen the return; it cannot be confirmed without its figures.')}
                </div>
                <div className="text-[11px] text-slate-500" data-testid="preview-estimate">
                  {L('تقدير غير مؤكد', 'Unconfirmed estimate')}: {L('المرتجع', 'Refund')} <b>{money(returnRefund)}</b>
                  {creditSale && (
                    <>
                      {' · '}{L('كاش', 'Cash')} <b>{money(cashBack)}</b>
                      {' · '}{L('إلغاء مديونية', 'Debt cancelled')} <b>{money(debtCancelled)}</b>
                    </>
                  )}
                </div>
              </>
            ) : previewLines.length === 0 ? (
              <div className="text-[11px] text-slate-400">
                {L('اختار كمية عشان يظهر تقسيم المرتجع', 'Pick a quantity to see the split')}
              </div>
            ) : (
              <div className="text-[11px] text-slate-500" data-testid="preview-pending">
                {L('بيتم جلب التقسيم من السيرفر...', 'Getting the split from the server...')}
              </div>
            )}
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 rounded-xl text-sm text-slate-600 hover:bg-slate-100 cursor-pointer"
            >
              {L('إلغاء', 'Cancel')}
            </button>
            <button
              type="button"
              onClick={submitReturn}
              disabled={!canConfirm}
              className="px-4 py-2 rounded-xl text-sm font-semibold bg-rose-600 text-white hover:bg-rose-700 cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
            >
              {L('تأكيد المرتجع', 'Confirm return')}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};

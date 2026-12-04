import React, { useEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { apiRequest, newIdempotencyKey } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatNum } from '@/shared/i18n/i18n';
import { SaleRecord } from '@/shared/types';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { digitsToAscii } from '@/shared/lib/countInput';

export interface POSReturnModalProps {
  sale: SaleRecord | null;
  onClose: () => void;
  onDone: (ret?: any) => void;
}

export const POSReturnModal: React.FC<POSReturnModalProps> = ({ sale, onClose, onDone }) => {
  const { lang, pick, money, notify } = useApp();
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);

  const title = L('مرتجع فاتورة', 'Return items');
  const [returnQty, setReturnQty] = useState<Record<number, number>>({});
  const [returnReason, setReturnReason] = useState('');
  const returnGuard = useSubmitGuard();
  // One stable key per invoice being returned: a retry after a dropped
  // connection replays the SAME key so the backend dedupes instead of
  // recording the return twice.
  const idemKeyRef = useRef(newIdempotencyKey());

  useEffect(() => {
    setReturnQty({});
    setReturnReason('');
    idemKeyRef.current = newIdempotencyKey();
  }, [sale?.id]);

  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', k);
    return () => window.removeEventListener('keydown', k);
  }, [onClose]);

  if (!sale) return null;

  // The customer paid total_amount (invoice discount and tax included): each line returns its share of that.
  const linesSum = sale.items.reduce((a, it) => a + it.line_total, 0);
  const returnRefund = sale.items.reduce((sum, it) => {
    const q = returnQty[it.id] || 0;
    return sum + (it.quantity && linesSum ? (sale.total_amount * (it.line_total / linesSum) * q) / it.quantity : 0);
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
      .map(([id, q]) => ({ sale_item_id: Number(id), quantity: q }));
    if (lines.length === 0) {
      notify(L('اختار كمية للمرتجع', 'Pick a quantity to return'), 'error');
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
        notify(L('تم تسجيل المرتجع وإرجاع الكميات للمخزون', 'Return saved and stock restored'), 'info');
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
            const left = it.quantity - (it.returned_quantity || 0);
            return (
              <div key={it.id} className="flex items-center justify-between gap-3 border border-slate-200 rounded-xl px-3 py-2">
                <div className="min-w-0">
                  <div className="text-sm font-semibold truncate">{pick(it.medicine_name_en, it.medicine_name_ar)}</div>
                  <div className="text-[11px] text-slate-400">
                    {L('اتباع', 'Sold')} {formatNum(it.quantity, lang)}{' '}
                    {it.unit === 'tablet' ? L('قرص', 'tabs') : it.unit === 'strip' ? L('شريط', 'strip') : L('علبة', 'box')}
                    {!!it.returned_quantity &&
                      ` - ${L('مرتجع قبل كده', 'returned before')} ${formatNum(it.returned_quantity, lang)}`}
                  </div>
                </div>
                <input
                  type="text"
                  inputMode="numeric"
                  dir="ltr"
                  aria-label={`${L('كمية المرتجع', 'Return quantity')}: ${pick(it.medicine_name_en, it.medicine_name_ar)}`}
                  disabled={left === 0}
                  value={returnQty[it.id] || 0}
                  onChange={(e) => {
                    // text so an Arabic keyboard works (٣); clamp to what is left to return
                    const raw = digitsToAscii(e.target.value).replace(/[^0-9]/g, '');
                    const v = Math.max(0, Math.min(left, Number(raw) || 0));
                    setReturnQty({ ...returnQty, [it.id]: v });
                  }}
                  className="w-20 border border-slate-300 rounded-lg px-2 py-1 text-center text-sm"
                />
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
            {creditSale ? (
              <>
                <div>
                  {L('كاش للعميل', 'Cash back')}: <b data-testid="preview-cash">{money(cashBack)}</b>
                </div>
                <div className="text-[11px] text-slate-500">
                  {L('إلغاء مديونية', 'Debt cancelled')}: <b data-testid="preview-debt">{money(debtCancelled)}</b>
                </div>
              </>
            ) : (
              <div>
                {L('المبلغ المسترد', 'Refund')}: <b>{money(returnRefund)}</b>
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
              className="px-4 py-2 rounded-xl text-sm font-semibold bg-rose-600 text-white hover:bg-rose-700 cursor-pointer"
            >
              {L('تأكيد المرتجع', 'Confirm return')}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};

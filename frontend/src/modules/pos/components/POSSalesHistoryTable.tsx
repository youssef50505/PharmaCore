import React from 'react';
import { Printer, FileDown, RotateCcw, TriangleAlert } from 'lucide-react';
import { useApp } from '@/shared/state/AppContext';
import { customerDisplayName } from '@/shared/lib/customerName';
import { formatDate } from '@/shared/i18n/i18n';
import { SaleRecord } from '@/shared/types';
import { hasAnyRole } from '@/shared/lib/roles';

const HISTORY_PAY_LABELS: Record<string, { ar: string; en: string }> = {
  cash: { ar: 'نقدي', en: 'Cash' },
  card: { ar: 'فيزا', en: 'Card' },
  instapay: { ar: 'إنستاباي', en: 'InstaPay' },
  wallet: { ar: 'محفظة', en: 'Wallet' },
  credit: { ar: 'آجل', en: 'Credit' },
  insurance: { ar: 'تأمين', en: 'Insurance' },
};

const STATUS_LABELS: Record<string, { ar: string; en: string }> = {
  completed: { ar: 'مكتملة', en: 'Completed' },
  refunded: { ar: 'مستردة', en: 'Refunded' },
};

// A returned invoice is not "completed" on the paper trail: the row says how much of it came back (#2393).
const REFUND_LABELS: Record<string, { ar: string; en: string }> = {
  partial: { ar: 'مرتجع جزئي', en: 'Partially refunded' },
  full: { ar: 'مرتجع كامل', en: 'Fully refunded' },
};

export interface POSSalesHistoryTableProps {
  sales: SaleRecord[];
  onViewReceipt: (sale: SaleRecord) => void;
  onDownloadPdf?: (sale: SaleRecord) => void;
  onReturn: (sale: SaleRecord) => void;
}

export const POSSalesHistoryTable: React.FC<POSSalesHistoryTableProps> = ({
  sales,
  onViewReceipt,
  onDownloadPdf,
  onReturn,
}) => {
  const { user, lang, pick, money } = useApp();
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);

  const canReturn = user && hasAnyRole(user.role, ['admin', 'shift_manager', 'pharmacist', 'assistant']);

  return (
    // The card bounds the table instead of clipping it (#1869): it takes the height it is given, and the wrapper
    // scrolls both ways inside it, so every row's print, PDF and return buttons can be reached.
    <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden flex flex-col min-h-0">
      <div className="overflow-auto min-h-0 flex-1">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-xs text-slate-500 uppercase border-b border-slate-200">
            <tr>
              <th className="px-4 py-3 text-start">{L('الفاتورة', 'Invoice')}</th>
              <th className="px-4 py-3 text-start">{L('العميل', 'Customer')}</th>
              <th className="px-4 py-3 text-start">{L('الكاشير', 'Cashier')}</th>
              <th className="px-4 py-3 text-start">{L('الدفع', 'Payment')}</th>
              <th className="px-4 py-3 text-end">{L('الإجمالي', 'Total')}</th>
              <th className="px-4 py-3 text-center">{L('الحالة', 'Status')}</th>
              <th className="px-4 py-3 text-end">{L('إجراءات', 'Actions')}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {sales.map((s) => {
              const payInfo = HISTORY_PAY_LABELS[s.payment_method];
              const payText = payInfo ? L(payInfo.ar, payInfo.en) : s.payment_method;
              const statusInfo = STATUS_LABELS[s.status];
              // what came back on this invoice, when the server sent it: a sale with returns keeps status "completed"
              // (only the old whole-invoice refund flips it), so the badge is read from the refund, not the status
              const refund = s.refund && s.refund.count > 0 ? s.refund : null;
              const refundState = refund ? (refund.state === 'full' ? 'full' : 'partial') : null;
              const statusText = refundState
                ? L(REFUND_LABELS[refundState].ar, REFUND_LABELS[refundState].en)
                : statusInfo
                  ? L(statusInfo.ar, statusInfo.en)
                  : s.status;
              const statusClass = refundState === 'full'
                ? 'bg-rose-100 text-rose-700'
                : refundState === 'partial'
                  ? 'bg-amber-100 text-amber-800'
                  : s.status === 'completed'
                    ? 'bg-emerald-100 text-emerald-800'
                    : 'bg-rose-100 text-rose-700';
              // What the customer actually handed over: the payment net of the change, which is what a refund is a part
              // of. "Refund 68.00 of 400.00" says 68 came back out of 400 instead of reading as a wrong number on a 400
              // invoice (#2393). When more came back than he paid - a credit return that cancelled debt, or a row
              // written before #2387 - the row must not claim "of" a figure the refund went over: it prints the amount
              // and names the gap instead.
              const paid = Math.max(0, (s.amount_paid || 0) - (s.change_amount || 0));
              const refundBasis = paid > 0 ? paid : Math.max(0, s.total_amount || 0);
              const overPaid = refund !== null && refund.amount > refundBasis + 0.005;

              const viewLabel = L('طباعة الإيصال', 'View / Print Receipt');
              const pdfLabel = L('تحميل PDF', 'Download PDF');
              const returnLabel = L('مرتجع مُصرَّح', 'Authorized Return');

              return (
                <tr key={s.id} className="hover:bg-slate-50">
                  <td className="px-4 py-3">
                    <div className="font-mono text-xs font-bold text-teal-700">{s.invoice_number}</div>
                    <div className="text-[11px] text-slate-400">{formatDate(s.created_at, lang, true)}</div>
                  </td>
                  <td className="px-4 py-3 text-xs">
                    {customerDisplayName(s, lang)}
                    {s.order_type === 'delivery' && (
                      <span className="ms-1.5 px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 font-bold">
                        {L('توصيل', 'Delivery')}
                        {s.driver_name ? ` • ${s.driver_name}` : ''}
                      </span>
                    )}
                  </td>
                  <td className="px-4 py-3 text-xs">{pick(s.cashier_name_en, s.cashier_name_ar)}</td>
                  <td className="px-4 py-3 text-xs font-semibold">{payText}</td>
                  <td className="px-4 py-3 text-end font-bold">{money(s.total_amount)}</td>
                  <td className="px-4 py-3 text-center">
                    <span
                      data-testid="sale-status"
                      className={`px-2 py-0.5 rounded-full text-[11px] font-bold ${statusClass}`}
                    >
                      {statusText}
                    </span>
                    {refund &&
                      (overPaid ? (
                        <div
                          className="mt-1 text-[11px] font-semibold text-amber-700"
                          data-testid="refund-amount"
                          title={L('المرتجع أكبر من اللي اتدفع على الفاتورة', 'The refund is larger than what was paid on this invoice')}
                        >
                          <TriangleAlert className="inline w-3 h-3 me-1 align-[-2px]" aria-hidden="true" />
                          {L('مرتجع', 'Refund')} {money(refund.amount)} —{' '}
                          {L('أكثر من المدفوع', 'more than the')} {money(refundBasis)}
                        </div>
                      ) : (
                        <div className="mt-1 text-[11px] font-semibold text-slate-600" data-testid="refund-amount">
                          {L('مرتجع', 'Refund')} {money(refund.amount)} {L('من', 'of')} {money(refundBasis)}
                        </div>
                      ))}
                  </td>
                  <td className="px-4 py-3 text-end">
                    <div className="inline-flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => onViewReceipt(s)}
                        className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-600 cursor-pointer"
                        title={viewLabel}
                        aria-label={viewLabel}
                      >
                        <Printer className="w-4 h-4" />
                      </button>
                      <button
                        type="button"
                        onClick={() => (onDownloadPdf ? onDownloadPdf(s) : onViewReceipt(s))}
                        className="p-1.5 rounded-lg hover:bg-teal-50 text-teal-700 cursor-pointer"
                        title={pdfLabel}
                        aria-label={pdfLabel}
                      >
                        <FileDown className="w-4 h-4" />
                      </button>
                      {/* a fully returned invoice has nothing left to take back: the server refuses the return, so the
                          button must not offer it (#2393) */}
                      {s.status === 'completed' && refundState !== 'full' && canReturn && (
                        <button
                          type="button"
                          onClick={() => onReturn(s)}
                          className="p-1.5 rounded-lg hover:bg-rose-50 text-rose-600 cursor-pointer"
                          title={returnLabel}
                          aria-label={returnLabel}
                        >
                          <RotateCcw className="w-4 h-4" />
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
};

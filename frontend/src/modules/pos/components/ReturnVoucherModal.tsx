import React, { useEffect, useRef, useState } from 'react';
import { X, Printer, FileDown } from 'lucide-react';
import { apiDownload } from '@/shared/api/api';
import { printFailureNotice, printPage } from '@/shared/lib/print';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatNum } from '@/shared/i18n/i18n';
import { buildThermalReceiptDocument, getDesktopBridge } from '@/shared/lib/desktop';

export interface ReturnVoucherItem {
  medicine_name_en: string;
  medicine_name_ar: string;
  unit: string;
  quantity: number;
  amount: number;
}

export interface ReturnVoucherData {
  id?: number; // the return row's id: the PDF route needs it, the slip itself prints return_number
  return_number: string;
  invoice_number?: string;
  created_at: string;
  user_name_en?: string;
  user_name_ar?: string;
  refund_method: string;
  rails?: Record<string, number> | null; // a split-tender sale's return: what went back on each rail
  refund_amount: number;
  debt_part?: number;
  company_part?: number;
  reason?: string;
  items: ReturnVoucherItem[];
  /** the shop identity frozen on this return when it was booked (#2109), so a reprint prints the company the
   *  customer was handed and not the settings of the day */
  shop?: {
    pharmacy_name_en?: string;
    pharmacy_name_ar?: string;
    phone?: string;
    tax_number?: string;
    /** false on a return booked before the identity was frozen: the numbers above are today's settings */
    frozen?: boolean;
  } | null;
}

const REFUND_LABELS: Record<string, { ar: string; en: string }> = {
  cash: { ar: 'نقدي', en: 'Cash' },
  card: { ar: 'فيزا', en: 'Card' },
  instapay: { ar: 'إنستاباي', en: 'InstaPay' },
  wallet: { ar: 'محفظة', en: 'Wallet' },
  credit: { ar: 'آجل', en: 'Credit' },
};

export interface ReturnVoucherModalProps {
  ret: ReturnVoucherData | null;
  shop: Record<string, string>;
  onClose: () => void;
}

export const ReturnVoucherModal: React.FC<ReturnVoucherModalProps> = ({ ret, shop, onClose }) => {
  const { lang, pick, money, notify } = useApp();
  // Esc closes, like the return-entry modal, so a keyboard-only cashier is never stuck
  useEffect(() => {
    if (!ret) return;
    const k = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', k);
    return () => window.removeEventListener('keydown', k);
  }, [ret, onClose]);
  const [printing, setPrinting] = useState(false);
  // The voucher prints the identity frozen on the return when it was booked, and the server sends it with the
  // return. The settings snapshot the till took when the page opened can be newer than the return it is reprinting,
  // and a printed tax number is the ETA identity of the document (#2109). `frozen: false` is the one case the
  // return has no identity of its own, and the numbers fall back to that snapshot. The logo always comes from the
  // snapshot: it is not sent with a return.
  const { frozen: _identityFrozen, ...issuedIdentity } = (ret && ret.shop) || {};
  const shopPrint: Record<string, string | undefined> = { ...shop, ...issuedIdentity };
  const voucherRef = useRef<HTMLDivElement>(null);

  if (!ret) return null;

  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);
  const methodLabel = REFUND_LABELS[ret.refund_method] ? L(REFUND_LABELS[ret.refund_method].ar, REFUND_LABELS[ret.refund_method].en) : ret.refund_method;

  const triggerPrint = async () => {
    const bridge = getDesktopBridge();
    if (bridge) {
      try {
        const cfg = await bridge.getConfig();
        if (cfg.silentPrint) {
          const paperWidthMm: 80 | 58 = cfg.paperWidthMm === 58 ? 58 : 80;
          // A cash refund hands money OUT of the drawer, so the drawer opens for cash refunds only.
          const openDrawer = Boolean(cfg.autoOpenCashDrawer && (ret.rails ? (ret.rails.cash || 0) > 0 : ret.refund_method === 'cash'));
          const firstCopy = voucherRef.current?.firstElementChild;
          const innerHtml = firstCopy ? firstCopy.outerHTML : voucherRef.current?.innerHTML || '';
          if (innerHtml && typeof bridge.printReceiptHtml === 'function') {
            setPrinting(true);
            try {
              const doc = buildThermalReceiptDocument(innerHtml, lang, paperWidthMm);
              const res = await bridge.printReceiptHtml(doc, {
                deviceName: cfg.printerName || undefined,
                copies: 1,
                paperWidthMm,
                openDrawer,
              });
              if (res.ok) return;
              // The thermal job may already have reached the printer; let the cashier decide in the dialog.
              notify(printFailureNotice(res.error, lang), 'info');
            } finally {
              setPrinting(false);
            }
          }
        }
      } catch {
        // fall back to printPage(lang)
      }
    }
    printPage(lang);
  };

  return (
    <div className="fixed inset-0 bg-slate-900/60 z-50 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label={L('إيصال مرتجع', 'Return voucher')}>
      <div className="bg-white rounded-3xl w-full max-w-md p-6 shadow-2xl">
        <div className="flex items-center justify-between mb-4">
          <h3 className="font-bold text-slate-900">{L('إيصال مرتجع', 'Return voucher')}</h3>
          <button type="button" onClick={onClose} aria-label={L('إغلاق', 'Close')} className="p-1 rounded-lg hover:bg-slate-100 cursor-pointer">
            <X className="w-5 h-5" />
          </button>
        </div>
        <div ref={voucherRef} className="print-area">
          <div className="p-4 rounded-2xl border border-dashed border-slate-300 space-y-3 text-xs">
            <div className="text-center border-b border-dashed border-slate-300 pb-3">
              {shopPrint.pharmacy_logo && (
                <img src={shopPrint.pharmacy_logo} alt="" className="mx-auto mb-1.5 max-h-16 max-w-[160px] object-contain" />
              )}
              <div className="font-extrabold text-base text-slate-900">
                {shopPrint.pharmacy_name_en || 'PharmaCore Pharmacy'}
                {shopPrint.pharmacy_name_ar ? ` • ${shopPrint.pharmacy_name_ar}` : ''}
              </div>
              {/* The pharmacy's tax number and phone, printed only when the settings hold them: the backend's own
                  return receipt prints them, and the paper the customer leaves with has to say the same thing. A
                  slip with an empty "Tax No.:" line is worse than a slip without one (#2109). */}
              {(shopPrint.tax_number || shopPrint.phone) && (
                <div data-testid="voucher-shop-tax" className="flex flex-wrap items-center justify-center gap-x-3 text-[11px] text-slate-500 mt-0.5">
                  {shopPrint.tax_number ? (
                    <span>{L('الرقم الضريبي', 'Tax No.')}: <span dir="ltr">{shopPrint.tax_number}</span></span>
                  ) : null}
                  {shopPrint.phone ? (
                    <span>{L('تليفون', 'Phone')}: <span dir="ltr">{shopPrint.phone}</span></span>
                  ) : null}
                </div>
              )}
              <div className="font-mono font-bold text-teal-700 mt-1">{ret.return_number}</div>
              <div className="text-[11px] text-slate-400">{formatDate(ret.created_at, lang, true)}</div>
              {ret.invoice_number && (
                <div className="text-[11px] text-slate-500 mt-0.5">
                  {L('فاتورة أصلية', 'Original invoice')}: <span className="font-mono">{ret.invoice_number}</span>
                </div>
              )}
              <div className="text-[11px] text-slate-500">
                {L('الكاشير', 'Cashier')}: {pick(ret.user_name_en || '', ret.user_name_ar || '')}
              </div>
            </div>
            <div className="space-y-1.5">
              {ret.items.map((it, i) => (
                <div key={i} className="flex justify-between gap-2">
                  <div>
                    <div className="font-semibold">{pick(it.medicine_name_en, it.medicine_name_ar)}</div>
                    <div className="text-[10px] text-slate-400">
                      {formatNum(it.quantity, lang)}{' '}
                      {it.unit === 'tablet' ? L('قرص', 'tablets') : it.unit === 'strip' ? L('شريط', 'strips') : L('علبة', 'box')}
                    </div>
                  </div>
                  <div className="font-bold">{money(it.amount)}</div>
                </div>
              ))}
            </div>
            <div className="border-t border-dashed border-slate-300 pt-2.5 space-y-1">
              <div className="flex justify-between text-sm font-extrabold">
                <span>{L('المرتجع', 'Refund')}{ret.rails ? '' : ` (${methodLabel})`}</span>
                <span>{money(ret.refund_amount)}</span>
              </div>
              {ret.rails && Object.entries(ret.rails).map(([m, v]) => (
                <div key={m} className="flex justify-between text-slate-700" data-testid={`rail-${m}`}>
                  <span>{REFUND_LABELS[m] ? L(REFUND_LABELS[m].ar, REFUND_LABELS[m].en) : m}</span>
                  <span>{money(v)}</span>
                </div>
              ))}
              {(ret.company_part || 0) > 0 && (
                <div className="flex justify-between text-sky-800">
                  <span>{L('حصة التأمين', 'Insurer share')}</span>
                  <span>-{money(ret.company_part || 0)}</span>
                </div>
              )}
              {(ret.debt_part || 0) > 0 && (
                <div className="flex justify-between text-slate-500">
                  <span>{L('منها إلغاء مديونية', 'Of it debt cancelled')}</span>
                  <span>{money(ret.debt_part || 0)}</span>
                </div>
              )}
              {((ret.company_part || 0) > 0 || (ret.debt_part || 0) > 0) && (
                <div className="flex justify-between font-bold">
                  <span>{L('صافي للعميل', 'Net to customer')}</span>
                  <span>{money(ret.refund_amount - (ret.company_part || 0) - (ret.debt_part || 0))}</span>
                </div>
              )}
              {ret.reason && (
                <div className="text-[11px] text-slate-500">
                  {L('السبب', 'Reason')}: {ret.reason}
                </div>
              )}
            </div>
            <div className="border-t border-dashed border-slate-300 pt-6 flex justify-between text-slate-500">
              <span>{L('توقيع العميل', 'Customer signature')}: ................</span>
              <span>{L('الصيدلي', 'Pharmacist')}: ................</span>
            </div>
            <div className="text-center text-[10px] text-slate-400 pt-2 border-t border-dashed border-slate-200">
              {L('تم استلام الأصناف وإرجاعها للمخزون', 'Items received and returned to stock')}
            </div>
          </div>
        </div>
        <div className="flex gap-2 mt-4">
          <button
            type="button"
            onClick={triggerPrint}
            disabled={printing}
            className="flex-1 py-2.5 rounded-xl bg-teal-700 text-white text-xs font-bold flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-60"
          >
            <Printer className="w-4 h-4" />
            {L('طباعة', 'Print')}
          </button>
          <button
            type="button"
            data-testid="return-download-pdf"
            onClick={() => {
              // the voucher as a document the customer keeps, next to the thermal slip and not instead of it
              if (!ret?.id) return;
              apiDownload(`/api/returns/${ret.id}/receipt/pdf`, `${ret.return_number || 'return'}.pdf`)
                .catch((e: any) => notify(e?.message || L('التحميل فشل. حاول تاني.', 'The download failed. Try again.'), 'error' as any));
            }}
            className="flex-1 py-2.5 rounded-xl border border-slate-200 text-slate-700 text-xs font-bold flex items-center justify-center gap-1.5 cursor-pointer"
          >
            <FileDown className="w-4 h-4" />
            {L('تحميل PDF', 'Download PDF')}
          </button>
          <button
            type="button"
            onClick={onClose}
            className="flex-1 py-2.5 rounded-xl border border-slate-200 text-slate-700 text-xs font-bold cursor-pointer"
          >
            {L('تم', 'Done')}
          </button>
        </div>
      </div>
    </div>
  );
};

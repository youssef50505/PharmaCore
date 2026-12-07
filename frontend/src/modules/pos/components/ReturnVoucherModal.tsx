import React, { useEffect, useRef, useState } from 'react';
import { X, Printer } from 'lucide-react';
import { clampCopies, printFailureNotice, printPage } from '@/shared/lib/print';
import { apiDownload } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatNum } from '@/shared/i18n/i18n';
import { digitsToAscii } from '@/shared/lib/countInput';
import { buildThermalReceiptDocument, getDesktopBridge } from '@/shared/lib/desktop';
import ReceiptEtaBlock, { SlipEtaIdentity } from '@/modules/pos/components/ReceiptEtaBlock';

export interface ReturnVoucherItem {
  medicine_name_en: string;
  medicine_name_ar: string;
  unit: string;
  quantity: number;
  amount: number;
}

export interface ReturnVoucherData {
  id?: number;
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
  /** the return's own e-receipt block, the same one the sale slip prints (#1827) */
  etaUuid?: string;
  etaIdentity?: SlipEtaIdentity | null;
  etaNotice?: React.ReactNode;
  qrSlot?: React.ReactNode;
}

export const ReturnVoucherModal: React.FC<ReturnVoucherModalProps> = ({ ret, shop, onClose, etaUuid, etaIdentity, etaNotice, qrSlot }) => {
  const { lang, pick, money, notify } = useApp();
  // Esc closes, like the return-entry modal, so a keyboard-only cashier is never stuck
  useEffect(() => {
    if (!ret) return;
    const k = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', k);
    return () => window.removeEventListener('keydown', k);
  }, [ret, onClose]);
  const [printing, setPrinting] = useState(false);
  // the same copies control the receipt has: a shop that prints two copies of a sale prints two of a return
  const [copies, setCopies] = useState(1);
  const voucherRef = useRef<HTMLDivElement>(null);

  if (!ret) return null;

  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);
  const methodLabel = REFUND_LABELS[ret.refund_method] ? L(REFUND_LABELS[ret.refund_method].ar, REFUND_LABELS[ret.refund_method].en) : ret.refund_method;

  /** The A4 page of this return: the whole e-receipt on a sheet, for a customer who wants it stamped or an insurer
   *  that files it. The thermal voucher is what the till hands over (#1827). */
  const downloadA4 = async () => {
    if (!ret?.id) return;
    try {
      await apiDownload(`/api/returns/${ret.id}/receipt/pdf`, `${ret.return_number}.pdf`);
    } catch (e: any) {
      notify(e?.message || L('تعذر تنزيل الإيصال', 'Could not download the receipt'), 'error');
    }
  };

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
                copies,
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
          {Array.from({ length: copies }).map((_, ci) => (
          <div
            key={ci}
            className="p-4 rounded-2xl border border-dashed border-slate-300 space-y-3 text-xs"
            style={ci < copies - 1 ? { breakAfter: 'page' } : undefined}
          >
            <div className="text-center border-b border-dashed border-slate-300 pb-3">
              {shop.pharmacy_logo && (
                <img src={shop.pharmacy_logo} alt="" className="mx-auto mb-1.5 max-h-16 max-w-[160px] object-contain" />
              )}
              <div className="font-extrabold text-base text-slate-900">
                {shop.pharmacy_name_en || 'PharmaCore Pharmacy'}
                {shop.pharmacy_name_ar ? ` • ${shop.pharmacy_name_ar}` : ''}
              </div>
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
            {etaNotice}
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
            <ReceiptEtaBlock etaIdentity={etaIdentity} etaUuid={etaUuid} qrSlot={qrSlot} />
            <div className="border-t border-dashed border-slate-300 pt-6 flex justify-between text-slate-500">
              <span>{L('توقيع العميل', 'Customer signature')}: ................</span>
              <span>{L('الصيدلي', 'Pharmacist')}: ................</span>
            </div>
            <div className="text-center text-[10px] text-slate-400 pt-2 border-t border-dashed border-slate-200">
              {L('تم استلام الأصناف وإرجاعها للمخزون', 'Items received and returned to stock')}
            </div>
          </div>
          ))}
        </div>
        <div className="flex gap-2 mt-4">
          <label className="flex items-center gap-1.5 text-xs font-semibold text-slate-600 shrink-0">
            {L('عدد النسخ', 'Copies')}
            <input
              type="text"
              inputMode="numeric"
              dir="ltr"
              value={copies}
              onFocus={(e) => e.target.select()}
              onChange={(e) => {
                const raw = digitsToAscii(e.target.value).replace(/[^0-9]/g, '');
                if (raw !== '') setCopies(clampCopies(raw));
              }}
              className="w-14 text-center py-1.5 rounded-lg border border-slate-300 font-bold"
            />
          </label>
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
            onClick={downloadA4}
            disabled={!ret.id}
            title={L('إيصال A4 (PDF)', 'A4 receipt (PDF)')}
            className="flex-1 py-2.5 rounded-xl border border-slate-200 text-slate-700 text-xs font-bold cursor-pointer disabled:opacity-60"
          >
            {L('إيصال A4 (PDF)', 'A4 receipt (PDF)')}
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

import React, { useEffect, useRef, useState } from 'react';
import { drawerFailureNotice, printFailureNotice, printPage } from '@/shared/lib/print';
import { Banknote, Printer, FileDown, X } from 'lucide-react';
import { apiDownload } from '@/shared/api/api';
import { customerDisplayName } from '@/shared/lib/customerName';
import { useApp } from '@/shared/state/AppContext';
import { formatDateLong, formatEGP, formatNum, formatPct, formatTime } from '@/shared/i18n/i18n';
import { SaleRecord } from '@/shared/types';
import { buildThermalReceiptDocument, getDesktopBridge, isDesktopApp } from '@/shared/lib/desktop';
import { digitsToAscii } from '@/shared/lib/countInput';
import { apiRequest } from '@/shared/api/api';

/** Sales whose receipt has already kicked the cash drawer in this session. The drawer opens for the sale, not for the
 *  paper: a second print of the same invoice must not look like another transaction (#1700). */
const drawerOpenedForSale = new Set<number>();

/** Test seam: the guard lives for the session, and a test file prints the same sample sale more than once. */
export const resetReceiptDrawerGuard = () => drawerOpenedForSale.clear();

const RECEIPT_PAY_LABELS: Record<string, { ar: string; en: string }> = {
  cash: { ar: 'نقدي', en: 'Cash' },
  card: { ar: 'فيزا', en: 'Card' },
  instapay: { ar: 'إنستاباي', en: 'InstaPay' },
  wallet: { ar: 'محفظة', en: 'Wallet' },
  credit: { ar: 'آجل', en: 'Credit' },
  insurance: { ar: 'تأمين', en: 'Insurance' },
};

/** One part of a refund, as the paper names it: an amount and where it went. */
export interface RefundPart { amount: number; label: string }

const RAIL_WORD: Record<string, { ar: string; en: string }> = {
  cash: { ar: 'نقدي', en: 'by cash' },
  card: { ar: 'بطاقة', en: 'by card' },
  instapay: { ar: 'إنستاباي', en: 'by InstaPay' },
  wallet: { ar: 'محفظة', en: 'by wallet' },
};

const railWord = (method: string, ar: boolean) => {
  const word = RAIL_WORD[String(method || '').toLowerCase()];
  if (word) return ar ? word.ar : word.en;
  return ar ? String(method) : `by ${method}`;
};

/**
 * What came back on a refunded invoice, one part per stored figure (#1708).
 *
 * The parts are read, never derived: each rail in the return's own `rails`, the insurer's share in `company_part`, a
 * balance paid down in `debt_part`. Subtracting from `refund_amount` would land on the cash today and stop landing
 * the day a refund goes back over a wallet or against a balance - and an insured refund is where it already landed
 * wrong: the paper said the whole 68.00 came back in cash when 34.00 was cash and 34.00 went to the insurer. A row
 * written before `rails` existed falls back to its own `refund_method` at what the drawer hands back, the figure the
 * backend prints (`shift_read_model.return_cash_part`). When the named parts do not add up, the paper says a part is
 * not distributed and prints no number that completes it.
 *
 * `refundTotal` is the stored figure the parts are measured against, or null when the row carries none: a missing
 * total prints no 0.00 (tools/qc/money_zero_guard.py), and the paper then shows only the parts it was given.
 */
export function refundParts(ret: any, insurer: string, ar: boolean): { parts: RefundPart[]; undistributed: boolean; refundTotal: number | null } {
  const stored = ret?.refund_amount;
  const refund = stored == null || stored === '' || !Number.isFinite(Number(stored)) ? null : Number(stored);
  const company = Number(ret?.company_part ?? 0);
  const debt = ret?.debt_part == null ? null : Number(ret.debt_part);
  const parts: RefundPart[] = [];
  const rails: Record<string, number> = {};
  if (typeof ret?.rails === 'string' && ret.rails.trim() !== '') {
    try {
      const parsed = JSON.parse(ret.rails);
      if (parsed && typeof parsed === 'object') {
        for (const [method, amount] of Object.entries(parsed)) {
          const value = Number(amount);
          if (Number.isFinite(value) && value > 0) rails[method] = value;
        }
      }
    } catch {
      /* a stored split that will not parse is no split: the row's own method is its rail */
    }
  } else if (ret?.rails && typeof ret.rails === 'object') {
    for (const [method, amount] of Object.entries(ret.rails as Record<string, number>)) {
      const value = Number(amount);
      if (Number.isFinite(value) && value > 0) rails[method] = value;
    }
  }
  if (Object.keys(rails).length > 0) {
    for (const [method, amount] of Object.entries(rails)) parts.push({ amount, label: railWord(method, ar) });
  } else {
    const handedBack = refund === null ? 0 : refund - company - (debt ?? 0);
    if (handedBack > 0) parts.push({ amount: handedBack, label: railWord(ret?.refund_method || 'cash', ar) });
  }
  if (company > 0) {
    parts.push({ amount: company, label: insurer ? (ar ? `لـ ${insurer}` : `to ${insurer}`) : (ar ? 'للتأمين' : 'to the insurer') });
  }
  if (debt != null && debt > 0) parts.push({ amount: debt, label: ar ? 'سداد على الحساب' : 'settled against the balance' });
  const total = parts.reduce((sum, p) => sum + p.amount, 0);
  return { parts, undistributed: refund !== null && Math.abs(total - refund) > 0.004, refundTotal: refund };
}

export interface POSReceiptModalProps {
  sale: SaleRecord | null;
  shop: Record<string, string>;
  onClose: () => void;
  /** Opened from the sales history: the paper is a copy - it says so, and it never opens the cash drawer (#1700). */
  reprint?: boolean;
  onPrint?: (copies: number) => void;
  qrSlot?: React.ReactNode;
  /** the e-invoice notice for a slip that is not a submitted e-receipt (#1780); replaces the QR, never joins it */
  etaNotice?: React.ReactNode;
  /** the receipt's own UUID: the reference the tax authority finds this sale by, printed whenever a row exists */
  etaUuid?: string;
  extraActions?: React.ReactNode;
}

export const POSReceiptModal: React.FC<POSReceiptModalProps> = ({
  sale,
  shop,
  onClose,
  reprint = false,
  onPrint,
  qrSlot,
  etaNotice,
  etaUuid,
  extraActions,
}) => {
  const { lang, t, pick, money, notify } = useApp();
  const [copies, setCopies] = useState(1);
  const [openingDrawer, setOpeningDrawer] = useState(false);
  // the moment this paper is produced: a copy carries it beside the sale's own date, so two papers with one invoice
  // number can be told apart (#1700)
  const [printedAt, setPrintedAt] = useState<Date>(() => new Date());
  useEffect(() => { setPrintedAt(new Date()); }, [sale?.id, reprint]);
  const receiptRef = useRef<HTMLDivElement>(null);
  const printRef = useRef<HTMLButtonElement>(null);
  // A refunded invoice's paper says what came back, read from the return documents the sale already has (#1708).
  // The rows are fetched, not frozen into the sale: a return does not exist when the sale is written, it arrives
  // after it - sometimes years after - so there is nothing to freeze at that moment, and every row it lands with
  // carries its own rails, company_part and day. The refund row is a stored document; reprinting it shows the same
  // figures the day it was booked.
  const [refundRows, setRefundRows] = useState<any[] | null>(null);
  useEffect(() => {
    if (!sale || sale.status !== 'refunded') { setRefundRows(null); return undefined; }
    let alive = true;
    setRefundRows(null);
    apiRequest<any[]>(`/api/returns?sale_id=${sale.id}`)
      .then((rows) => { if (alive) setRefundRows(Array.isArray(rows) ? rows : []); })
      // a read that failed is not a refund that never happened: the paper stays silent rather than inventing a figure
      .catch(() => { if (alive) setRefundRows([]); });
    return () => { alive = false; };
  }, [sale?.id, sale?.status]);

  // Keyboard-first checkout: the sale completes with F9, so the receipt must also be
  // drivable without a mouse - Enter prints (unless a button already has focus, which
  // clicks natively), Escape closes. Focus starts on the print button.
  const triggerPrintRef = useRef<() => void>(() => {});
  useEffect(() => {
    printRef.current?.focus();
  }, [sale?.id]);
  // The listener has to survive the page re-rendering behind the dialog: POSPage hands down a fresh onClose on every
  // render, and while the till reloads after a sale that is a burst of renders. Keyed on [sale, onClose] the effect
  // tore the listener down and put it back for each one, and a press that landed in that gap was lost (#1512: 3 of
  // 16 presses on the sale just completed, each closing on the second press). The callback is read through a ref
  // instead, so the listener is attached once while the dialog is open and never re-registered under it.
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  const open = !!sale;
  useEffect(() => {
    if (!open) return;
    const k = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        closeRef.current();
      } else if (e.key === 'Enter' && (e.target as HTMLElement)?.tagName !== 'BUTTON') {
        e.preventDefault();
        triggerPrintRef.current();
      }
    };
    window.addEventListener('keydown', k);
    return () => window.removeEventListener('keydown', k);
  }, [open]);

  if (!sale) return null;

  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);
  const payInfo = RECEIPT_PAY_LABELS[sale.payment_method];
  const legLabel = (m: string) => { const i = RECEIPT_PAY_LABELS[m]; return i ? L(i.ar, i.en) : m; };
  const payLabel = (sale.payments?.length ?? 0) > 1
    ? sale.payments!.map((p) => `${legLabel(p.method)} ${money(p.amount)}`).join(' + ')
    : payInfo ? L(payInfo.ar, payInfo.en) : sale.payment_method;
  const desktop = isDesktopApp();

  const recordPrint = () => {
    // who printed it, when and how many: the audit row is what makes the paper trail real, and it is fire-and-forget
    // so a print never fails because the record did
    apiRequest(`/api/sales/${sale.id}/receipt-print`, {
      method: 'POST',
      body: JSON.stringify({ copies, reprint }),
    }).catch(() => {});
  };

  const triggerPrint = async () => {
    recordPrint();
    if (onPrint) {
      onPrint(copies);
      return;
    }
    const bridge = getDesktopBridge();
    if (bridge) {
      try {
        const cfg = await bridge.getConfig();
        if (cfg.silentPrint) {
          const paperWidthMm: 80 | 58 = cfg.paperWidthMm === 58 ? 58 : 80;
          // Split sales keep the LARGEST leg in payment_method, so a cash+card sale can
          // look like a card sale. Open the drawer whenever cash actually changed hands.
          const cashTendered =
            sale.payment_method === 'cash' || (sale.payments ?? []).some((p) => p.method === 'cash');
          // A reprint is paper, not a sale: it must not open the drawer, and the same sale must not kick it twice.
          const openDrawer = Boolean(
            cfg.autoOpenCashDrawer && cashTendered && !reprint && !drawerOpenedForSale.has(sale.id),
          );
          if (openDrawer) drawerOpenedForSale.add(sale.id);
          const firstCopy = receiptRef.current?.firstElementChild;
          const innerHtml = firstCopy ? firstCopy.outerHTML : receiptRef.current?.innerHTML || '';
          if (innerHtml && typeof bridge.printReceiptHtml === 'function') {
            const doc = buildThermalReceiptDocument(innerHtml, lang, paperWidthMm);
            const res = await bridge.printReceiptHtml(doc, {
              deviceName: cfg.printerName || undefined,
              copies,
              paperWidthMm,
              openDrawer,
            });
            if (res.ok) {
              // The paper is done; the drawer is a second job. A cash sale whose drawer stayed shut is said out loud.
              if (res.drawer && !res.drawer.ok) notify(drawerFailureNotice(res.drawer.error, lang), 'error');
              return;
            }
            // The thermal job may already have reached the printer, so a second silent job could print the receipt twice.
            // Let the cashier decide in the print dialog instead.
            notify(printFailureNotice(res.error, lang), 'info');
            printPage(lang);
            return;
          }
          if (typeof bridge.printSilent === 'function') {
            const res = await bridge.printSilent({ deviceName: cfg.printerName || undefined, copies });
            if (res.ok) return;
            notify(printFailureNotice(res.error, lang), 'info');
          }
        }
      } catch {
        // fall back to printPage(lang)
      }
    }
    printPage(lang);
  };

  triggerPrintRef.current = () => void triggerPrint();

  const handleOpenDrawer = async () => {
    const bridge = getDesktopBridge();
    if (!bridge || openingDrawer) return;
    setOpeningDrawer(true);
    try {
      const cfg = await bridge.getConfig().catch(() => null);
      const res = await bridge.openCashDrawer(cfg?.printerName || undefined);
      if (res.ok) {
        notify(L('تم فتح درج الكاش', 'Cash drawer opened'), 'success');
      } else {
        notify(drawerFailureNotice(res.error, lang), 'error');
      }
    } catch (err: any) {
      notify(drawerFailureNotice(err?.message, lang), 'error');
    } finally {
      setOpeningDrawer(false);
    }
  };

  // #2088: the server's `subtotal` is the gross of the lines and `discount_amount` is the invoice's own discount, so
  // printing that field alone printed 10.00 for an invoice whose discounts were 13.60 - and the backend PDF for the
  // same invoice printed 13.60. The slip prints every discount the customer was given, and each item row prints its
  // own gross (the stored amount plus the discount stored on that line) so the rows above add up to the subtotal row
  // and the discount row takes every discount off once. Net rows against a gross subtotal left the slip a piastre
  // short of its own subtotal on any bill that discounted a line (#2098).
  // The identity this paper prints is the one frozen on the sale when it was issued, and the server sends it with
  // the sale. The settings snapshot the till took when the page opened can be newer than the invoice it is reprinting
  // - the owner changed the tax number in July, this is March's invoice - and a printed tax number is the ETA
  // identity of the document, not a decoration (#2429). `frozen: false` is the one case the sale has no identity of
  // its own, and the numbers fall back to that snapshot. The logo always comes from the snapshot: it is not sent with
  // a sale.
  const { frozen: _identityFrozen, ...issuedIdentity } = sale.shop || {};
  const shopPrint: Record<string, string | undefined> = { ...shop, ...issuedIdentity };

  const lineDiscounts = (sale.items || []).reduce((sum, it) => sum + (it.discount_amount || 0), 0);
  const totalDiscount = (sale.discount_amount || 0) + lineDiscounts;

  // The unit price prints at the precision that makes its own row multiply out, the same rule the backend PDF uses
  // (sold_unit_price_text): three boxes at 33.3267 are 99.98, and a price printed as 33.33 reads 99.99 beside an
  // amount of 99.98 - a piastre the customer can work out at the counter (#2458). Two decimals when they multiply
  // out, four when they do not, and the exact per-unit share when the stored price cannot be made true by precision.
  const unitPriceText = (per: number, qty: number, amount: number): string => {
    const round = (v: number, d: number) => Math.round((v + Number.EPSILON) * 10 ** d) / 10 ** d;
    const target = round(amount, 2);
    const two = round(per, 2);
    if (!qty || round(two * qty, 2) === target) return money(two);
    const four = round(per, 4);
    if (round(four * qty, 2) === target) return formatEGP(four, lang, 4);
    const share = round(target / qty, 4);
    if (round(share * qty, 2) === target) return formatEGP(share, lang, 4);
    return money(two);
  };

  return (
    <div className="fixed inset-0 bg-slate-900/60 z-50 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label={L('إيصال البيع', 'Sale receipt')}>
      <div className="bg-white rounded-3xl w-full max-w-md p-6 shadow-2xl">
        <div className="flex items-center justify-between mb-4">
          <h3 className="font-bold text-slate-900">{L('إيصال البيع', 'Sales Receipt')}</h3>
          <button type="button" onClick={onClose} className="p-1 rounded-lg hover:bg-slate-100 cursor-pointer">
            <X className="w-5 h-5" />
          </button>
        </div>
        {/* On the screen and outside .print-area: the pharmacist needs to know the sale was not sent to ETA, and the
            customer's copy must not say it (#2271). */}
        {etaNotice && <div className="mb-3">{etaNotice}</div>}
        <div ref={receiptRef} className="print-area" data-testid="receipt-paper">
          {Array.from({ length: copies }).map((_, ci) => (
            <div
              key={ci}
              className={`p-4 rounded-2xl border border-dashed border-slate-300 space-y-3 text-xs ${
                ci === 0 ? '' : 'hidden print:block'
              }`}
              style={ci < copies - 1 ? { breakAfter: 'page' } : undefined}
            >
              <div className="text-center border-b border-dashed border-slate-300 pb-3">
                {shopPrint.pharmacy_logo && (
                  <img src={shopPrint.pharmacy_logo} alt="" className="mx-auto mb-1.5 max-h-16 max-w-[160px] object-contain" />
                )}
                <div className="font-extrabold text-base text-slate-900">
                  {/* the pharmacy's own language first: an Arabic slip leads with its Arabic name */}
                  {lang === 'ar'
                    ? (shopPrint.pharmacy_name_ar || 'صيدلية فارما كور') + (shopPrint.pharmacy_name_en ? ` • ${shopPrint.pharmacy_name_en}` : '')
                    : (shopPrint.pharmacy_name_en || 'PharmaCore Pharmacy') + (shopPrint.pharmacy_name_ar ? ` • ${shopPrint.pharmacy_name_ar}` : '')}
                </div>
                <div className="text-slate-500 mt-0.5">{pick(sale.branch_name_en, sale.branch_name_ar)}</div>
                {/* The pharmacy's tax number and phone, printed only when the settings hold them: a slip without a
                    tax number is a slip, not a slip with an empty "Tax No.:" line. No address here - the stored
                    address is the branch's, not the pharmacy's. */}
                {(shopPrint.tax_number || shopPrint.phone) && (
                  <div className="flex flex-wrap items-center justify-center gap-x-3 text-[11px] text-slate-500 mt-0.5">
                    {shopPrint.tax_number ? (
                      <span>{L('الرقم الضريبي', 'Tax No.')}: <span dir="ltr">{shopPrint.tax_number}</span></span>
                    ) : null}
                    {shopPrint.phone ? (
                      <span>{L('تليفون', 'Phone')}: <span dir="ltr">{shopPrint.phone}</span></span>
                    ) : null}
                  </div>
                )}
                <div className="font-mono font-bold text-teal-700 mt-1">{sale.invoice_number}</div>
                <div className="text-[11px] text-slate-400">{formatDateLong(sale.created_at, lang)} {formatTime(sale.created_at, lang)}</div>
                {(reprint || ci > 0) && (
                  <div
                    className="mt-1.5 inline-block border-2 border-rose-400 text-rose-700 rounded px-2 py-0.5 font-extrabold text-[11px] tracking-widest"
                    data-testid="receipt-copy"
                  >
                    {L('نسخة', 'COPY')}
                    <span className="font-normal tracking-normal">
                      {' '}• {L('طُبعت', 'printed')} {formatDateLong(printedAt, lang)} {formatTime(printedAt, lang)}
                    </span>
                  </div>
                )}
              </div>
              {/* the e-invoice state is the pharmacist's, not the customer's: it is on the screen above the slip and
                  outside the printed area, so the customer's copy carries no warning about the shop's tax setup
                  (#2271). A slip that is not an e-receipt is still a sale receipt. */}
              <div className="text-center text-[11px] font-bold border-b border-dashed border-slate-300 pb-2" dir="auto">
                {sale.order_type === 'delivery'
                  ? `${L('نوع الطلب: توصيل', 'Order type: Delivery')}${
                      sale.driver_name ? ` • ${L('السائق', 'Driver')}: ${sale.driver_name}` : ''
                    }`
                  : L('نوع الطلب: استلام من الصيدلية', 'Order type: Pickup')}
              </div>
              {/* A line is printed when it has something to say. A walk-in sale has no code, no name, no phone and no
                  address, and four grey "N/A" lines on a paper handed to the customer say only that the slip was
                  built for someone else - the same rule the tax number and the phone above already follow (#2270). */}
              {(sale.customer_code || sale.customer_name || sale.customer_phone || sale.customer_address) && (
                <div className="space-y-0.5 text-[11px] border-b border-dashed border-slate-300 pb-2" dir="auto">
                  {sale.customer_code ? (
                    <div>
                      <b>{L('كود العميل', 'Customer code')}:</b> {sale.customer_code}
                    </div>
                  ) : null}
                  {sale.customer_name ? (
                    <div>
                      <b>{L('العميل', 'Customer')}:</b> {customerDisplayName(sale, lang)}
                    </div>
                  ) : null}
                  {sale.customer_phone ? (
                    <div>
                      <b>{L('التليفون', 'Phone')}:</b> <span dir="ltr">{sale.customer_phone}</span>
                    </div>
                  ) : null}
                  {sale.customer_address ? (
                    <div>
                      <b>{L('العنوان', 'Address')}:</b> {sale.customer_address}
                    </div>
                  ) : null}
                </div>
              )}
              <div className="space-y-1.5">
                {sale.items.map((it) => {
                  // A line sold by strip or tablet is stored as its tablets, so printing the stored basis handed the
                  // customer a slip for 12 tablets at 1.52 when they bought one strip at 18.25. The receipt prints what
                  // was rung: the sold unit, how many of it, and the strip's own price so the row multiplies out to its
                  // total. A line sold before the unit was recorded has no sold_unit and prints the tablet basis as before.
                  const soldUnit = (it.sold_unit || it.unit || 'box').toLowerCase();
                  const soldQty = it.sold_quantity ?? it.quantity;
                  const soldPrice = it.sold_unit_price ?? it.unit_price;
                  // the row is the line's gross: its stored amount plus the discount stored on it (#2098)
                  const lineGross = it.line_total + (it.discount_amount || 0);
                  const qtyText = formatNum(soldQty, lang, Number.isInteger(soldQty) ? 0 : 3);
                  const unitText =
                    soldUnit === 'tablet' ? (soldQty === 1 ? L('قرص', 'tablet') : L('قرص', 'tablets'))
                    : soldUnit === 'strip' ? (soldQty === 1 ? L('شريط', 'strip') : L('شريط', 'strips'))
                    : (soldQty === 1 ? L('علبة', 'box') : L('علبة', 'boxes'));
                  return (
                  <div key={it.id}>
                    <div className="flex justify-between gap-2">
                      <div className="min-w-0 font-semibold">{pick(it.medicine_name_en, it.medicine_name_ar)}</div>
                      <div className="whitespace-nowrap font-bold leading-[1.7]">
                        <span className="amount">{money(lineGross)}</span>
                      </div>
                    </div>
                    {/* the qty line and the batch line run the full slip width: kept inside the name column they were
                        squeezed to about 40mm, where "3 boxes × EGP 96.00" wrapped onto two lines and a long batch
                        number broke. A 13px .amount also needs the extra line height, or Chromium's print path clips
                        the top of the glyphs. The unit is named on every line, box included: "5 × 20.00" leaves the
                        customer unable to tell a box of 20 from a strip of 10, and the return voucher names all three. */}
                    <div className="text-[10px] leading-[1.7] text-slate-400">
                      {qtyText} {unitText}{' '}
                      {it.sold_unit === 'strip' && it.sold_quantity != null
                        ? `(${formatNum(it.quantity, lang)} ${L('قرص', 'tablets')}) `
                        : ''}
                      × <span className="amount">{unitPriceText(soldPrice, soldQty, lineGross)}</span>
                    </div>
                    <div className="text-[10px] leading-[1.7] text-slate-400">
                      {L('تشغيلة', 'Batch')}: <span dir="ltr" className="whitespace-nowrap">{it.batch_number}</span>
                    </div>
                  </div>
                  );
                })}
              </div>
              <div className="border-t border-dashed border-slate-300 pt-2.5 space-y-1">
                <div className="flex justify-between">
                  <span>{t('subtotal')}</span>
                  <span><span className="amount">{money(sale.subtotal)}</span></span>
                </div>
                {totalDiscount > 0 && (
                  <div className="flex justify-between text-emerald-700" data-testid="receipt-discount-line">
                    <span>{t('discount')}</span>
                    {/* the discount reads as an accounting deduction, not as a minus glued to the currency: "-EGP
                        36.45" looked like a currency symbol with a dash in front of it */}
                    <span className="whitespace-nowrap">(<span className="amount">{money(totalDiscount)}</span>)</span>
                  </div>
                )}
                {/* The tax the bill was charged, printed where the arithmetic reads top to bottom: subtotal, then
                    the tax, then the total. Without it a taxable bill jumps from 22.80 to 25.99 on a tax document
                    with the jump unexplained (#2269). The rate prints only when the sale carries one: reading today's
                    settings on a reprint of an older invoice would print a rate that sale was never charged (#2245). */}
                {sale.tax_amount > 0 && (
                  <div className="flex justify-between" data-testid="receipt-tax-line">
                    <span>
                      {L('الضريبة', 'Tax')}
                      {typeof sale.tax_rate === 'number' && sale.tax_rate > 0
                        ? ` (${formatPct(sale.tax_rate, lang)})`
                        : ''}
                    </span>
                    <span><span className="amount">{money(sale.tax_amount)}</span></span>
                  </div>
                )}
                {/* the one line the customer looks for: label and amount on one line at 80mm, so it is the row that
                    gives up a size, not the row that wraps */}
                <div className="flex justify-between gap-2 text-[13px] font-extrabold pt-1">
                  <span className="whitespace-nowrap">{t('total')}</span>
                  <span className="whitespace-nowrap"><span className="amount">{money(sale.total_amount)}</span></span>
                </div>
                {sale.insurance && (
                  <>
                    <div className="flex justify-between text-sky-800">
                      <span>{L('تغطية', 'Covered by')} {L(sale.insurance.company_name_ar || sale.insurance.company_name_en, sale.insurance.company_name_en)} (<bdi dir="ltr">{formatPct(sale.insurance.coverage_pct, lang)}</bdi>)</span>
                      <span><span className="amount">{money(sale.insurance.company_share)}</span></span>
                    </div>
                    <div className="flex justify-between font-bold">
                      <span>{L('على العميل', 'Customer pays')}</span>
                      <span><span className="amount">{money(sale.insurance.customer_share)}</span></span>
                    </div>
                  </>
                )}
                {(refundRows || []).map((ret) => {
                  // the insurer's name in the paper's own language, the same choice the PDF makes
                  const insurer = lang === 'ar'
                    ? String(sale.insurance?.company_name_ar || sale.insurance?.company_name_en || '')
                    : String(sale.insurance?.company_name_en || sale.insurance?.company_name_ar || '');
                  const { parts, undistributed, refundTotal } = refundParts(ret, insurer, lang === 'ar');
                  const text = parts
                    .map((p) => `${money(p.amount)} ${p.label}`)
                    .join(lang === 'ar' ? '، ' : ', ');
                  const gap = undistributed && refundTotal !== null
                    ? (lang === 'ar' ? ` (جزء من ${money(refundTotal)} مش موزّع)` : ` (part of ${money(refundTotal)} not distributed)`)
                    : '';
                  // the day it came back: the PDF's line carries it, so the slip must not be the paper that omits it
                  const when = ret.created_at
                    ? ` · ${formatDateLong(ret.created_at, lang)} ${formatTime(ret.created_at, lang)}`
                    : '';
                  return (
                    <div key={`refund-${ret.id}`} className="flex justify-between gap-2 text-[11px] font-bold text-rose-700" data-testid="receipt-refund">
                      <span className="whitespace-nowrap">{L('مرتجع', 'Refunded')}</span>
                      <span className="text-end">{text}{gap}{when}</span>
                    </div>
                  );
                })}
                {(sale.wallet_fee || 0) > 0 && (
                  <div className="flex justify-between text-amber-700">
                    <span>{L('رسوم المحفظة', 'Wallet fee')}</span>
                    <span>+<span className="amount">{money(sale.wallet_fee)}</span></span>
                  </div>
                )}
                <div className="flex justify-between text-slate-500">
                  <span>
                    {L('المدفوع', 'Paid')} ({payLabel})
                  </span>
                  <span><span className="amount">{money(sale.amount_paid)}</span></span>
                </div>
                {/* A credit sale leaves part of the bill on the customer's account. Without this line the slip shows
                    the total and what he handed over, and leaves him to subtract: the customer who paid ten pounds
                    reads a receipt with no trace of what he still owes. */}
                {sale.payment_method === 'credit' && !sale.insurance &&
                  Number(sale.total_amount) - (Number(sale.amount_paid) - Number(sale.change_amount ?? 0)) > 0.004 && (
                    <div className="flex justify-between font-bold" data-testid="on-account">
                      <span>{L('على الحساب', 'On account')}</span>
                      <span>
                        <span className="amount">{money(Number(sale.total_amount) - (Number(sale.amount_paid) - Number(sale.change_amount ?? 0)))}</span>
                      </span>
                    </div>
                  )}
                {/* The customer's account, not just this invoice's share: a slip he keeps has to match his record,
                    or he cannot check the debt he is being asked to settle (#1473). */}
                {sale.customer_debt_balance != null && (
                  <>
                    {sale.customer_debt_before != null && (
                      <div className="flex justify-between text-slate-500" data-testid="balance-before">
                        <span>{L('الرصيد قبل الفاتورة', 'Balance before')}</span>
                        <span>{money(Number(sale.customer_debt_before))}</span>
                      </div>
                    )}
                    <div className="flex justify-between font-bold" data-testid="balance-after">
                      <span>{L('الرصيد بعد الفاتورة', 'Balance after')}</span>
                      <span>{money(Number(sale.customer_debt_balance))}</span>
                    </div>
                  </>
                )}
                {sale.cash_at_door && Number(sale.total_amount) - Number(sale.amount_paid) - Number(sale.delivery_collected ?? 0) > 0.004 && (
                  <div className="flex justify-between font-bold">
                    <span>{L('يُحصَّل عند الباب', 'To collect at the door')}</span>
                    <span><span className="amount">{money(Number(sale.total_amount) - Number(sale.amount_paid) - Number(sale.delivery_collected ?? 0))}</span></span>
                  </div>
                )}
                <div className="flex justify-between text-slate-500">
                  <span>{t('changeDue')}</span>
                  <span>{money(sale.change_amount)}</span>
                </div>
              </div>
              {(qrSlot || etaUuid) && (
                <div className="pt-2 border-t border-dashed border-slate-200 flex flex-col items-center gap-1">
                  {/* The UUID is the reference an inspector and the pharmacy both use to find this sale at ETA, so
                      it prints as soon as the receipt has one - a QR alone is not something anyone can type in. */}
                  {etaUuid ? (
                    <div className="text-center" data-testid="eta-uuid" dir="ltr">
                      <div className="text-[9px] font-semibold text-slate-500">
                        {L('رقم الإيصال الإلكتروني', 'E-invoice UUID')}
                      </div>
                      {/* split where it is meant to be split (36 + 28), not wherever the 80mm line happens to end:
                          the same two lines on every printer, and the reader can read the number out in halves */}
                      <div className="text-[8.5px] font-mono text-slate-600 break-all">
                        {etaUuid.length > 36 ? `${etaUuid.slice(0, 36)} ${etaUuid.slice(36)}` : etaUuid}
                      </div>
                    </div>
                  ) : null}
                  {qrSlot}
                </div>
              )}
              <div className="text-center text-[10px] text-slate-400 pt-2 border-t border-dashed border-slate-200">
                {L(
                  'نتمنى لكم دوام الصحة والعافية!',
                  'Wishing you good health! Keep medicines out of reach of children.'
                )}
              </div>
            </div>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2 mt-4">
          <label className="flex items-center gap-1.5 text-xs font-semibold text-slate-600 shrink-0">
            {L('عدد النسخ', 'Copies')}
            <input
              type="text"
              inputMode="numeric"
              dir="ltr"
              value={copies}
              onFocus={(e) => e.target.select()}
              onChange={(e) => {
                // text so an Arabic keyboard works (٣); keep it a whole number 1-10
                const raw = digitsToAscii(e.target.value).replace(/[^0-9]/g, '');
                if (raw !== '') setCopies(Math.min(10, Math.max(1, Math.floor(Number(raw) || 1))));
              }}
              className="w-14 text-center py-1.5 rounded-lg border border-slate-300 font-bold"
            />
          </label>
          <button
            type="button"
            ref={printRef}
            onClick={triggerPrint}
            title={L('طباعة (Enter)', 'Print (Enter)')}
            className="flex-1 py-2.5 rounded-xl bg-teal-700 text-white text-xs font-bold flex items-center justify-center gap-1.5 cursor-pointer"
          >
            <Printer className="w-4 h-4" />
            {t('print')}
          </button>
          <button
            type="button"
            data-testid="receipt-download-pdf"
            onClick={() => {
              // the document, not the slip: the server builds the receipt as a PDF, so the customer gets a page they
              // can keep or send, and nothing about the thermal path changes
              if (!sale?.id) return;
              apiDownload(`/api/sales/${sale.id}/receipt/pdf?lang=${lang}`, `${sale.invoice_number || 'receipt'}.pdf`)
                .catch((e: any) => notify(e?.message || L('التحميل فشل. حاول تاني.', 'The download failed. Try again.'), 'error' as any));
            }}
            className="flex-1 py-2.5 rounded-xl border border-slate-200 text-slate-700 text-xs font-bold flex items-center justify-center gap-1.5 cursor-pointer"
          >
            <FileDown className="w-4 h-4" />
            {t('exportPdf')}
          </button>
          {desktop && (
            <button
              type="button"
              onClick={handleOpenDrawer}
              disabled={openingDrawer}
              className="px-3 py-2.5 rounded-xl border border-slate-200 hover:bg-slate-50 text-slate-700 text-xs font-bold flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-60"
            >
              <Banknote className="w-4 h-4 text-emerald-700" />
              {L('فتح الدرج', 'Open Drawer')}
            </button>
          )}
          {extraActions}
        </div>
      </div>
    </div>
  );
};

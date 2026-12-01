/**
 * Sale receipts and shelf labels composed on the ESC/POS builder, for 80mm and 58mm
 * thermal paper, Arabic-first RTL.
 *
 * Layout rules for Arabic receipts on single-byte code pages (Windows-1256 here):
 * the printer prints characters in byte order and right-alignment is a printer mode,
 * so an Arabic line is sent in logical order with `align('right')`; amounts and other
 * numbers stay ASCII and sit at the left edge, where an RTL reader finds them after
 * the label. Two-column rows therefore put the amount on the left and the Arabic
 * label on the right.
 *
 * Every line is wrapped to the paper's column count so a long product name can never
 * wrap mid-word into the printer's own (firmware-dependent, often wrong) wrapping.
 * Callers pass money and counts pre-formatted; the layout does no number formatting.
 */

import { EscPosBuilder, PaperWidthMm, columnsFor } from './escpos';

const ARABIC_RE = /[؀-ۿ]/;

export function isArabic(text: string): boolean {
  return ARABIC_RE.test(text ?? '');
}

/** Word-wrap to `width` columns, preferring spaces; a single long word is hard-cut. */
export function wrapLine(text: string, width: number): string[] {
  const words = String(text ?? '').split(/\s+/).filter(Boolean);
  const out: string[] = [];
  let current = '';
  for (const word of words) {
    if (word.length > width) {
      if (current) out.push(current);
      for (let i = 0; i < word.length; i += width) out.push(word.slice(i, i + width));
      current = '';
      continue;
    }
    const next = current ? `${current} ${word}` : word;
    if (next.length > width) {
      out.push(current);
      current = word;
    } else {
      current = next;
    }
  }
  if (current) out.push(current);
  return out.length ? out : [''];
}

/** Text line, right-aligned when it contains Arabic, otherwise left. */
function rtlLine(builder: EscPosBuilder, text: string, width: number): void {
  const arabic = isArabic(text);
  builder.align(arabic ? 'right' : 'left');
  for (const part of wrapLine(text, width)) builder.line(part);
}

/** Amount at the left edge, Arabic label at the right edge: how RTL receipts read. */
function rtlColumns(builder: EscPosBuilder, label: string, amount: string, width: number): void {
  builder.align('left');
  const labelParts = wrapLine(label, Math.max(4, width - amount.length - 1));
  labelParts.forEach((part, index) => {
    const gap = Math.max(1, width - part.length - (index === 0 ? amount.length : 0));
    builder.line(index === 0 ? `${amount}${' '.repeat(gap)}${part}` : `${' '.repeat(width - part.length)}${part}`);
  });
}

export interface ReceiptItem {
  name: string;
  /** Pre-formatted quantity, e.g. "2". */
  qty: string;
  /** Pre-formatted unit price, e.g. "36.50". */
  unitPrice: string;
  /** Pre-formatted line total. */
  amount: string;
}

export interface ReceiptData {
  storeNameAr: string;
  storeNameEn?: string;
  branchLine?: string;
  phone?: string;
  invoiceNumber: string;
  /** Pre-formatted date/time, e.g. "2026-12-01 14:35". */
  dateTime: string;
  cashier?: string;
  items: ReceiptItem[];
  subtotal?: string;
  discount?: string;
  tax?: string;
  total: string;
  paid?: string;
  change?: string;
  /** Printed instead of the default thanks line. */
  footerNote?: string;
  /** E-receipt / ETA verification payload; printed as a QR code when present. */
  qrPayload?: string;
  /** Kick the cash drawer (pin 0) before the cut. Default true. */
  openDrawer?: boolean;
}

const T = {
  invoice: ['رقم الفاتورة', 'Invoice'],
  date: ['التاريخ', 'Date'],
  cashier: ['الكاشير', 'Cashier'],
  phone: ['تليفون', 'Phone'],
  subtotal: ['الإجمالي قبل الخصم', 'Subtotal'],
  discount: ['الخصم', 'Discount'],
  tax: ['الضريبة', 'Tax'],
  total: ['الإجمالي', 'TOTAL'],
  paid: ['المدفوع', 'Paid'],
  change: ['الباقي', 'Change'],
  thanks: ['شكرًا لتسوقكم معنا', 'Thank you for shopping with us'],
} as const;

/** A full sale receipt. The same data renders on 80mm (48 columns) and 58mm (32 columns). */
export function buildSaleReceipt(data: ReceiptData, options: { paperWidthMm?: PaperWidthMm } = {}): Buffer {
  const paperWidthMm: PaperWidthMm = options.paperWidthMm === 58 ? 58 : 80;
  const width = columnsFor(paperWidthMm);
  const b = new EscPosBuilder({ paperWidthMm });

  b.initialise().selectCodePage();

  // header: store identity, centered, Arabic name double-sized
  b.align('center');
  b.style({ width: 2, height: 2 }).line(data.storeNameAr).style({ width: 1, height: 1 });
  if (data.storeNameEn) b.line(data.storeNameEn);
  if (data.branchLine) b.line(data.branchLine);
  if (data.phone) b.line(`${T.phone[0]}: ${data.phone}`);
  b.rule('=');

  // invoice meta, Arabic labels on the right
  b.align('right');
  b.line(`${T.invoice[0]}: ${data.invoiceNumber}`);
  b.line(`${T.date[0]}: ${data.dateTime}`);
  if (data.cashier) b.line(`${T.cashier[0]}: ${data.cashier}`);
  b.rule();

  // items: name right-aligned on its own line, then qty × price / amount
  for (const item of data.items) {
    rtlLine(b, item.name, width);
    rtlColumns(b, `${item.qty} × ${item.unitPrice}`, item.amount, width);
  }
  b.rule();

  // totals
  if (data.subtotal !== undefined) rtlColumns(b, T.subtotal[0], data.subtotal, width);
  if (data.discount !== undefined) rtlColumns(b, T.discount[0], data.discount, width);
  if (data.tax !== undefined) rtlColumns(b, T.tax[0], data.tax, width);
  b.bold(true);
  rtlColumns(b, T.total[0], data.total, width);
  b.bold(false);
  if (data.paid !== undefined) rtlColumns(b, T.paid[0], data.paid, width);
  if (data.change !== undefined) rtlColumns(b, T.change[0], data.change, width);
  b.rule('=');

  // footer
  b.align('center');
  for (const part of wrapLine(data.footerNote ?? T.thanks[0], width)) b.line(part);
  if (data.qrPayload) {
    b.feed(1);
    b.qrCode(data.qrPayload, { moduleSize: paperWidthMm === 58 ? 4 : 6 });
  }
  b.feed(2);
  if (data.openDrawer !== false) b.cashDrawerKick(0);
  b.cut('partial');
  return b.build();
}

export interface ShelfLabelData {
  nameAr: string;
  nameEn?: string;
  /** Pre-formatted price, e.g. "42.50 ج.م". */
  price: string;
  /** CODE128 content; printed with the digits below. */
  barcode: string;
  /** Pre-formatted expiry, e.g. "EXP 2027-05". */
  expiry?: string;
  /** e.g. "شريط 10 أقراص" or pack size. */
  packInfo?: string;
}

/** A shelf/product label for a thermal printer. Same composition on 58mm and 80mm. */
export function buildShelfLabel(data: ShelfLabelData, options: { paperWidthMm?: PaperWidthMm } = {}): Buffer {
  const paperWidthMm: PaperWidthMm = options.paperWidthMm === 58 ? 58 : 80;
  const width = columnsFor(paperWidthMm);
  const b = new EscPosBuilder({ paperWidthMm });

  b.initialise().selectCodePage();
  b.bold(true);
  rtlLine(b, data.nameAr, width);
  b.bold(false);
  if (data.nameEn) {
    b.align('left');
    for (const part of wrapLine(data.nameEn, width)) b.line(part);
  }
  if (data.packInfo) rtlLine(b, data.packInfo, width);
  b.align('center');
  b.style({ width: 2, height: 2 }).line(data.price).style({ width: 1, height: 1 });
  b.barcode('CODE128', data.barcode, { heightDots: 60, widthDots: 2, hri: 'below' });
  if (data.expiry) b.align('center').line(data.expiry);
  b.feed(1).cut('partial', 2);
  return b.build();
}

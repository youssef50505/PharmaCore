import { describe, expect, it } from 'vitest';
import { columnsFor } from '../src/hardware/escpos';
import { emulateEscPos, emulatedText, validateEscPos } from '../src/hardware/escposEmulator';
import { buildSaleReceipt, buildShelfLabel, isArabic, wrapLine, ReceiptData } from '../src/hardware/receiptLayout';

const RECEIPT: ReceiptData = {
  storeNameAr: 'صيدلية الشفاء',
  storeNameEn: 'El Shifa Pharmacy',
  branchLine: 'فرع الإسماعيلية - شارع شبين',
  phone: '01234567890',
  invoiceNumber: 'INV-2026-0041',
  dateTime: '2026-12-01 14:35',
  cashier: 'أحمد',
  items: [
    { name: 'بانادول إكسترا 24 قرص', qty: '2', unitPrice: '36.50', amount: '73.00' },
    { name: 'Amoxicillin 500mg capsules - a name long enough to wrap on any paper width', qty: '1', unitPrice: '85.00', amount: '85.00' },
    { name: 'فيتامين سي 1000 مجم فوار', qty: '3', unitPrice: '42.00', amount: '126.00' },
  ],
  subtotal: '284.00',
  discount: '14.00',
  total: '270.00',
  paid: '300.00',
  change: '30.00',
  qrPayload: 'https://example.test/receipt/INV-2026-0041',
};

const LABEL = {
  nameAr: 'بانادول إكسترا 24 قرص',
  nameEn: 'Panadol Extra 24 tablets',
  price: '36.50 ج.م',
  barcode: '6221001234567',
  expiry: 'EXP 2027-05',
  packInfo: 'علبة 2 شريط',
};

describe('receipt/label RTL layouts', () => {
  it('detects Arabic and wraps without splitting short words', () => {
    expect(isArabic('بانادول')).toBe(true);
    expect(isArabic('Panadol')).toBe(false);
    expect(wrapLine('one two three four', 7)).toEqual(['one two', 'three', 'four']);
    expect(wrapLine('supercalifragilistic', 8)).toEqual(['supercal', 'ifragili', 'stic']);
    expect(wrapLine('', 10)).toEqual(['']);
  });

  for (const paperWidthMm of [80, 58] as const) {
    const width = columnsFor(paperWidthMm);

    it(`sale receipt ${paperWidthMm}mm: valid, fits the paper, RTL structure`, () => {
      const bytes = buildSaleReceipt(RECEIPT, { paperWidthMm });
      const em = emulateEscPos(bytes);
      expect(validateEscPos(em, { paperWidthMm })).toEqual([]);

      const text = emulatedText(em).join('\n');
      // every printed line fits the paper: the layout wraps, the printer never has to
      for (const line of em.lines) expect(line.text.length).toBeLessThanOrEqual(width);
      // content survived the round trip through Windows-1256
      expect(text).toContain('صيدلية الشفاء');
      expect(text).toContain('INV-2026-0041');
      expect(text).toContain('بانادول إكسترا 24 قرص');
      expect(text).toContain('270.00');
      // Arabic lines are right-aligned, the store name is centered and double-sized
      const storeLine = em.lines.find((l) => l.text.includes('صيدلية الشفاء'));
      expect(storeLine?.align).toBe('center');
      expect(storeLine?.scaleX).toBe(2);
      const itemLine = em.lines.find((l) => l.text === 'بانادول إكسترا 24 قرص');
      expect(itemLine?.align).toBe('right');
      // totals: amount at the left edge, Arabic label at the right edge of the same line
      const totalLine = em.lines.find((l) => l.text.endsWith('الإجمالي'));
      expect(totalLine?.text.startsWith('270.00')).toBe(true);
      expect(totalLine?.text.endsWith('الإجمالي')).toBe(true);
      // long English name wraps inside the width instead of overflowing
      // the full name appears across wrapped lines, in order, and no piece overflows
      const words = 'Amoxicillin 500mg capsules - a name long enough to wrap on any paper width'.split(' ');
      const printed = em.lines.map((l) => l.text);
      let cursor = -1;
      for (const word of words) {
        const at = printed.findIndex((line, i) => i >= cursor && line.includes(word));
        expect(at).toBeGreaterThanOrEqual(0);
        cursor = at;
      }
      // hardware acts: QR printed, drawer kicked, paper cut
      expect(em.qrCodes.map((q) => q.data)).toEqual(['https://example.test/receipt/INV-2026-0041']);
      expect(em.drawerKicks.length).toBe(1);
      expect(em.cuts.length).toBe(1);
    });

    it(`shelf label ${paperWidthMm}mm: valid, price prominent, barcode with digits below`, () => {
      const bytes = buildShelfLabel(LABEL, { paperWidthMm });
      const em = emulateEscPos(bytes);
      expect(validateEscPos(em, { paperWidthMm })).toEqual([]);
      for (const line of em.lines) expect(line.text.length).toBeLessThanOrEqual(width);

      const nameLine = em.lines.find((l) => l.text.includes('بانادول إكسترا'));
      expect(nameLine?.align).toBe('right');
      expect(nameLine?.bold).toBe(true);
      const priceLine = em.lines.find((l) => l.text.includes('36.50'));
      expect(priceLine?.scaleX).toBe(2);
      expect(priceLine?.align).toBe('center');
      expect(em.barcodes.length).toBe(1);
      expect(em.barcodes[0].data).toBe('6221001234567');
      expect(em.barcodes[0].hri).toBe('below');
      expect(emulatedText(em).join('\n')).toContain('EXP 2027-05');
      expect(em.cuts.length).toBe(1);
    });
  }

  it('58mm receipt has no line wider than 32 columns and keeps every item', () => {
    const em = emulateEscPos(buildSaleReceipt(RECEIPT, { paperWidthMm: 58 }));
    for (const line of em.lines) expect(line.text.length).toBeLessThanOrEqual(32);
    expect(emulatedText(em).join('\n')).toContain('فيتامين سي 1000 مجم فوار');
  });

  it('receipt without drawer or QR skips both', () => {
    const em = emulateEscPos(buildSaleReceipt({ ...RECEIPT, qrPayload: undefined, openDrawer: false }, { paperWidthMm: 80 }));
    expect(em.qrCodes.length).toBe(0);
    expect(em.drawerKicks.length).toBe(0);
  });
});

describe('emulator print positions', () => {
  it('barcode and QR record the line count before them, so renderers can interleave', () => {
    const label = emulateEscPos(buildShelfLabel(LABEL, { paperWidthMm: 58 }));
    const expiryIdx = label.lines.findIndex((l) => l.text.includes('EXP 2027-05'));
    expect(label.barcodes[0].afterLine).toBe(expiryIdx); // barcode prints right before the expiry line
    const receipt = emulateEscPos(buildSaleReceipt(RECEIPT, { paperWidthMm: 80 }));
    expect(receipt.qrCodes[0].afterLine).toBeGreaterThan(0);
    expect(receipt.qrCodes[0].afterLine).toBeLessThanOrEqual(receipt.lines.length);
  });
});

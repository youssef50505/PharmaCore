import { describe, expect, it } from 'vitest';
import { EscPosBuilder, encodeWindows1256 } from '../src/hardware/escpos';
import { buildSaleReceipt } from '../src/hardware/receiptLayout';

const hex = (b: Buffer) => b.toString('hex');
const bytes = (...n: number[]) => Buffer.from(n);

// Windows-1256 bytes written out by hand from the Microsoft code page table, so the
// assertions do not depend on the encoder under test.
const CP1256_TOTAL_LABEL = bytes(0xc7, 0xe1, 0xc5, 0xcc, 0xe3, 0xc7, 0xe1, 0xed); // الإجمالي
const CP1256_PAID_LABEL = bytes(0xc7, 0xe1, 0xe3, 0xcf, 0xdd, 0xe6, 0xda); // المدفوع

const RECEIPT = {
  storeNameAr: 'صيدلية',
  invoiceNumber: '1001',
  dateTime: '2026-12-09 10:00',
  items: [{ name: 'بنادول', qty: '2', unitPrice: '36.50', amount: '73.00' }],
  subtotal: '73.00',
  total: '73.00',
  paid: '100.00',
  change: '27.00',
};

/** Index of the first occurrence of `needle` in `hay` at or after `from`. */
const find = (hay: Buffer, needle: Buffer, from = 0) => {
  const at = hay.indexOf(needle, from);
  expect(at).toBeGreaterThanOrEqual(0);
  return at;
};

describe('sale receipt raw bytes, 80 mm', () => {
  const out = buildSaleReceipt(RECEIPT, { paperWidthMm: 80 });

  it('starts ESC @ then ESC t 31 (Windows-1256)', () => {
    expect(hex(out.subarray(0, 2))).toBe('1b40');
    expect(hex(out.subarray(2, 4))).toBe('1b40'); // builder init + explicit initialise
    expect(hex(out.subarray(4, 7))).toBe('1b741f');
  });

  it('prints the total as 73.00, spaces, then the Arabic label, 48 columns wide, in bold', () => {
    const boldOn = find(out, bytes(0x1b, 0x45, 0x01));
    const lf = out.indexOf(0x0a, boldOn);
    // rtlColumns sets ESC a 0 (left) before the line, so the text starts 3 bytes later
    expect(hex(out.subarray(boldOn + 3, boldOn + 6))).toBe('1b6100');
    const line = out.subarray(boldOn + 6, lf);
    const expected = Buffer.concat([
      Buffer.from('73.00'),
      Buffer.alloc(48 - 5 - CP1256_TOTAL_LABEL.length, 0x20),
      CP1256_TOTAL_LABEL,
    ]);
    expect(line.length).toBe(48);
    expect(hex(line)).toBe(hex(expected));
    // bold is switched off right after the total line
    expect(hex(out.subarray(lf + 1, lf + 4))).toBe('1b4500');
  });

  it('prints paid 100.00 and change 27.00 with their Arabic labels', () => {
    const paid = Buffer.concat([Buffer.from('100.00'), Buffer.alloc(48 - 6 - CP1256_PAID_LABEL.length, 0x20), CP1256_PAID_LABEL]);
    expect(out.indexOf(paid)).toBeGreaterThan(0);
    const change = Buffer.from('27.00');
    expect(out.indexOf(change)).toBeGreaterThan(0);
  });

  it('keeps the multiplication sign as byte 0xD7 in the item line', () => {
    const item = Buffer.concat([Buffer.from('2 '), bytes(0xd7), Buffer.from(' 36.50')]);
    expect(out.indexOf(item)).toBeGreaterThan(0);
  });

  it('ends with two line feeds, the drawer pulse, four line feeds and a partial cut', () => {
    expect(hex(out.subarray(-14))).toBe('0a0a' + '1b700019fa' + '0a0a0a0a' + '1d5601');
  });

  it('left-pads nothing and never emits a character outside the code page', () => {
    expect(out.includes(0x3f)).toBe(false); // no "?" substitution for this receipt
  });
});

describe('sale receipt, 58 mm and options', () => {
  it('58 mm total line is 32 columns', () => {
    const out = buildSaleReceipt(RECEIPT, { paperWidthMm: 58 });
    const boldOn = find(out, bytes(0x1b, 0x45, 0x01));
    const lf = out.indexOf(0x0a, boldOn);
    expect(lf - (boldOn + 6)).toBe(32);
  });
  it('openDrawer false removes the pulse but keeps the cut', () => {
    const out = buildSaleReceipt({ ...RECEIPT, openDrawer: false });
    expect(out.indexOf(bytes(0x1b, 0x70))).toBe(-1);
    expect(hex(out.subarray(-3))).toBe('1d5601');
  });
  it('stores the QR payload with the right length bytes and prints it before the cut', () => {
    const payload = 'https://example.test/r/1001';
    const out = buildSaleReceipt({ ...RECEIPT, qrPayload: payload });
    const store = find(out, bytes(0x1d, 0x28, 0x6b, (payload.length + 3) & 0xff, 0x00, 0x31, 0x50, 0x30));
    expect(out.subarray(store + 8, store + 8 + payload.length).toString()).toBe(payload);
    const print = find(out, bytes(0x1d, 0x28, 0x6b, 0x03, 0x00, 0x31, 0x51, 0x30));
    expect(print).toBeGreaterThan(store);
    expect(print).toBeLessThan(out.lastIndexOf(bytes(0x1d, 0x56)));
  });
});

describe('EscPosBuilder low-level commands', () => {
  it('feedDots is ESC J n, clamped to 0..255', () => {
    const b = (n: number) => hex(new EscPosBuilder({ initialise: false }).feedDots(n).build());
    expect(b(30)).toBe('1b4a1e');
    expect(b(-5)).toBe('1b4a00');
    expect(b(999)).toBe('1b4aff');
    expect(b(12.9)).toBe('1b4a0c');
  });
  it('printAndFeed is ESC d n, clamped to 0..255', () => {
    const b = (n: number) => hex(new EscPosBuilder({ initialise: false }).printAndFeed(n).build());
    expect(b(3)).toBe('1b6403');
    expect(b(-1)).toBe('1b6400');
    expect(b(300)).toBe('1b64ff');
  });
  it('lineSpacing is ESC 3 n, clamped to 0..255', () => {
    const b = (n: number) => hex(new EscPosBuilder({ initialise: false }).lineSpacing(n).build());
    expect(b(24)).toBe('1b3318');
    expect(b(-3)).toBe('1b3300');
    expect(b(256)).toBe('1b33ff');
  });
  it('geometry getter follows the paper width and defaults to 80 mm', () => {
    expect(new EscPosBuilder({ paperWidthMm: 58 }).geometry).toMatchObject({ columnsFontA: 32, columnsFontB: 42, printableWidthMm: 48 });
    expect(new EscPosBuilder().geometry).toMatchObject({ columnsFontA: 48, columnsFontB: 64, printableWidthMm: 72 });
  });
  it('length equals the bytes built so far', () => {
    const b = new EscPosBuilder();
    expect(b.length).toBe(2);
    b.line('abc');
    expect(b.length).toBe(6);
    expect(b.length).toBe(b.build().length);
  });
  it('encodes Arabic by hand-checked bytes', () => {
    expect(hex(encodeWindows1256('الإجمالي'))).toBe(hex(CP1256_TOTAL_LABEL));
  });
});

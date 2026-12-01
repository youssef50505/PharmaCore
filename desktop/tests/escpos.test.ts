import { describe, expect, it } from 'vitest';
import {
  CODE_PAGE_WPC1256,
  EscPosBuilder,
  columnsFor,
  decodeWindows1256,
  encodeWindows1256,
  geometryFor,
  unmappableCharacters,
} from '../src/hardware/escpos';
import { emulateEscPos, emulatedText, validateEscPos } from '../src/hardware/escposEmulator';

describe('ESC/POS printer abstraction (builder + emulator)', () => {
  it('starts every stream with ESC @ and selects the Arabic code page', () => {
    const bytes = new EscPosBuilder({ paperWidthMm: 80 })
      .selectCodePage(CODE_PAGE_WPC1256)
      .line('PharmaCore')
      .build();

    const em = emulateEscPos(bytes);
    expect(em.initialised).toBe(true);
    expect(em.codePage).toBe(CODE_PAGE_WPC1256);
    expect(emulatedText(em)).toEqual(['PharmaCore']);
    expect(em.unknown).toEqual([]);
  });

  it('round-trips Arabic and English receipt text through Windows-1256', () => {
    const line = 'صيدلية النور - PharmaCore 235.00 EGP';
    const encoded = encodeWindows1256(line);
    expect(decodeWindows1256(encoded)).toBe(line);

    const em = emulateEscPos(new EscPosBuilder().line(line).build());
    expect(emulatedText(em)).toEqual([line]);
  });

  it('keeps per-line alignment, bold, underline, font and size attributes', () => {
    const bytes = new EscPosBuilder({ paperWidthMm: 80 })
      .align('center')
      .bold(true)
      .style({ width: 2, height: 2 })
      .line('PharmaCore ERP')
      .bold(false)
      .style({ width: 1, height: 1 })
      .align('left')
      .underline(1)
      .line('فاتورة / Invoice')
      .underline(0)
      .align('right')
      .style({ font: 'B' })
      .line('12.50')
      .build();

    const em = emulateEscPos(bytes);
    expect(em.lines).toHaveLength(3);

    expect(em.lines[0]).toMatchObject({
      text: 'PharmaCore ERP',
      align: 'center',
      bold: true,
      underline: 0,
      scaleX: 2,
      scaleY: 2,
    });
    expect(em.lines[1]).toMatchObject({
      text: 'فاتورة / Invoice',
      align: 'left',
      bold: false,
      underline: 1,
      scaleX: 1,
      scaleY: 1,
    });
    expect(em.lines[2]).toMatchObject({ text: '12.50', align: 'right', font: 'B' });
  });

  it('pads two-column rows and rules to the exact printable column count of each paper width', () => {
    const wide = emulateEscPos(
      new EscPosBuilder({ paperWidthMm: 80 }).columns('Total', '235.00').rule().build()
    );
    expect(wide.lines[0].text).toHaveLength(geometryFor(80).columnsFontA);
    expect(wide.lines[0].text.startsWith('Total')).toBe(true);
    expect(wide.lines[0].text.endsWith('235.00')).toBe(true);
    expect(wide.lines[1].text).toBe('-'.repeat(geometryFor(80).columnsFontA));

    const narrow = emulateEscPos(
      new EscPosBuilder({ paperWidthMm: 58 }).columns('Total', '235.00').rule().build()
    );
    expect(narrow.lines[0].text).toHaveLength(geometryFor(58).columnsFontA);
    expect(columnsFor(58)).toBe(32);
    expect(columnsFor(80, 'B')).toBe(64);
    expect(columnsFor(80, 'A', 2)).toBe(24);
  });

  it('encodes a QR code payload with module size and error-correction level', () => {
    const bytes = new EscPosBuilder({ paperWidthMm: 80 })
      .align('center')
      .qrCode('https://pharmacore.eg/r/1001', { moduleSize: 5, errorCorrection: 'Q' })
      .build();

    const em = emulateEscPos(bytes);
    expect(em.qrCodes).toHaveLength(1);
    expect(em.qrCodes[0]).toEqual({
      data: 'https://pharmacore.eg/r/1001',
      moduleSize: 5,
      errorCorrection: 'Q',
      printed: true,
      afterLine: 0,
    });
    expect(em.warnings).toEqual([]);
  });

  it('warns when QR data is stored but the print command never arrives', () => {
    // GS ( k 31 50 30 with data, deliberately without the 31 51 print block.
    const payload = Buffer.from('ABC', 'utf-8');
    const length = payload.length + 3;
    const bytes = Buffer.concat([
      Buffer.from([0x1b, 0x40]),
      Buffer.from([0x1d, 0x28, 0x6b, length & 0xff, (length >> 8) & 0xff, 0x31, 0x50, 0x30]),
      payload,
    ]);

    const em = emulateEscPos(bytes);
    expect(em.qrCodes).toEqual([]);
    expect(em.warnings.join(' ')).toContain('never printed');
  });

  it('encodes EAN13 and CODE128 barcodes with their geometry', () => {
    const em = emulateEscPos(
      new EscPosBuilder({ paperWidthMm: 80 })
        .barcode('EAN13', '6221034030019', { heightDots: 60, widthDots: 2 })
        .barcode('CODE128', '1001-2026', { heightDots: 90, widthDots: 3 })
        .build()
    );

    expect(em.barcodes).toHaveLength(2);
    expect(em.barcodes[0]).toMatchObject({ symbology: 'EAN13', data: '6221034030019', heightDots: 60, widthDots: 2 });
    expect(em.barcodes[1]).toMatchObject({ symbology: 'CODE128', data: '1001-2026', heightDots: 90, widthDots: 3 });
  });

  it('feeds clearance lines before cutting and records where the cutter fired', () => {
    const em = emulateEscPos(
      new EscPosBuilder({ paperWidthMm: 80 }).line('A').line('B').cut('partial', 3).build()
    );

    expect(emulatedText(em)).toEqual(['A', 'B', '', '', '']);
    expect(em.cuts).toEqual([{ mode: 'partial', afterLine: 5 }]);
  });

  it('sends the standard cash drawer pulse and decodes both pins', () => {
    const bytes = new EscPosBuilder({ paperWidthMm: 80 }).cashDrawerKick(1, 0x19, 0xfa).build();
    expect(Array.from(bytes.subarray(-5))).toEqual([0x1b, 0x70, 0x01, 0x19, 0xfa]);

    const em = emulateEscPos(bytes);
    expect(em.drawerKicks).toEqual([{ pin: 1, onTime: 25, offTime: 250 }]);
  });

  it('carries raster image dimensions and rejects short bitmaps', () => {
    const widthDots = 16;
    const heightDots = 2;
    const data = Buffer.alloc(4, 0xff);
    const em = emulateEscPos(
      new EscPosBuilder({ paperWidthMm: 80 }).rasterImage(widthDots, heightDots, data).build()
    );
    expect(em.rasterImages).toEqual([{ widthDots: 16, heightDots: 2, bytes: 4 }]);

    expect(() => new EscPosBuilder().rasterImage(16, 2, Buffer.alloc(2))).toThrow(/needs 4 bytes/);
  });

  it('validates paper width overflow and unmappable characters before printing', () => {
    const overflowing = emulateEscPos(
      new EscPosBuilder({ paperWidthMm: 58 }).line('x'.repeat(40)).build()
    );
    const issues = validateEscPos(overflowing, { paperWidthMm: 58 });
    expect(issues.join(' ')).toContain('wider than the 32 printable columns');

    const fitting = emulateEscPos(new EscPosBuilder({ paperWidthMm: 58 }).line('x'.repeat(32)).build());
    expect(validateEscPos(fitting, { paperWidthMm: 58 })).toEqual([]);

    // A double-width line halves the available columns.
    const doubled = emulateEscPos(
      new EscPosBuilder({ paperWidthMm: 80 }).style({ width: 2 }).line('x'.repeat(30)).build()
    );
    expect(validateEscPos(doubled, { paperWidthMm: 80 }).join(' ')).toContain('24 printable columns');

    expect(unmappableCharacters('Panadol ∅ 24')).toEqual(['∅']);
    expect(unmappableCharacters('بنادول 24 قرص')).toEqual([]);
  });

  it('records unmodelled command bytes and an unterminated last line instead of throwing', () => {
    const bytes = Buffer.concat([
      Buffer.from([0x1b, 0x40]),
      Buffer.from([0x1b, 0x51]), // ESC Q — not modelled
      Buffer.from('dangling', 'latin1'),
    ]);

    const em = emulateEscPos(bytes);
    expect(em.unknown).toEqual([{ offset: 2, byte: 0x51 }]);
    expect(em.warnings.join(' ')).toContain('without a final line feed');
    expect(emulatedText(em)).toEqual(['dangling']);
    expect(validateEscPos(em).join(' ')).toContain('not modelled');
  });

  it('renders a realistic sale receipt into the expected printed lines', () => {
    const receipt = new EscPosBuilder({ paperWidthMm: 80 })
      .selectCodePage(CODE_PAGE_WPC1256)
      .align('center')
      .bold(true)
      .style({ width: 2, height: 2 })
      .line('صيدلية النور')
      .bold(false)
      .style({ width: 1, height: 1 })
      .line('Al Nour Pharmacy')
      .rule()
      .align('left')
      .columns('بنادول إكسترا 24', '45.00')
      .columns('أوجمنتين 1 جم × 2', '190.00')
      .rule()
      .bold(true)
      .columns('الإجمالي / Total', '235.00 EGP')
      .bold(false)
      .align('center')
      .qrCode('https://pharmacore.eg/r/1001')
      .line('شكراً لزيارتكم / Thank you')
      .cut('full')
      .cashDrawerKick(0)
      .build();

    const em = emulateEscPos(receipt);
    const text = emulatedText(em).filter((line) => line.length > 0);

    expect(text[0]).toBe('صيدلية النور');
    expect(text[1]).toBe('Al Nour Pharmacy');
    expect(text.some((line) => line.startsWith('الإجمالي / Total'))).toBe(true);
    expect(text.some((line) => line.endsWith('235.00 EGP'))).toBe(true);
    expect(text.some((line) => line.endsWith('45.00'))).toBe(true);
    expect(em.qrCodes).toHaveLength(1);
    expect(em.cuts).toHaveLength(1);
    expect(em.drawerKicks).toHaveLength(1);
    expect(validateEscPos(em, { paperWidthMm: 80 })).toEqual([]);
  });
});

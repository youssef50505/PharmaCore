import { describe, expect, it } from 'vitest';
import { LABEL_PRESETS, MIN_BARCODE_MM, barcodeWidthMm, buildLabelSheetDocument, loadLabelSheetOptions, nameBoxHeightMm, sheetIsReadable } from '@/modules/catalog/lib/labelSheet';

const label = {
  name: 'بنادول اكسترا ٢٤ قرص',
  barcodeSvg: 'data:image/svg+xml,%3Csvg%3E%3C/svg%3E',
  barcodeText: '6221234567891',
  price: '٣٦.٥٠ ج.م',
  expiry: '2027-05-01',
};

const opts = { ...LABEL_PRESETS.a4_3x8, lang: 'ar' as const };

describe('the label sheet is a document with a page box (#2234)', () => {
  it('declares the stock size, not the receipt roll and not the window', () => {
    const html = buildLabelSheetDocument([label], opts);
    // 3 columns of 70mm x 8 rows of 37mm: the page is the sheet, and it is named so no other print area inherits it
    // a named paper, not 296mm: a made-up page height makes the browser scale the sheet to fit
    expect(html).toContain('@page labels { size: A4; margin: 0mm; }');
    expect(html).toContain('page: labels;');
    expect(html).toContain('grid-template-columns: repeat(3, 70mm);');
    expect(html).toContain('grid-auto-rows: 37mm;');
  });

  it('keeps the barcode at a fixed width inside the cell', () => {
    const html = buildLabelSheetDocument([label], opts);
    // 70mm cell - 12mm: the barcode's own width is what a scanner reads, and the cell keeps its quiet margin
    expect(html).toContain('width: 58mm;');  // 70mm cell - 2 x 1.2mm padding, capped at 58
  });

  it('prints no expiry line when the medicine has no expiry date', () => {
    expect(buildLabelSheetDocument([label], opts)).toContain('الصلاحية: 2027-05-01');
    const without = buildLabelSheetDocument([{ ...label, expiry: null }], opts);
    expect(without).not.toContain('الصلاحية');
    expect(without).not.toContain('-</span>');
  });

  it('carries the single-label roll as its own preset', () => {
    const roll = buildLabelSheetDocument([label], { ...LABEL_PRESETS.roll_50x30, lang: 'ar' });
    expect(roll).toContain('@page labels { size: 50mm 30mm; margin: 0mm; }');
    expect(roll).toContain('grid-template-columns: repeat(1, 50mm);');
  });

  it('refuses to invent a sheet when this device has none chosen', () => {
    localStorage.clear();
    expect(loadLabelSheetOptions('ar')).toBeNull();
    localStorage.setItem('pharmacore_label_sheet', '{not json');
    expect(loadLabelSheetOptions('ar')).toBeNull();
    localStorage.setItem('pharmacore_label_sheet', JSON.stringify({ cellWidthMm: 70, cellHeightMm: 37, columns: 3 }));
    expect(loadLabelSheetOptions('ar')?.cellWidthMm).toBe(70);
  });

  it('sizes the barcode from the cell, not from a fixed number', () => {
    expect(barcodeWidthMm({ cellWidthMm: 70 })).toBe(58);        // capped
    expect(barcodeWidthMm({ cellWidthMm: 50 })).toBeCloseTo(47.6); // the roll: 50 - 2 x 1.2
    expect(buildLabelSheetDocument([label], { ...LABEL_PRESETS.roll_50x30, lang: 'ar' })).toContain('width: 47.6mm;');
  });

  it('every preset it offers can carry a readable barcode', () => {
    for (const [name, preset] of Object.entries(LABEL_PRESETS)) {
      expect(sheetIsReadable(preset), `${name} prints a barcode narrower than ${MIN_BARCODE_MM}mm`).toBe(true);
      expect(barcodeWidthMm(preset)).toBeGreaterThanOrEqual(MIN_BARCODE_MM);
    }
  });

  it('refuses a cell too narrow for a barcode a scanner can resolve', () => {
    expect(sheetIsReadable({ cellWidthMm: 30 })).toBe(false);
    expect(barcodeWidthMm({ cellWidthMm: 30 })).toBeCloseTo(27.6);
  });

  it('never cuts a name: no clamp and no ellipsis on any preset', () => {
    for (const preset of Object.values(LABEL_PRESETS)) {
      const html = buildLabelSheetDocument([label], { ...preset, lang: 'ar' });
      expect(html).not.toContain('line-clamp');
      expect(html).not.toContain('text-overflow');
      expect(html).not.toContain('…');
      // the box is exactly the lines the preset allows, at its own type size
      expect(html).toContain(`max-height: ${nameBoxHeightMm(preset).toFixed(2)}mm;`);
    }
  });

  it('gives the roll a smaller name and one more line than the A4 sheet', () => {
    expect(LABEL_PRESETS.a4_3x8.nameFontMm).toBe(2.9);
    expect(LABEL_PRESETS.a4_3x8.nameLines).toBe(3);
    expect(LABEL_PRESETS.roll_50x30.nameFontMm).toBe(2.4);
    expect(LABEL_PRESETS.roll_50x30.nameLines).toBe(3);
    expect(nameBoxHeightMm(LABEL_PRESETS.roll_50x30)).toBeCloseTo(8.28);
  });
});

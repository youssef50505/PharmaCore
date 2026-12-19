import { describe, expect, it } from 'vitest';
import { fillEmpty, normalizeUnits, parseDrug, type ScanLine } from './scanBox';

const line = (text: string, h = 20, conf = 90): ScanLine => ({ text, conf, h });

describe('parseDrug', () => {
  it('reads name, strength, form and count from a tablet box', () => {
    const lines = [line('PANADOL', 60), line('Paracetamol 500 mg', 20), line('24 film coated tablets', 18)];
    const r = parseDrug(lines, lines.map((l) => l.text).join('\n'));
    expect(r.name).toBe('PANADOL');
    expect(r.strength).toBe('500 mg');
    expect(r.form).toBe('Tablet');
    expect(r.qty).toBe('24 Tablets');
    expect(r.active).toBe('Paracetamol');
  });

  it('takes the bottle volume, not the per-dose volume, for a syrup', () => {
    const lines = [line('AUGMENTIN', 55), line('Oral suspension 457 mg/5 ml', 20), line('100 ml', 18)];
    const r = parseDrug(lines, lines.map((l) => l.text).join('\n'));
    expect(r.form).toBe('Suspension');
    expect(r.qty).toBe('100 ml');
  });

  it('returns empty fields when nothing is readable', () => {
    const r = parseDrug([], '');
    expect([r.name, r.active, r.strength, r.qty]).toEqual(['', '', '', '']);
  });
});

describe('parseDrug Arabic name', () => {
  it('takes the tallest Arabic line as the Arabic name and keeps the Latin name', () => {
    const lines = [
      { text: 'بنادول', conf: 90, h: 90 },
      { text: 'باراسيتامول 500 مجم', conf: 80, h: 50 },
      { text: 'PANADOL', conf: 95, h: 60 },
    ];
    const r = parseDrug(lines, lines.map((l) => l.text).join('\n'));
    expect(r.nameAr).toBe('بنادول');
    expect(r.name).toBe('PANADOL');
  });
  it('leaves the Arabic name empty when the box has no Arabic', () => {
    const r = parseDrug([{ text: 'PANADOL', conf: 95, h: 60 }], 'PANADOL');
    expect(r.nameAr).toBe('');
  });
});

// #1738: the active ingredient came from the tallest remaining line when no ingredient line was found, so a brand or
// a manufacturer ("CID Egypt", "AUGMENTIN") landed in the active-ingredient field. That field feeds the interaction
// and duplicate-therapy checks, so a guess there is worse than an empty box.
describe('parseDrug active ingredient', () => {
  it('never takes the brand line as the active ingredient, even when the brand carries a strength', () => {
    const lines = [line('AUGMENTIN', 60), line('AUGMENTIN 1 g', 24), line('GlaxoSmithKline', 18), line('14 sachets', 16)];
    const r = parseDrug(lines, lines.map((l) => l.text).join('\n'));
    expect(r.name).toBe('AUGMENTIN');
    expect(r.active).toBe('');
    expect(r.conf.active).toBeUndefined();
    expect(r.activeSource).toBeUndefined();
  });

  it('never takes a manufacturer line as the active ingredient', () => {
    const lines = [line('CID LIVER SALT', 60), line('CID Egypt', 20), line('500 mg effervescent', 18)];
    const r = parseDrug(lines, lines.map((l) => l.text).join('\n'));
    expect(r.active).not.toMatch(/CID/i);
    expect(r.active).toBe('');
  });

  it('reads a substance line and keeps the confidence the parser computed for it', () => {
    const lines = [line('PANADOL', 60, 95), line('Paracetamol 500 mg', 20, 71), line('24 tablets', 18)];
    const r = parseDrug(lines, lines.map((l) => l.text).join('\n'));
    expect(r.active).toBe('Paracetamol');
    expect(r.conf.active).toBe(71);
    expect(r.activeSource).toBe('ingredient');
  });

  it('prefers an explicit "contains" line over a substance-shaped line', () => {
    const lines = [line('DAFALGAN', 60), line('Contains: Paracetamol', 22, 64), line('Codeine phosphate 30 mg', 20, 55)];
    const r = parseDrug(lines, lines.map((l) => l.text).join('\n'));
    expect(r.active).toBe('Paracetamol');
    expect(r.conf.active).toBe(64);
    expect(r.activeSource).toBe('contains');
  });
});

describe('fillEmpty', () => {
  const scanned = { name: 'PANADOL', nameAr: 'بنادول', active: 'Paracetamol', strength: '500 mg', form: 'Tablet', qty: '24 Tablets', conf: { name: 95, active: 71 } };

  it('fills only the fields that are still empty', () => {
    const form = { name_en: '', name_ar: '', active_ingredient: '', strength: '1 g', package_size: '' };
    expect(fillEmpty(form, scanned)).toEqual({
      name_en: 'PANADOL', name_ar: 'بنادول', active_ingredient: 'Paracetamol', strength: '1 g', package_size: '24 Tablets',
    });
  });

  it('keeps a value a human typed, even when the scan read something different', () => {
    const form = { name_en: 'Panadol Extra', name_ar: 'بنادول اكسترا', active_ingredient: 'Paracetamol + Caffeine', strength: '500 mg', package_size: '20' };
    expect(fillEmpty(form, scanned)).toEqual(form);
  });

  it('treats a whitespace-only field as empty', () => {
    const form = { name_en: '   ', active_ingredient: '', strength: '', package_size: '' };
    expect(fillEmpty(form, scanned).name_en).toBe('PANADOL');
  });
});

// Egyptian packs print the dose line in Arabic ("باراسيتامول ٥٠٠ مجم", "٢٤ قرص"). The OCR already reads Arabic
// ('eng+ara'), but the parser only matched ASCII digits and Latin units, so strength and count came back empty on a
// correctly-read Arabic box.
describe('parseDrug on an Arabic-printed pack', () => {
  it('folds Arabic-Indic digits and Arabic units into strength and count', () => {
    const lines = [line('بنادول', 60), line('باراسيتامول ٥٠٠ مجم', 20), line('٢٤ قرص', 18)];
    const r = parseDrug(lines, lines.map((l) => l.text).join('\n'));
    expect(r.strength).toBe('500 mg');
    expect(r.qty).toBe('24 Tablets');
    expect(r.form).toBe('Tablet');
    expect(r.nameAr).toBe('بنادول');
  });

  it('reads grams, percent and capsule counts written in Arabic', () => {
    const g = parseDrug([line('أوجمنتين', 60), line('١ جم', 22)], 'أوجمنتين ١ جم');
    expect(g.strength).toBe('1 g');
    const pct = parseDrug([line('كريم', 60), line('٢٪', 22)], 'كريم ٢٪');
    expect(pct.strength).toBe('2%');
    const caps = parseDrug([line('أوجمنتين', 60), line('٢٠ كبسولة', 22)], 'أوجمنتين ٢٠ كبسولة');
    expect(caps.qty).toBe('20 Capsules');
  });

  it('reads a syrup volume written in Arabic, and does not mistake it for a pack count', () => {
    const r = parseDrug([line('شراب', 60), line('١٠٠ مل', 22)], 'شراب ١٠٠ مل');
    expect(r.form).toBe('Syrup');
    expect(r.qty).toBe('100 ml');
  });

  it('leaves the active ingredient empty on an Arabic ingredient line rather than storing Arabic in an English field', () => {
    const lines = [line('بنادول', 60), line('يحتوي على باراسيتامول ٥٠٠ مجم', 22)];
    const r = parseDrug(lines, lines.map((l) => l.text).join('\n'));
    expect(r.active).toBe('');
  });

  it('normalizeUnits keeps Latin text untouched', () => {
    expect(normalizeUnits('Paracetamol 500 mg')).toBe('Paracetamol 500 mg');
    expect(normalizeUnits('٥٠٠ مجم')).toBe('500 mg');
  });
});

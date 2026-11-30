import { describe, expect, it } from 'vitest';
import { parseDrug, type ScanLine } from './scanBox';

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

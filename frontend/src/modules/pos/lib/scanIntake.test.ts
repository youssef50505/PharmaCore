import { describe, expect, it } from 'vitest';
import { ScanBurst, resolveScan } from '@/modules/pos/lib/scanIntake';
import type { MedicineItem } from '@/shared/types';

const med = (id: number, barcode: string, name = `Med ${id}`) =>
  ({ id, name_en: name, name_ar: name, barcode, available_quantity: 10 } as unknown as MedicineItem);

describe('resolveScan: what a barcode names, by the same rule the search box uses', () => {
  const meds = [med(1, '6221001234567'), med(2, '555')];

  it('finds the medicine by its exact barcode', () => {
    const res = resolveScan('555', meds);
    expect(res.kind).toBe('match');
    expect(res.kind === 'match' && res.medicine.id).toBe(2);
  });

  it('never falls back to a name or a partial match when a digit is missing', () => {
    // one digit dropped from a 13-digit pack code must not add anything, least of all another medicine
    expect(resolveScan('622100123456', meds).kind).toBe('none');
    expect(resolveScan('6221', meds).kind).toBe('none');
  });

  it('matches a GS1 DataMatrix by the GTIN it carries', () => {
    const res = resolveScan('(01)06221001234567(17)281231(10)B12', meds);
    expect(res.kind).toBe('match');
    expect(res.kind === 'match' && res.medicine.id).toBe(1);
  });

  it('refuses an expired pack instead of adding it', () => {
    const res = resolveScan('(01)06221001234567(17)200101', meds);
    expect(res.kind).toBe('expired');
    expect(res.kind === 'expired' && res.expiryDate).toBe('2020-01-01');
  });

  it('says nothing for an empty payload', () => {
    expect(resolveScan('   ', meds).kind).toBe('none');
  });
});

describe('ScanBurst: a burst in a cell that also takes typing', () => {
  const type = (burst: ScanBurst, keys: string[], start: number, gapMs: number) => {
    const out: string[] = [];
    let at = start;
    for (const key of keys) {
      out.push(burst.feed(key, at).type);
      at += gapMs;
    }
    return { out, at };
  };

  it('lets the first key through and stops the rest of the burst', () => {
    const burst = new ScanBurst();
    expect(burst.feed('6', 1000).type).toBe('pass');
    expect(burst.feed('2', 1005).type).toBe('swallow');
    expect(burst.feed('2', 1010).type).toBe('swallow');
    expect(burst.pending).toBe(true);
  });

  it('reports the whole payload - first character included - when the scanner presses Enter', () => {
    const burst = new ScanBurst();
    const { at } = type(burst, ['6', '2', '2', '1', '0', '0', '1', '2', '3', '4', '5', '6', '7'], 1000, 5);
    const done = burst.feed('Enter', at);
    expect(done).toEqual({ type: 'complete', raw: '6221001234567', isBarcode: true });
    expect(burst.pending).toBe(false);
  });

  it('passes human typing: a gap longer than the scanner cadence is never a burst', () => {
    const burst = new ScanBurst();
    const { out } = type(burst, ['1', '2', '3'], 1000, 200);
    expect(out).toEqual(['pass', 'pass', 'pass']);
  });

  it('treats a short fast burst as typing, so two quick digits are not read as a barcode', () => {
    const burst = new ScanBurst();
    type(burst, ['1', '2'], 1000, 5);
    expect(burst.feed('Enter', 1010)).toEqual({ type: 'complete', raw: '12', isBarcode: false });
  });

  it('hands back what it swallowed when the burst breaks mid-way, so no keystroke is lost', () => {
    const burst = new ScanBurst();
    burst.feed('1', 1000);
    burst.feed('2', 1005);
    burst.feed('3', 1010);
    // the operator stopped typing for half a second: everything so far was text, including this key
    const done = burst.feed('4', 1600);
    expect(done).toEqual({ type: 'complete', raw: '1234', isBarcode: false });
  });

  it('ignores keys typed with a modifier held, so Ctrl+A before typing is not a scan', () => {
    const burst = new ScanBurst();
    // select-all in a cell, then a digit 20ms later: the digit is typing, not the second character of a burst
    expect(burst.feed('a', 1000, { control: true }).type).toBe('pass');
    expect(burst.feed('2', 1020).type).toBe('pass');
    expect(burst.pending).toBe(false);
  });

  it('ignores a modified key in the middle of a burst rather than swallowing it', () => {
    const burst = new ScanBurst();
    burst.feed('1', 1000);
    burst.feed('2', 1005);
    expect(burst.feed('a', 1010, { control: true }).type).toBe('pass');
    expect(burst.pending).toBe(false);
  });
});

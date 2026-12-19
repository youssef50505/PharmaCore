import { describe, expect, it } from 'vitest';
import { clampPartCounts, countsTablets } from './posMath';
import type { MedicineItem } from '@/shared/types';

// #2683: the column the cashier typed in wins. The register opens a medicine sold by strips as ONE STRIP, not one box,
// so the strip on the line is what used to eat the room for the box the cashier asks for. On a shelf with one box left
// the field landed on 0 and the last box in the branch could not be sold.
const med = (over: Partial<MedicineItem> = {}) =>
  ({ id: 1, name_en: 'X', strips_per_box: 10, tablets_per_strip: 1, available_quantity: 0, ...over } as unknown as MedicineItem);

describe('clampPartCounts: the typed column wins', () => {
  it('one box left, one strip already on the line, cashier types 2 boxes -> 1 box and the strip drops to 0', () => {
    const m = med(); // 10 tablets a box, 1 tablet a strip
    const r = clampPartCounts({ boxes: 0, strips: 1, tabs: 0 }, 'boxes', 2, m, 10);
    expect(r.boxes).toBe(1);
    expect(r.strips).toBe(0);
    expect(r.tabs).toBe(0);
    expect(r.room).toBe(10); // the shelf allowed a whole box once the strip gave way
    expect(countsTablets(r, m)).toBe(10);
  });

  it('reports the strip it took off the line, so the till can say the sale got smaller', () => {
    const m = med();
    const r = clampPartCounts({ boxes: 0, strips: 1, tabs: 0 }, 'boxes', 2, m, 10);
    expect(r.freedStrips).toBe(1);
    expect(r.freedTabs).toBe(0);
    // and when nothing had to give way, nothing is reported
    const clean = clampPartCounts({ boxes: 0, strips: 1, tabs: 0 }, 'boxes', 2, m, 500);
    expect(clean.freedStrips).toBe(0);
    expect(clean.freedTabs).toBe(0);
  });

  it('exactly one box on the shelf and a full strip on the line -> 1 box, 0 strips', () => {
    const m = med({ strips_per_box: 1, tablets_per_strip: 10 }); // 10 tablets a box, 10 a strip
    const r = clampPartCounts({ boxes: 0, strips: 1, tabs: 0 }, 'boxes', 2, m, 10);
    expect(r.boxes).toBe(1);
    expect(r.strips).toBe(0);
    expect(r.room).toBe(10);
  });

  it('five tablets on the shelf cannot make a box: the line keeps its strip and the room says 4', () => {
    const m = med();
    const r = clampPartCounts({ boxes: 0, strips: 1, tabs: 0 }, 'boxes', 2, m, 5);
    expect(r.boxes).toBe(0);
    expect(r.strips).toBe(1); // not emptied: the cashier still has a line to work with
    // four tablets are left for the box column once the strip on the line is counted, which is less than one box
    expect(r.room).toBe(4);
  });

  it('a strip that stays on the line is still subtracted from the room the box column gets', () => {
    const m = med(); // 10 tablets a box, 1 tablet a strip
    // 25 tablets: three boxes (30) do not fit, and the strip on the line takes one of the 25 before the boxes count
    const r = clampPartCounts({ boxes: 0, strips: 1, tabs: 0 }, 'boxes', 3, m, 25);
    expect(r.boxes).toBe(2);
    expect(r.strips).toBe(1); // two boxes fitted, so the strip was never asked to give way
    expect(r.room).toBe(24); // 25 minus the strip that stayed
    expect(countsTablets(r, m)).toBe(21); // 2 x 10 + 1, inside the 25 the shelf has
  });

  it('a pool of 0 never comes out negative and never lands above it', () => {
    const r = clampPartCounts({ boxes: 0, strips: 1, tabs: 0 }, 'boxes', 2, med(), 0);
    expect(r.boxes).toBe(0);
    expect(r.room).toBe(0);
  });

  it('enough stock: nothing is cut and the strip the register added stays on the line', () => {
    const r = clampPartCounts({ boxes: 0, strips: 1, tabs: 0 }, 'boxes', 2, med(), 500);
    expect(r).toMatchObject({ boxes: 2, strips: 1, tabs: 0 });
    expect(r.room).toBeUndefined();
  });

  it('the per-unit ceiling still applies: strips cannot exceed one box', () => {
    const r = clampPartCounts({ boxes: 0, strips: 1, tabs: 0 }, 'strips', 99, med(), 500);
    expect(r.strips).toBe(10);
    expect(r.overLim).toBe(true);
    expect(r.lim).toBe(10);
  });

  it('tablets give way to a strip the same way', () => {
    const m = med({ strips_per_box: 10, tablets_per_strip: 10 }); // 100 a box, 10 a strip
    const r = clampPartCounts({ boxes: 0, strips: 0, tabs: 3 }, 'strips', 1, m, 10);
    expect(r).toMatchObject({ boxes: 0, strips: 1, tabs: 0 });
    expect(r.room).toBe(10);
  });
});

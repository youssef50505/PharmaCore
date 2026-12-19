/**
 * The Stock column reads the pool the till clamps against (#2024).
 *
 * With two invoices open, the reservation of the other one lives in `reservedElsewhere`, and the clamp subtracts it
 * while the column did not: the cashier read 40 boxes on the second invoice, typed 40, and the till quietly gave 0 -
 * measured on `b7114e3f` with two open invoices, where typing 99999 on the second one landed on 0 while the column
 * still said "40 Box". The column now takes the same pool the clamp uses.
 */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSCartTable, CartLine } from '@/modules/pos/components/POSCartTable';
import { poolTablets } from '@/modules/pos/lib/posMath';
import { MedicineItem } from '@/shared/types';

// 41 boxes of 2 strips of 12: 984 tablets, and the line holds one box (2 strips = 24 tablets)
const med = {
  id: 7, barcode: '6221', name_en: 'Panadol', name_ar: 'بنادول', strength: '500mg', requires_prescription: false,
  strips_per_box: 2, tablets_per_strip: 12, nearest_batch_number: 'B1', nearest_expiry: '2027-05-01',
  available_quantity: 41, available_tablets: 984, stock: 41, price: 25,
} as unknown as MedicineItem;

const mount = (poolFor?: (m: MedicineItem) => number) => {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', 'en');
  const line: CartLine = { lid: 'a', medicine: med, boxes: 0, strips: 2, tabs: 0, discount: 0 };
  const p = {
    cart: [line], searchOpen: false, insertAt: null, selRow: -1, setSelRow: vi.fn(), setPart: vi.fn(),
    setLineDiscount: vi.fn(), setLineDiscountPct: vi.fn(), navCell: vi.fn(), removeLine: vi.fn(),
    onAlternatives: vi.fn(), poolFor,
  };
  render(<AppProvider><POSCartTable {...p} /></AppProvider>);
  const row = document.querySelector('tbody tr') as HTMLElement;
  const cells = [...row.querySelectorAll('td')].map((td) => (td.textContent || '').trim());
  // the stock cell is the one that carries the boxes figure; the last cell is the row's actions
  // #, code, item, box, strip, tablet, price, disc, total, batch, stock, actions
  return cells[10] || cells.join(' | ');
};

describe('the Stock column and the clamp read one pool', () => {
  it('reads the branch pool when nothing is reserved elsewhere', () => {
    // 984 - 24 = 960 tablets = 40 boxes
    expect(poolTablets(med)).toBe(984);
    expect(mount()).toBe('40 Box');
  });

  it('reads the pool the clamp uses, not the branch pool, when another invoice holds the stock', () => {
    // the other open invoice reserved everything but this line's own box: the clamp allows 0 boxes, so the column
    // has to say 0 too - this is the number the cashier reads before typing
    expect(mount(() => 24)).toBe('0 Box');
  });
});

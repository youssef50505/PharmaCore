import React, { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { act, render } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { MedicineItem } from '@/shared/types';

// Each cart row renders its stock cell through formatNum, so counting calls counts row renders.
const rowRenders = vi.fn();
vi.mock('@/shared/i18n/i18n', async (orig) => {
  const mod = await orig<typeof import('@/shared/i18n/i18n')>();
  return { ...mod, formatNum: (...a: Parameters<typeof mod.formatNum>) => { rowRenders(); return mod.formatNum(...a); } };
});
import { POSCartTable, CartLine } from '@/modules/pos/components/POSCartTable';

const MED = { id: 7, barcode: '6221', name_en: 'Panadol', name_ar: 'بنادول', strength: '500mg', requires_prescription: false, strips_per_box: 1, tablets_per_strip: 1, nearest_batch_number: 'B1', nearest_expiry: '2027-05-01', stock: 10, price: 25 } as unknown as MedicineItem;
const bigCart = (n: number): CartLine[] => Array.from({ length: n }, (_, i) => ({ lid: `l${i}`, medicine: { ...MED, id: i + 1 }, boxes: (i % 3) + 1, strips: 0, tabs: 0, discount: 0 }));
const HANDLERS = { searchOpen: false, insertAt: null, selRow: -1, setSelRow: vi.fn(), setPart: vi.fn(), setLineDiscount: vi.fn(), setLineDiscountPct: vi.fn(), navCell: vi.fn(), removeLine: vi.fn(), onAlternatives: vi.fn() };

let keystroke: () => void;
const Inner = () => {
  const [cart, setCart] = useState<CartLine[]>(bigCart(500));
  keystroke = () => setCart((prev) => prev.map((l, i) => (i === 250 ? { ...l, boxes: l.boxes + 1 } : l)));
  return <POSCartTable {...HANDLERS} cart={cart} />;
};

describe('POSCartTable render cost', () => {
  it('a keystroke in one line re-renders only that line, not the whole cart', () => {
    render(<AppProvider><Inner /></AppProvider>);
    rowRenders.mockClear();
    act(() => { keystroke(); });
    // Before the row memoization this was 500 (the whole cart re-rendered, ~430ms per keystroke in jsdom).
    expect(rowRenders.mock.calls.length).toBeLessThan(10);
  });
});

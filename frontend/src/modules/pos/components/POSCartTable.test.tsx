import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSCartTable, CartLine } from '@/modules/pos/components/POSCartTable';
import { MedicineItem } from '@/shared/types';

const MED = { id: 7, barcode: '6221', name_en: 'Panadol', name_ar: 'بنادول', strength: '500mg', requires_prescription: false, strips_per_box: 1, tablets_per_strip: 1, nearest_batch_number: 'B1', nearest_expiry: '2027-05-01', stock: 10, price: 25 } as unknown as MedicineItem;
const LINE: CartLine = { lid: 'a', medicine: MED, boxes: 2, strips: 0, tabs: 0, discount: 0 };

const mount = (over = {}) => {
  const p = { cart: [LINE], searchOpen: false, insertAt: null, selRow: -1, setSelRow: vi.fn(), setPart: vi.fn(), setLineDiscount: vi.fn(), setLineDiscountPct: vi.fn(), navCell: vi.fn(), removeLine: vi.fn(), onAlternatives: vi.fn(), ...over };
  render(<AppProvider><POSCartTable {...p} /></AppProvider>);
  return p;
};

describe('POSCartTable', () => {
  it('shows the empty-cart row with no lines', () => {
    mount({ cart: [] });
    expect(document.querySelectorAll('tbody tr')).toHaveLength(1);
  });

  it('reports quantity, discount, remove and alternatives for the right line', () => {
    const p = mount();
    const qty = document.querySelector('input[data-c="0"]') as HTMLInputElement;
    fireEvent.change(qty, { target: { value: '3' } });
    expect(p.setPart).toHaveBeenCalledWith('a', 'boxes', 3);
    fireEvent.change(document.querySelector('input[data-c="3"]') as HTMLInputElement, { target: { value: '5' } });
    expect(p.setLineDiscount).toHaveBeenCalledWith('a', 5);
    fireEvent.click(screen.getAllByRole('button')[0]);
    expect(p.onAlternatives).toHaveBeenCalledWith('a', 7);
    fireEvent.click(screen.getAllByRole('button')[1]);
    expect(p.removeLine).toHaveBeenCalledWith('a');
  });

  it('shows the placeholder row where a new item will be inserted', () => {
    mount({ searchOpen: true, insertAt: 1 });
    expect(document.querySelectorAll('tbody tr')).toHaveLength(2);
  });

  it('accepts Arabic-Indic digits in quantity and discount inputs, ignores garbage', () => {
    const p = mount();
    const qty = document.querySelector('input[data-c="0"]') as HTMLInputElement;
    fireEvent.change(qty, { target: { value: '٣' } });
    expect(p.setPart).toHaveBeenCalledWith('a', 'boxes', 3);
    fireEvent.change(qty, { target: { value: 'abc' } });
    expect(p.setPart).toHaveBeenCalledTimes(1);
    fireEvent.change(document.querySelector('input[data-c="3"]') as HTMLInputElement, { target: { value: '١٥' } });
    expect(p.setLineDiscount).toHaveBeenCalledWith('a', 15);
  });
});

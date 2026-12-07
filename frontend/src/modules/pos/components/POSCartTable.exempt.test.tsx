import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSCartTable, CartLine } from '@/modules/pos/components/POSCartTable';
import { MedicineItem } from '@/shared/types';

/** The VAT-exempt marking is a tax decision: the pharmacist and the owner see it, the cashier never does - hidden,
 *  not greyed out (#1683). */
const MED = { id: 7, barcode: '6221', name_en: 'Panadol', name_ar: 'بنادول', strength: '500mg', requires_prescription: false, strips_per_box: 1, tablets_per_strip: 1, nearest_batch_number: 'B1', nearest_expiry: '2027-05-01', stock: 10, price: 25 } as unknown as MedicineItem;
const LINE: CartLine = { lid: 'a', medicine: MED, boxes: 2, strips: 0, tabs: 0, discount: 0 };

const mount = (over = {}) => {
  const p = {
    cart: [LINE], searchOpen: false, insertAt: null, selRow: -1, setSelRow: vi.fn(), setPart: vi.fn(),
    setLineDiscount: vi.fn(), setLineDiscountPct: vi.fn(), navCell: vi.fn(), removeLine: vi.fn(),
    onAlternatives: vi.fn(), ...over,
  };
  render(<AppProvider><POSCartTable {...p} /></AppProvider>);
  return p;
};

const exemptButton = () => document.querySelector('[aria-pressed]') as HTMLButtonElement | null;

describe('POSCartTable: the VAT-exempt marking', () => {
  it('gives the cashier no exempt control at all', () => {
    mount();
    expect(exemptButton()).toBeNull();
    expect(screen.queryByText('Exempt')).toBeNull();
  });

  it('lets the pharmacist mark a line exempt and take it back', () => {
    const p = mount({ canExempt: true, setLineExempt: vi.fn() });
    const btn = exemptButton();
    expect(btn).not.toBeNull();
    expect(btn!.getAttribute('aria-pressed')).toBe('false');
    fireEvent.click(btn!);
    expect(p.setLineExempt).toHaveBeenCalledWith('a', true);
  });

  it('shows a marked line as exempt, so the till looks like the paper', () => {
    mount({ canExempt: true, setLineExempt: vi.fn(), cart: [{ ...LINE, taxExempt: true }] });
    expect(exemptButton()!.getAttribute('aria-pressed')).toBe('true');
  });
});

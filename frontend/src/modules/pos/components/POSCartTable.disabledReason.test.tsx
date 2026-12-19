/**
 * A closed strip or tablet field says why it is closed.
 *
 * A medicine stored as 1 strip of 1 tablet cannot be split, so the شريط and قرص cells are disabled - but they were
 * disabled silently, which on the till reads as a broken screen rather than "this medicine is packed as one box".
 * The row now says it, and the field carries the same words as a tooltip.
 */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSCartTable, CartLine } from '@/modules/pos/components/POSCartTable';
import { MedicineItem } from '@/shared/types';

const med = (strips: number, tablets: number) => ({
  id: 7, barcode: '6221', name_en: 'Panadol', name_ar: 'بنادول', strength: '500mg', requires_prescription: false,
  strips_per_box: strips, tablets_per_strip: tablets, nearest_batch_number: 'B1', nearest_expiry: '2027-05-01',
  stock: 10, price: 25,
} as unknown as MedicineItem);

const mount = (strips: number, tablets: number, lang: 'en' | 'ar' = 'en') => {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', lang);
  const line: CartLine = { lid: 'a', medicine: med(strips, tablets), boxes: 2, strips: 0, tabs: 0, discount: 0 };
  const p = { cart: [line], searchOpen: false, insertAt: null, selRow: -1, setSelRow: vi.fn(), setPart: vi.fn(),
    setLineDiscount: vi.fn(), setLineDiscountPct: vi.fn(), navCell: vi.fn(), removeLine: vi.fn(), onAlternatives: vi.fn() };
  render(<AppProvider><POSCartTable {...p} /></AppProvider>);
};

describe('POSCartTable closed unit fields', () => {
  it('says why the strip and tablet cells are closed on a one-box medicine', () => {
    mount(1, 1);
    const strips = document.querySelector('input[data-c="1"]') as HTMLInputElement;
    const tabs = document.querySelector('input[data-c="2"]') as HTMLInputElement;
    expect(strips.disabled).toBe(true);
    expect(tabs.disabled).toBe(true);
    expect(strips.title).toMatch(/not packed in strips/i);
    expect(tabs.title).toMatch(/single tablet/i);
    expect(screen.getByText('no strips')).toBeTruthy();
    expect(screen.getByText('one tablet')).toBeTruthy();
  });

  it('leaves a real pack open and adds no caption', () => {
    mount(2, 12);
    const strips = document.querySelector('input[data-c="1"]') as HTMLInputElement;
    const tabs = document.querySelector('input[data-c="2"]') as HTMLInputElement;
    expect(strips.disabled).toBe(false);
    expect(tabs.disabled).toBe(false);
    expect(strips.title).toBe('');
    expect(screen.queryByText('no strips')).toBeNull();
  });

  it('says it in Arabic on the Arabic till', () => {
    mount(1, 1, 'ar');
    expect(screen.getByText('لا توجد شرائط')).toBeTruthy();
    expect(screen.getByText('قرص واحد')).toBeTruthy();
  });
});

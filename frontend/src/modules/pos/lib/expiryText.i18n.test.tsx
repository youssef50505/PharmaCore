import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSSearchDialog } from '@/modules/pos/components/POSSearchDialog';
import { expiryText } from '@/modules/pos/lib/expiryHint';
import { MedicineItem } from '@/shared/types';

const med = { id: 1, name_en: 'Panadol', name_ar: 'بنادول', strength: '500mg', active_ingredient: 'Paracetamol', nearest_batch_number: 'B1', nearest_expiry: '2027-05-01', selling_price: 25, available_quantity: 12, available_tablets: 0, is_low_stock: false } as unknown as MedicineItem;
const mount = () => {
  const p = { search: 'pana', onSearchChange: vi.fn(), filteredMeds: [med], hi: 0, inputRef: React.createRef<HTMLInputElement>(), onKeyDown: vi.fn(), onPick: vi.fn(), onAlternatives: vi.fn(), onLogShortage: vi.fn(), onClose: vi.fn() };
  return render(<AppProvider><POSSearchDialog {...p} /></AppProvider>);
};

describe('POS expiry and stock digits (TC-POS-I18N-04..06)', () => {
  beforeEach(() => localStorage.clear());
  it('TC-POS-I18N-04: expiryText is YYYY-MM in English, "-" when empty', () => {
    expect(expiryText('2027-05-01', 'en')).toBe('2027-05');
    expect(expiryText(null, 'en')).toBe('-');
    expect(expiryText(null, 'ar')).toBe('-');
  });
  it('TC-POS-I18N-05: expiryText uses Arabic-Indic digits in Arabic, isolated left-to-right', () => {
    const t = expiryText('2027-05-01', 'ar');
    expect(t).toContain('٢٠٢٧');
    expect(t).toContain('٠٥');
    expect(t).not.toMatch(/[0-9]/);
    expect(t.startsWith('\u2066') && t.endsWith('\u2069')).toBe(true);
  });
  it('TC-POS-I18N-06: search dialog shows stock and expiry in Arabic digits in Arabic, Latin in English', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    const { unmount } = mount();
    expect(screen.getByText('١٢ علبة')).toBeInTheDocument();
    expect(screen.getByText(/٢٠٢٧/)).toBeInTheDocument();
    unmount();
    localStorage.setItem('pharmacore_lang', 'en');
    mount();
    expect(screen.getByText('12 box')).toBeInTheDocument();
    expect(screen.getByText(/2027-05/)).toBeInTheDocument();
  });
});

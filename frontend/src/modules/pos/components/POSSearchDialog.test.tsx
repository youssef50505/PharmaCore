import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSSearchDialog } from '@/modules/pos/components/POSSearchDialog';
import { MedicineItem } from '@/shared/types';

const med = (over = {}) => ({ id: 1, name_en: 'Panadol', name_ar: 'بنادول', strength: '500mg', active_ingredient: 'Paracetamol', nearest_batch_number: 'B1', nearest_expiry: '2027-05-01', selling_price: 25, available_quantity: 5, available_tablets: 0, is_low_stock: false, ...over }) as unknown as MedicineItem;

const mount = (over = {}) => {
  const p = { search: 'pana', onSearchChange: vi.fn(), filteredMeds: [med()], hi: 0, inputRef: React.createRef<HTMLInputElement>(), onKeyDown: vi.fn(), onPick: vi.fn(), onAlternatives: vi.fn(), onLogShortage: vi.fn(), onClose: vi.fn(), ...over };
  render(<AppProvider><POSSearchDialog {...p} /></AppProvider>);
  return p;
};

describe('POSSearchDialog', () => {
  it('picks a medicine, opens its alternatives and forwards typing', () => {
    const p = mount();
    fireEvent.click(screen.getByText(/Panadol|بنادول/));
    expect(p.onPick).toHaveBeenCalledWith(expect.objectContaining({ id: 1 }));
    fireEvent.click(screen.getByTitle(/Smart alternatives|البدائل/));
    expect(p.onAlternatives).toHaveBeenCalledWith(1);
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'x' } });
    expect(p.onSearchChange).toHaveBeenCalledWith('x');
  });

  it('offers a shortage log for an out-of-stock item and for no results', () => {
    const p = mount({ filteredMeds: [med({ available_quantity: 0 })] });
    fireEvent.click(screen.getByTitle(/Log shortage|تسجيل ناقص/));
    expect(p.onLogShortage).toHaveBeenCalledWith(expect.any(String), 1);
  });

  it('shows the no-results shortage button and closes on backdrop click', () => {
    const p = mount({ filteredMeds: [], search: 'zzz' });
    fireEvent.click(screen.getByRole('button', { name: /Shortage Radar|سجل النواقص/ }));
    expect(p.onLogShortage).toHaveBeenCalledWith('zzz', null);
    const backdrop = document.querySelector('.fixed') as HTMLElement;
    fireEvent.mouseDown(backdrop);
    expect(p.onClose).toHaveBeenCalled();
  });
});

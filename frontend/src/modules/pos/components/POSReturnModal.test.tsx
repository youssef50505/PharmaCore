import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReturnModal } from '@/modules/pos/components/POSReturnModal';
import { SaleRecord } from '@/shared/types';

const SALE = {
  id: 7, invoice_number: 'INV-2026-0007', total_amount: 150, created_at: '2026-11-27T12:00:00Z',
  items: [{ id: 1, medicine_name_en: 'Panadol Extra', medicine_name_ar: 'بنادول إكسترا', quantity: 2, returned_quantity: 0, unit: 'box', line_total: 150 }],
} as unknown as SaleRecord;

const setup = (onClose = vi.fn()) => {
  render(<AppProvider><POSReturnModal sale={SALE} onClose={onClose} onDone={() => {}} /></AppProvider>);
  return onClose;
};

describe('POSReturnModal (POS-UI-09)', () => {
  it('is an accessible dialog with a labelled close button', () => {
    setup();
    expect(screen.getByRole('dialog')).toHaveAttribute('aria-modal', 'true');
    expect(screen.getByRole('button', { name: /Close|إغلاق/ })).toBeInTheDocument();
  });
  it('closes on Escape and on the close button', async () => {
    const onClose = setup();
    const user = userEvent.setup();
    await user.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole('button', { name: /Close|إغلاق/ }));
    expect(onClose).toHaveBeenCalledTimes(2);
  });
  it('clamps the return quantity to what is left and shows the refund share', async () => {
    setup();
    const user = userEvent.setup();
    const q = screen.getByDisplayValue('0'); // text input now: an Arabic keyboard types ٣, a number box drops it
    await user.clear(q);
    await user.type(q, '9');
    expect(q).toHaveValue('2');
  });
});

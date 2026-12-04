import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReturnModal } from '@/modules/pos/components/POSReturnModal';
import { SaleRecord } from '@/shared/types';

const sale = (over: object) => ({
  id: 9, invoice_number: 'INV-2026-0009', total_amount: 92, amount_paid: 0, payment_method: 'credit',
  created_at: '2026-12-04T12:00:00Z',
  items: [{ id: 3, medicine_name_en: 'Antinal 200mg', medicine_name_ar: 'أنتينال 200 مجم', quantity: 2, returned_quantity: 0, unit: 'box', line_total: 92 }],
  ...over,
}) as unknown as SaleRecord;

const view = (s: SaleRecord) => render(<AppProvider><POSReturnModal sale={s} onClose={vi.fn()} onDone={() => {}} /></AppProvider>);

describe('POSReturnModal on a credit sale', () => {
  it('says nothing leaves the drawer when nothing was paid', async () => {
    view(sale({}));
    const q = screen.getByDisplayValue('0');
    await userEvent.clear(q);
    await userEvent.type(q, '1');
    // half of a 92 bill, none of it paid: the whole 46 cancels debt
    expect(screen.getByTestId('preview-cash')).toHaveTextContent('0.00');
    expect(screen.getByTestId('preview-debt')).toHaveTextContent('46.00');
  });

  it('gives back the paid part in cash and cancels only the rest', async () => {
    view(sale({ amount_paid: 40 }));
    const q = screen.getByDisplayValue('0');
    await userEvent.clear(q);
    await userEvent.type(q, '2');
    // the full 92: 40 was paid at the counter, 52 is still debt
    expect(screen.getByTestId('preview-cash')).toHaveTextContent('40.00');
    expect(screen.getByTestId('preview-debt')).toHaveTextContent('52.00');
  });
});

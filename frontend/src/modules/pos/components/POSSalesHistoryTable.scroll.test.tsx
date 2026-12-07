import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSSalesHistoryTable } from './POSSalesHistoryTable';
import type { SaleRecord } from '@/shared/types';

const sale = (n: number) => ({
  id: n, invoice_number: `INV-${n}`, created_at: '2026-12-07T09:00:00', total_amount: 34, subtotal: 34,
  discount_amount: 0, tax_amount: 0, amount_paid: 34, change_amount: 0, payment_method: 'cash',
  status: 'completed', items: [], customer_name: '',
}) as unknown as SaleRecord;

describe('the invoice history scrolls instead of clipping (#1869)', () => {
  it('bounds the table in a wrapper that scrolls, with 40 rows', () => {
    const { container } = render(
      <AppProvider>
        <POSSalesHistoryTable sales={Array.from({ length: 40 }, (_, i) => sale(i + 1))} onViewReceipt={vi.fn()} onReturn={vi.fn()} />
      </AppProvider>,
    );
    const table = container.querySelector('table') as HTMLElement;
    expect(table).toBeTruthy();
    const wrapper = table.parentElement as HTMLElement;
    // the wrapper used to grow with the table, so nothing in the chain could scroll and 33 of 40 rows were unreachable
    expect(wrapper.className).toContain('overflow-auto');
    expect(wrapper.className).toContain('min-h-0');
    expect(wrapper.className).toContain('flex-1');
    const card = wrapper.parentElement as HTMLElement;
    expect(card.className).toContain('flex-col');
    expect(card.className).toContain('min-h-0');
  });
});

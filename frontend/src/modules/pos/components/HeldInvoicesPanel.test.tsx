import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { HeldInvoicesPanel, type HeldInvoiceRow } from '@/modules/pos/components/HeldInvoicesPanel';

const ROW: HeldInvoiceRow = {
  id: 12,
  item_count: 3,
  estimated_total: 84.5,
  customer_name: 'Sara',
  note: '',
  created_at: '2026-12-05T09:15:00',
  created_by: { id: 4, en: 'Omar', ar: 'عمر' },
  items: [
    { medicine_id: 5, quantity: 2, unit: 'box' },
    { medicine_id: 6, quantity: 1, unit: 'strip' },
  ],
};

const NAMES: Record<number, string> = { 5: 'Panadol 500mg', 6: 'Augmentin 1g' };

function renderPanel(over: Partial<React.ComponentProps<typeof HeldInvoicesPanel>> = {}) {
  const props = {
    rows: [ROW],
    nameOf: (id: number) => NAMES[id] || '',
    selectedIndex: 0,
    onSelectedIndex: vi.fn(),
    onResume: vi.fn(),
    onDiscard: vi.fn(),
    onClose: vi.fn(),
    ...over,
  };
  render(
    <AppProvider>
      <HeldInvoicesPanel {...props} />
    </AppProvider>
  );
  return props;
}

describe('HeldInvoicesPanel', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('shows what is parked: total, item count, the medicines and who parked it', async () => {
    renderPanel();
    const text = screen.getByTestId('held-panel').textContent || '';
    expect(text).toContain('EGP 84.50');
    expect(text).toContain('3 items');
    expect(text).toContain('Panadol 500mg, Augmentin 1g');
    expect(text).toContain('Sara');
    expect(text).toContain('parked by Omar');
  });

  it('marks a row whose parked total no longer holds, and leaves the others alone', () => {
    renderPanel({ rows: [ROW, { ...ROW, id: 13, estimate_stale: true }] });
    // the total on the row is still the one the customer was told: the marker is the warning, not a new number
    const stale = document.querySelector('[data-held-stale="13"]');
    expect(stale).not.toBeNull();
    expect(stale?.textContent).toContain('total moved');
    expect(document.querySelector('[data-held-stale="12"]')).toBeNull();
    expect(screen.getByTestId('held-panel').textContent).toContain('EGP 84.50');
  });

  it('resumes the cart that was clicked', async () => {
    const props = renderPanel();
    await userEvent.click(screen.getByRole('button', { name: /Resume/ }));
    expect(props.onResume).toHaveBeenCalledWith(ROW);
  });

  it('asks why before discarding, and sends the reason that was typed', async () => {
    const props = renderPanel();
    await userEvent.click(screen.getByRole('button', { name: /Delete held invoice/ }));
    const input = screen.getByLabelText('Why discard it');
    const confirm = screen.getByRole('button', { name: 'Discard' });
    expect(confirm).toBeDisabled();
    await userEvent.type(input, 'customer left without buying');
    expect(confirm).toBeEnabled();
    await userEvent.click(confirm);
    expect(props.onDiscard).toHaveBeenCalledWith(ROW, 'customer left without buying');
  });

  it('never sends an empty reason', async () => {
    const props = renderPanel();
    await userEvent.click(screen.getByRole('button', { name: /Delete held invoice/ }));
    const confirm = screen.getByRole('button', { name: 'Discard' });
    await userEvent.type(screen.getByLabelText('Why discard it'), '   ');
    expect(confirm).toBeDisabled();
    await userEvent.click(confirm);
    expect(props.onDiscard).not.toHaveBeenCalled();
  });

  it('says the till has nothing parked instead of showing an empty box', async () => {
    renderPanel({ rows: [] });
    expect(screen.getByText(/No held invoices/)).toBeInTheDocument();
  });

  it('closes on Escape', async () => {
    const props = renderPanel();
    await userEvent.type(screen.getByTestId('held-panel'), '{Escape}');
    expect(props.onClose).toHaveBeenCalled();
  });
});

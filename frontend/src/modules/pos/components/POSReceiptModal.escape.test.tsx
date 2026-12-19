import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReceiptModal } from '@/modules/pos/components/POSReceiptModal';
import { SaleRecord } from '@/shared/types';

const SALE = {
  id: 88, invoice_number: 'INV-88', total_amount: 68, amount_paid: 68, payment_method: 'cash',
  created_at: '2026-12-06T10:00:00Z',
  items: [{ id: 1, medicine_name_en: 'Panadol Extra', medicine_name_ar: 'بنادول إكسترا', quantity: 1, unit: 'box', unit_price: 68, line_total: 68 }],
} as unknown as SaleRecord;

const NEXT = { ...SALE, id: 89, invoice_number: 'INV-89' } as unknown as SaleRecord;

/** Every keydown listener the dialog puts on window, in the order it was added. */
function trackKeydownListeners() {
  const live = new Set<any>();
  const add = window.addEventListener.bind(window);
  const remove = window.removeEventListener.bind(window);
  vi.spyOn(window, 'addEventListener').mockImplementation(((type: string, fn: any, opts?: any) => {
    if (type === 'keydown') live.add(fn);
    return add(type, fn, opts);
  }) as any);
  vi.spyOn(window, 'removeEventListener').mockImplementation(((type: string, fn: any, opts?: any) => {
    if (type === 'keydown') live.delete(fn);
    return remove(type, fn, opts);
  }) as any);
  return live;
}

const view = (sale: SaleRecord | null, onClose: () => void) =>
  render(<AppProvider><POSReceiptModal sale={sale} shop={{}} onClose={onClose} /></AppProvider>);

// #1512: QC lost 3 of 16 Escape presses on the receipt that comes up from F9, all of them after the press reached
// window with the dialog on screen. The page re-renders in a burst while it reloads after a sale, and the dialog was
// re-registering its listener under each of those renders.
describe('the receipt keeps its Escape listener through parent re-renders', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    vi.restoreAllMocks();
  });

  it('holds one listener with a stable identity while the page re-renders behind it', async () => {
    const live = trackKeydownListeners();
    const onClose = vi.fn();
    const { rerender } = view(SALE, onClose);
    await waitFor(() => expect(live.size).toBe(1));
    const handler = Array.from(live)[0];

    // the post-sale burst: a fresh onClose on every render, exactly as POSPage passes it
    for (let i = 0; i < 20; i++) {
      rerender(<AppProvider><POSReceiptModal sale={SALE} shop={{}} onClose={() => onClose()} /></AppProvider>);
    }
    expect(live.size).toBe(1);
    expect(Array.from(live)[0]).toBe(handler);
  });

  it('closes on a single Escape after the parent has re-rendered many times', async () => {
    const live = trackKeydownListeners();
    const onClose = vi.fn();
    const { rerender } = view(SALE, onClose);
    await waitFor(() => expect(live.size).toBe(1));

    for (let i = 0; i < 20; i++) {
      rerender(<AppProvider><POSReceiptModal sale={SALE} shop={{}} onClose={() => onClose()} /></AppProvider>);
    }
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('calls the onClose the page handed down last, not the one from when it mounted', async () => {
    trackKeydownListeners();
    const first = vi.fn();
    const second = vi.fn();
    const { rerender } = view(SALE, first);
    await waitFor(() => expect(screen.getByRole('dialog')).toBeInTheDocument());

    rerender(<AppProvider><POSReceiptModal sale={SALE} shop={{}} onClose={second} /></AppProvider>);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(second).toHaveBeenCalledTimes(1);
    expect(first).not.toHaveBeenCalled();
  });

  it('still closes on Escape for the next sale shown in the same dialog', async () => {
    const live = trackKeydownListeners();
    const onClose = vi.fn();
    const { rerender } = view(SALE, onClose);
    await waitFor(() => expect(live.size).toBe(1));

    rerender(<AppProvider><POSReceiptModal sale={NEXT} shop={{}} onClose={onClose} /></AppProvider>);
    expect(live.size).toBe(1);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('drops the listener when the receipt closes, and takes it again for the next one', async () => {
    const live = trackKeydownListeners();
    const onClose = vi.fn();
    const { rerender } = view(SALE, onClose);
    await waitFor(() => expect(live.size).toBe(1));

    rerender(<AppProvider><POSReceiptModal sale={null} shop={{}} onClose={onClose} /></AppProvider>);
    await waitFor(() => expect(live.size).toBe(0));

    rerender(<AppProvider><POSReceiptModal sale={NEXT} shop={{}} onClose={onClose} /></AppProvider>);
    await waitFor(() => expect(live.size).toBe(1));
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

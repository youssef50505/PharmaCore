import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const PO = { id: 5, supplier_id: 7, supplier_name_en: 'Ibnsina', supplier_name_ar: 'ابن سينا', status: 'pending', total_cost: 100, created_at: '2026-11-01T10:00:00', items: [{ id: 11, medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', quantity_ordered: 10, unit_cost: 10 }] };

describe('SuppliersPage receiving a purchase order', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/purchases')) return Promise.resolve(json(200, [PO]));
      if (url.includes('/api/suppliers')) return Promise.resolve(json(200, [{ id: 7, name_en: 'Ibnsina', name_ar: 'ابن سينا' }]));
      return Promise.resolve(json(200, []));
    }));
  });

  it('does not pre-fill an invented expiry date: the pharmacist must enter the one printed on the pack', async () => {
    const user = userEvent.setup();
    render(<AppProvider><SuppliersPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /receive/i }));
    const expiry = await screen.findByLabelText('Expiry date');
    expect(expiry).toHaveValue('');
    expect(expiry).toBeRequired();
  });

  it('auto-fills batch number and expiry date when scanning a valid GS1 DataMatrix pack', async () => {
    const user = userEvent.setup();
    render(<AppProvider><SuppliersPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /receive/i }));
    const scanInput = await screen.findByLabelText('Scan GS1 2D pack barcode');
    await user.type(scanInput, '(01)06222928318676(17)280930(10)LOT2028A{enter}');
    expect(screen.getByLabelText('Batch number')).toHaveValue('LOT2028A');
    // The pack's date lands in the product's own format; the value handed to the API is still the ISO day.
    expect(screen.getByLabelText('Expiry date')).toHaveValue('30/09/2028');
    expect(screen.getByText(/GS1 applied to Panadol/i)).toBeInTheDocument();
  });

  it('blocks auto-fill and warns when scanning an expired GS1 pack', async () => {
    const user = userEvent.setup();
    render(<AppProvider><SuppliersPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /receive/i }));
    const scanInput = await screen.findByLabelText('Scan GS1 2D pack barcode');
    await user.type(scanInput, '(01)06222928318676(17)200101(10)OLDLOT{enter}');
    expect(screen.getByLabelText('Expiry date')).toHaveValue('');
    expect(screen.getByText(/scanned pack is expired/i)).toBeInTheDocument();
  });

  it('offers only the outstanding quantity for a partly received order and skips fully received lines', async () => {
    const partial = {
      ...PO,
      status: 'partial',
      items: [
        { id: 11, medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', quantity_ordered: 10, quantity_received: 4, quantity_remaining: 6, unit_cost: 10 },
        { id: 12, medicine_id: 4, medicine_name_en: 'Augmentin', medicine_name_ar: 'أوجمنتين', quantity_ordered: 5, quantity_received: 5, quantity_remaining: 0, unit_cost: 20 },
      ],
    };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/purchases')) return Promise.resolve(json(200, [partial]));
      return Promise.resolve(json(200, []));
    }));
    const user = userEvent.setup();
    render(<AppProvider><SuppliersPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /receive/i }));
    const qty = await screen.findAllByLabelText('Quantity received');
    expect(qty).toHaveLength(1);
    expect(qty[0]).toHaveValue('6');
  });

  it('receives only the lines that arrived: a 0 quantity line is left out of the request', async () => {
    const twoLines = {
      ...PO,
      status: 'partial',
      items: [
        { id: 11, medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', quantity_ordered: 10, quantity_received: 4, quantity_remaining: 6, unit_cost: 10 },
        { id: 12, medicine_id: 4, medicine_name_en: 'Augmentin', medicine_name_ar: 'أوجمنتين', quantity_ordered: 5, quantity_received: 1, quantity_remaining: 4, unit_cost: 20 },
      ],
    };
    const calls: any[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      calls.push({ url: String(url), init });
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/purchases/5/receive')) return Promise.resolve(json(200, { status: 'partial' }));
      if (url.includes('/api/purchases')) return Promise.resolve(json(200, [twoLines]));
      return Promise.resolve(json(200, []));
    }));
    const user = userEvent.setup();
    render(<AppProvider><SuppliersPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /receive/i }));
    const qty = await screen.findAllByLabelText('Quantity received');
    expect(qty).toHaveLength(2);
    await user.clear(qty[1]);
    await user.type(qty[1], '0');
    const batches = screen.getAllByLabelText('Batch number');
    const expiries = screen.getAllByLabelText('Expiry date');
    expect(expiries[1]).not.toBeRequired();  // a line that did not arrive needs no batch or expiry
    await user.type(batches[0], 'LOT-1');
    fireEvent.change(expiries[0], { target: { value: '2027-12-31' } });
    await user.click(screen.getByRole('button', { name: /confirm receipt/i }));
    const post = await waitFor(() => {
      const p = calls.find((c) => c.url.includes('/api/purchases/5/receive') && c.init?.method === 'POST');
      expect(p).toBeTruthy();
      return p;
    });
    const body = JSON.parse(post.init.body);
    expect(body.items).toHaveLength(1);
    expect(body.items[0].item_id).toBe(11);
    expect(body.items[0].quantity_received).toBe(6);
  });
});

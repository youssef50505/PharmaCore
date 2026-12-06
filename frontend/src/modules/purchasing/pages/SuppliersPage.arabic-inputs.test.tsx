import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const SUPPLIER = { id: 7, name_en: 'Ibnsina', name_ar: 'ابن سينا', balance_due: 500 };
const PO = { id: 5, supplier_id: 7, supplier_name_en: 'Ibnsina', supplier_name_ar: 'ابن سينا', status: 'pending', total_cost: 100, created_at: '2026-11-01T10:00:00', items: [{ id: 11, medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', quantity_ordered: 10, unit_cost: 10 }] };

function setup() {
  const posts: { url: string; body: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    if (init?.method === 'POST') posts.push({ url, body: JSON.parse(init.body || '{}') });
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/purchases')) return Promise.resolve(json(200, [PO]));
    if (url.includes('/api/suppliers')) return Promise.resolve(json(200, [SUPPLIER]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><SuppliersPage /></AppProvider>);
  return posts;
}

describe('SuppliersPage Arabic-Indic digit inputs', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('accepts Arabic-Indic digits in the received quantity and posts the parsed number', async () => {
    const user = userEvent.setup();
    const posts = setup();
    await user.click(await screen.findByRole('button', { name: /receive/i }));
    const qty = await screen.findByLabelText('Quantity received');
    await user.clear(qty);
    await user.type(qty, '٧');
    await user.type(screen.getByLabelText('Batch number'), 'LOT-1');  // never pre-filled (#1462)
    await user.type(screen.getByLabelText('Expiry date'), '2028-01-15');
    await user.click(screen.getByRole('button', { name: /confirm receipt/i }));
    await vi.waitFor(() => expect(posts.some((p) => p.url.includes('/receive'))).toBe(true));
    const receive = posts.find((p) => p.url.includes('/receive'))!;
    expect(receive.body.items[0].quantity_received).toBe(7);
  });

  it('refuses a non-numeric received quantity instead of posting NaN', async () => {
    const user = userEvent.setup();
    const posts = setup();
    await user.click(await screen.findByRole('button', { name: /receive/i }));
    const qty = await screen.findByLabelText('Quantity received');
    await user.clear(qty);
    await user.type(qty, 'abc');
    await user.type(screen.getByLabelText('Expiry date'), '2028-01-15');
    await user.click(screen.getByRole('button', { name: /confirm receipt/i }));
    expect(await screen.findByText(/Type a number, like 12./)).toBeInTheDocument();
    expect(posts.some((p) => p.url.includes('/receive'))).toBe(false);
  });

  it('accepts Arabic-Indic digits and the Arabic decimal mark in the supplier payment amount', async () => {
    const user = userEvent.setup();
    const posts = setup();
    await user.click(await screen.findByRole('button', { name: /suppliers & payables/i }));
    await user.click(await screen.findByRole('button', { name: /record payment/i }));
    const amount = await screen.findByLabelText('Amount');
    await user.clear(amount);
    await user.type(amount, '١٢٥٠٫٥');
    await user.click(screen.getByRole('button', { name: /confirm payment/i }));
    await vi.waitFor(() => expect(posts.some((p) => p.url.includes('/api/suppliers/payments'))).toBe(true));
    const pay = posts.find((p) => p.url.includes('/api/suppliers/payments'))!;
    expect(pay.body.amount).toBe(1250.5);
  });

  it('refuses a non-numeric payment amount instead of posting 0', async () => {
    const user = userEvent.setup();
    const posts = setup();
    await user.click(await screen.findByRole('button', { name: /suppliers & payables/i }));
    await user.click(await screen.findByRole('button', { name: /record payment/i }));
    const amount = await screen.findByLabelText('Amount');
    await user.clear(amount);
    await user.type(amount, 'abc');
    await user.click(screen.getByRole('button', { name: /confirm payment/i }));
    expect(await screen.findByText('Type the amount.')).toBeInTheDocument();
    expect(posts.some((p) => p.url.includes('/api/suppliers/payments'))).toBe(false);
  });
});

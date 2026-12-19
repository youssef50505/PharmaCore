import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SupplierPricesPanel, QuoteHint } from '@/modules/purchasing/components/SupplierPricesPanel';

const user = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const res = (s: number, b: unknown) => new Response(JSON.stringify(b), { status: s, headers: { 'content-type': 'application/json' } });
const Q = (id: number, price: number, perTablet: number | null = null, pack: number | null = 24) => ({ supplier_id: id, supplier_name_en: `Sup${id}`, supplier_name_ar: `مورد${id}`, medicine_id: 5, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', unit_price: price, lead_days: 2, min_order_qty: 10, updated_at: null, tablets_per_box: pack, unit_price_per_tablet: perTablet });
const SUPS = [{ id: 1, name_en: 'Sup1', name_ar: 'مورد1', is_active: true }, { id: 2, name_en: 'Sup2', name_ar: 'مورد2', is_active: false }];
const MEDS = [{ id: 5, name_en: 'Panadol', name_ar: 'بنادول' }] as any;

function stub() {
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
    if (url.includes('/prices/5') && init?.method === 'DELETE') return Promise.resolve(res(200, { status: 'deleted' }));
    if (url.includes('/prices') && init?.method === 'PUT') return Promise.resolve(res(200, { supplier_id: 1, created: 1, updated: 0 }));
    if (url.includes('/api/suppliers/1/prices')) return Promise.resolve(res(200, [Q(1, 25, 1.0417)]));
    if (url.includes('price-compare')) return Promise.resolve(res(200, { quotes: [Q(1, 25, 1.0417), Q(3, 30, 1.25, 24)] }));
    return Promise.resolve(res(200, []));
  }));
  return calls;
}

describe('Supplier prices', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); });

  it('lists the price list, hides inactive suppliers, saves and removes a price', async () => {
    const calls = stub();
    render(<AppProvider><SupplierPricesPanel suppliers={SUPS} medicines={MEDS} /></AppProvider>);
    expect(await screen.findByText('Panadol', { selector: 'td' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'Sup2' })).toBeNull();
    await userEvent.selectOptions(screen.getByLabelText('Medicine'), '5');
    fireEvent.change(screen.getByLabelText('Unit price'), { target: { value: '0' } });
    fireEvent.submit(screen.getByRole('button', { name: 'Save price' }).closest('form')!);
    await waitFor(() => expect(calls.some((c) => c.init?.method === 'PUT')).toBe(false));
    fireEvent.change(screen.getByLabelText('Unit price'), { target: { value: '22.5' } });
    fireEvent.submit(screen.getByRole('button', { name: 'Save price' }).closest('form')!);
    await waitFor(() => expect(calls.some((c) => c.init?.method === 'PUT')).toBe(true));
    expect(JSON.parse(calls.find((c) => c.init?.method === 'PUT')!.init.body)).toEqual({ prices: [{ medicine_id: 5, unit_price: 22.5, lead_days: 0, min_order_qty: 1 }] });
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    await userEvent.click(screen.getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(calls.some((c) => c.init?.method === 'DELETE')).toBe(true));
  });

  it('accepts Arabic-Indic digits in the price, days and minimum fields', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    const calls = stub();
    render(<AppProvider><SupplierPricesPanel suppliers={SUPS} medicines={MEDS} /></AppProvider>);
    await screen.findByText('بنادول', { selector: 'td' });
    await userEvent.selectOptions(screen.getByLabelText('الدواء'), '5');
    fireEvent.change(screen.getByLabelText('سعر الوحدة'), { target: { value: '٢٢٫٥' } });
    fireEvent.change(screen.getByLabelText('أيام التوصيل'), { target: { value: '٣' } });
    fireEvent.change(screen.getByLabelText('أقل كمية'), { target: { value: '٢' } });
    fireEvent.submit(screen.getByRole('button', { name: 'حفظ السعر' }).closest('form')!);
    await waitFor(() => expect(calls.some((c) => c.init?.method === 'PUT')).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.init?.method === 'PUT')!.init!.body))).toEqual({ prices: [{ medicine_id: 5, unit_price: 22.5, lead_days: 3, min_order_qty: 2 }] });
  });

  it('shows the per-tablet basis beside the box price, in the list and in the quote chips (#1740)', async () => {
    stub();
    render(<AppProvider><SupplierPricesPanel suppliers={SUPS} medicines={MEDS} /></AppProvider>);
    expect(await screen.findByRole('columnheader', { name: 'Per tablet' })).toBeInTheDocument();
    expect(await screen.findByText('1.0417')).toBeInTheDocument();  // 25.00 a box of 24 is not 25.00 against a 30 box
  });

  it('shows quotes under a PO line and passes the chosen price back', async () => {
    stub();
    const onUse = vi.fn();
    render(<AppProvider><QuoteHint medicineId="5" onUse={onUse} /></AppProvider>);
    // the chip carries both bases: the box price it will copy, and what one tablet of that pack costs
    const chip = await screen.findByRole('button', { name: /Sup3/ });
    expect(chip.textContent).toContain('1.250/tablet');
    expect(chip.textContent).toContain('EGP 30.00');
    await userEvent.click(await screen.findByRole('button', { name: /Sup3/ }));
    expect(onUse).toHaveBeenCalledWith(30);
  });
});

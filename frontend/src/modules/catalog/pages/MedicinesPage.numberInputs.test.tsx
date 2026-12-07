import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { MedicinesPage } from '@/modules/catalog/pages/MedicinesPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const MED = { id: 5, name_en: 'Panadol', name_ar: 'بنادول', brand_name: '', barcode: '1', category: 'General', total_stock: 10, min_stock: 2, purchase_price: 1, selling_price: 2, margin_percent: 50, is_active: true, available_quantity: 5, expired_quantity: 0, is_low_stock: false, batches: [], active_ingredient: '', storage_requirements: '', manufacturer: '' };

describe('MedicinesPage numeric fields on an Arabic keyboard', () => {
  let posts: Record<string, unknown>[];
  beforeEach(() => {
    posts = [];
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.restoreAllMocks();
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      const method = (o?.method || 'GET').toUpperCase();
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (method === 'POST' && url.includes('/api/medicines')) { posts.push(JSON.parse(String(o?.body))); return Promise.resolve(json(200, { id: 9 })); }
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
      return Promise.resolve(json(200, []));
    }));
  });

  const openAdd = async () => {
    render(<AppProvider><MedicinesPage /></AppProvider>);
    await screen.findByText('بنادول');
    fireEvent.click(screen.getByRole('button', { name: /إضافة دواء/ }));
    await screen.findByText('إضافة دواء جديد');
    return document.querySelector('.fixed.inset-0') as HTMLElement;
  };

  it('saves Arabic-Indic digits (and the Arabic decimal mark) as numbers', async () => {
    const dlg = await openAdd();
    const required = dlg.querySelectorAll('input[required]');
    fireEvent.change(required[0], { target: { value: 'TestMed' } });
    fireEvent.change(required[1], { target: { value: 'اختبار' } });
    // the money boxes open empty (#1868): the price typed here is the price that is saved
    const priceBox = (id: string) => dlg.querySelector(`[data-testid="${id}"]`) as HTMLInputElement;
    fireEvent.change(within(dlg).getAllByDisplayValue('1')[0], { target: { value: '٢' } }); // strips per box (tablets per strip also defaults to 1)
    fireEvent.change(priceBox('purchase-price'), { target: { value: '٦٥٫٥' } });
    fireEvent.change(priceBox('selling-price'), { target: { value: '٨٠' } });
    fireEvent.change(within(dlg).getByDisplayValue('15'), { target: { value: '٢٠' } });
    fireEvent.change(dlg.querySelector('[data-testid="batch-number"]') as HTMLInputElement, { target: { value: 'LOT-1' } });  // the printed lot is typed, never invented (#1462)
    fireEvent.click(within(dlg).getByRole('button', { name: /حفظ|Save/ }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].purchase_price).toBe(65.5);
    expect(posts[0].selling_price).toBe(80);
    expect(posts[0].min_stock).toBe(20);
    expect(posts[0].strips_per_box).toBe(2);
  });

  it('saves the opening quantity typed on an Arabic keyboard as that number', async () => {
    // the field is validated with parseCount (which reads Arabic-Indic digits) and then must be sent as the
    // parsed number: Number('٢٥') is NaN, and JSON turns NaN into null, so the opening stock vanished
    const dlg = await openAdd();
    const required = dlg.querySelectorAll('input[required]');
    fireEvent.change(required[0], { target: { value: 'TestMed' } });
    fireEvent.change(required[1], { target: { value: 'اختبار' } });
    // the price boxes are required and open empty (#1868), so fill them or the browser blocks the submit
    fireEvent.change(dlg.querySelector('[data-testid="purchase-price"]') as HTMLInputElement, { target: { value: '10' } });
    fireEvent.change(dlg.querySelector('[data-testid="selling-price"]') as HTMLInputElement, { target: { value: '15' } });
    fireEvent.change(within(dlg).getByDisplayValue('25'), { target: { value: '٢٥' } });
    fireEvent.change(dlg.querySelector('[data-testid="batch-number"]') as HTMLInputElement, { target: { value: 'LOT-1' } });  // the printed lot is typed, never invented (#1462)
    fireEvent.click(within(dlg).getByRole('button', { name: /حفظ|Save/ }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].initial_quantity).toBe(25);
  });

  it('rejects a price that is not digits instead of saving NaN/0', async () => {
    const dlg = await openAdd();
    const required = dlg.querySelectorAll('input[required]');
    fireEvent.change(required[0], { target: { value: 'TestMed' } });
    fireEvent.change(required[1], { target: { value: 'اختبار' } });
    fireEvent.change(dlg.querySelector('[data-testid="purchase-price"]') as HTMLInputElement, { target: { value: 'abc' } });
    // the selling box is required: a value there keeps the browser's own validation out of the way of the price check
    fireEvent.change(dlg.querySelector('[data-testid="selling-price"]') as HTMLInputElement, { target: { value: '15' } });
    fireEvent.click(within(dlg).getByRole('button', { name: /حفظ|Save/ }));
    // text that is not a number is a typo, not "unknown": the empty box is what means unknown (#1868)
    expect(await screen.findByText('اكتب السعر بالأرقام، زي 12.50.')).toBeInTheDocument();
    expect(posts).toHaveLength(0);
  });
});

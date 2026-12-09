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
    // add-form defaults: strips 1, purchase 50, selling 70, min stock 15
    fireEvent.change(within(dlg).getAllByDisplayValue('1')[0], { target: { value: '٢' } }); // strips per box (tablets per strip also defaults to 1)
    fireEvent.change(within(dlg).getByDisplayValue('50'), { target: { value: '٦٥٫٥' } });
    fireEvent.change(within(dlg).getByDisplayValue('70'), { target: { value: '٨٠' } });
    fireEvent.change(within(dlg).getByDisplayValue('15'), { target: { value: '٢٠' } });
    fireEvent.change(dlg.querySelector('[data-testid="medicine-barcode"]') as HTMLInputElement, { target: { value: '6221001000014' } });  // the number on the pack is typed, never invented (#1737)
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
    fireEvent.change(within(dlg).getByDisplayValue('25'), { target: { value: '٢٥' } });
    fireEvent.change(dlg.querySelector('[data-testid="medicine-barcode"]') as HTMLInputElement, { target: { value: '6221001000014' } });  // the number on the pack is typed, never invented (#1737)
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
    // the barcode is required and no longer pre-filled (#1737): without it the browser blocks the save and the app's
    // own price check never runs, which is what this test is about
    fireEvent.change(dlg.querySelector('[data-testid="medicine-barcode"]') as HTMLInputElement, { target: { value: '6221001000014' } });
    fireEvent.change(within(dlg).getByDisplayValue('50'), { target: { value: 'abc' } });
    fireEvent.click(within(dlg).getByRole('button', { name: /حفظ|Save/ }));
    expect(await screen.findByText('اكتب السعر بالأرقام، زي 12.50.')).toBeInTheDocument();
    expect(posts).toHaveLength(0);
  });
});

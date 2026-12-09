import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { MedicinesPage } from '@/modules/catalog/pages/MedicinesPage';
import { ean13CheckDigit, internalEan13 } from '@/modules/catalog/lib/barcode';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const MED = { id: 5, name_en: 'Panadol', name_ar: 'بنادول', brand_name: '', barcode: '6221001000014', category: 'General', total_stock: 10, min_stock: 2, purchase_price: 1, selling_price: 2, margin_percent: 50, is_active: true, available_quantity: 5, expired_quantity: 0, is_low_stock: false, batches: [], active_ingredient: '', storage_requirements: '', manufacturer: '' };

describe('The catalogue never invents a barcode (#1737)', () => {
  let posts: { url: string; body: Record<string, unknown> }[];
  beforeEach(() => {
    posts = [];
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.restoreAllMocks();
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      const method = (o?.method || 'GET').toUpperCase();
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (method === 'POST') { posts.push({ url, body: JSON.parse(String(o?.body)) }); return Promise.resolve(json(200, { id: 9 })); }
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
      return Promise.resolve(json(200, []));
    }));
  });

  it('the new-medicine form opens with an empty barcode, and the field is required', async () => {
    render(<AppProvider><MedicinesPage /></AppProvider>);
    await screen.findByText('Panadol');
    fireEvent.click(screen.getByRole('button', { name: /add medicine/i }));
    const dlg = document.querySelector('.fixed.inset-0') as HTMLElement;
    const barcode = dlg.querySelector('[data-testid="medicine-barcode"]') as HTMLInputElement;
    // a number that was never on the pack is worse than no number: it looks like the identifier and is not
    expect(barcode.value).toBe('');
    expect(barcode).toBeRequired();
  });

  it('a medicine with no barcode typed is refused before anything is posted', async () => {
    render(<AppProvider><MedicinesPage /></AppProvider>);
    await screen.findByText('Panadol');
    fireEvent.click(screen.getByRole('button', { name: /add medicine/i }));
    const dlg = document.querySelector('.fixed.inset-0') as HTMLElement;
    const required = dlg.querySelectorAll('input[required]');
    fireEvent.change(required[0], { target: { value: 'TestMed' } });
    fireEvent.change(required[1], { target: { value: 'اختبار' } });
    const lot = dlg.querySelector('[data-testid="batch-number"]') as HTMLInputElement;
    fireEvent.change(lot, { target: { value: 'LOT-1' } });
    fireEvent.click(within(dlg).getByRole('button', { name: /save/i }));
    await new Promise((r) => setTimeout(r, 50));
    expect(posts.filter((p) => p.url.includes('/api/medicines'))).toHaveLength(0);
  });

  it('the in-store code button fills a scannable code the shop can print, and it is labelled as the shop\'s own', async () => {
    render(<AppProvider><MedicinesPage /></AppProvider>);
    await screen.findByText('Panadol');
    fireEvent.click(screen.getByRole('button', { name: /add medicine/i }));
    const dlg = document.querySelector('.fixed.inset-0') as HTMLElement;
    const barcode = dlg.querySelector('[data-testid="medicine-barcode"]') as HTMLInputElement;
    fireEvent.click(within(dlg).getByRole('button', { name: /in-store code/i }));
    expect(barcode.value).toHaveLength(13);
    expect(barcode.value[0]).toBe('2');  // GS1's reserved prefix for codes a shop mints itself
    expect(Number(barcode.value[12])).toBe(ean13CheckDigit(barcode.value.slice(0, 12)));
    // the screen says what that number is, so nobody believes it is the pack's barcode
    expect(dlg.textContent).toContain("not the pack's number");
  });

  it('every generated in-store code is a valid EAN-13', () => {
    for (let i = 0; i < 1000; i++) {
      const code = internalEan13();
      expect(code).toHaveLength(13);
      expect(code.startsWith('2')).toBe(true);
      expect(Number(code[12])).toBe(ean13CheckDigit(code.slice(0, 12)));
    }
  });

  it('a barcode typed from the pack is saved as typed', async () => {
    render(<AppProvider><MedicinesPage /></AppProvider>);
    await screen.findByText('Panadol');
    fireEvent.click(screen.getByRole('button', { name: /add medicine/i }));
    const dlg = document.querySelector('.fixed.inset-0') as HTMLElement;
    const required = dlg.querySelectorAll('input[required]');
    fireEvent.change(required[0], { target: { value: 'TestMed' } });
    fireEvent.change(required[1], { target: { value: 'اختبار' } });
    fireEvent.change(dlg.querySelector('[data-testid="medicine-barcode"]') as HTMLInputElement, { target: { value: '6221001000014' } });
    fireEvent.change(dlg.querySelector('[data-testid="batch-number"]') as HTMLInputElement, { target: { value: 'LOT-2' } });
    fireEvent.click(within(dlg).getByRole('button', { name: /save/i }));
    await waitFor(() => expect(posts.filter((p) => p.url.includes('/api/medicines')).length).toBe(1));
    expect(posts[0].body.barcode).toBe('6221001000014');
  });
});

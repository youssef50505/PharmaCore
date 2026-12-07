import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { MedicinesPage } from '@/modules/catalog/pages/MedicinesPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const MED = { id: 5, name_en: 'Panadol', name_ar: 'بنادول', brand_name: '', barcode: '1', category: 'General', total_stock: 10, min_stock: 2, purchase_price: 1, selling_price: 2, margin_percent: 50, is_active: true, available_quantity: 5, expired_quantity: 0, is_low_stock: false, batches: [], active_ingredient: '', storage_requirements: '', manufacturer: '' };

describe('Catalogue forms never invent a lot number (#1462)', () => {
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

  it('New medicine: empty lot, and opening stock without one is refused', async () => {
    render(<AppProvider><MedicinesPage /></AppProvider>);
    await screen.findByText('Panadol');
    fireEvent.click(screen.getByRole('button', { name: /add medicine/i }));
    const dlg = document.querySelector('.fixed.inset-0') as HTMLElement;
    const lot = dlg.querySelector('[data-testid="batch-number"]') as HTMLInputElement;
    expect(lot.value).toBe('');
    const required = dlg.querySelectorAll('input[required]');
    fireEvent.change(required[0], { target: { value: 'TestMed' } });
    fireEvent.change(required[1], { target: { value: 'اختبار' } });
    // the price boxes open empty (#1868): type them so the only thing left to refuse is the missing lot
    fireEvent.change(dlg.querySelector('[data-testid="purchase-price"]') as HTMLInputElement, { target: { value: '10' } });
    fireEvent.change(dlg.querySelector('[data-testid="selling-price"]') as HTMLInputElement, { target: { value: '15' } });
    fireEvent.click(within(dlg).getByRole('button', { name: /save/i }));
    await new Promise((r) => setTimeout(r, 50));
    expect(posts.filter((p) => p.url.includes('/api/medicines') && !p.url.includes('batches'))).toHaveLength(0);
    fireEvent.change(lot, { target: { value: 'LOT-777' } });
    fireEvent.click(within(dlg).getByRole('button', { name: /save/i }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body.batch_number).toBe('LOT-777');
  });

  it('Add batch: the lot starts empty and is required', async () => {
    render(<AppProvider><MedicinesPage /></AppProvider>);
    await screen.findByText('Panadol');
    fireEvent.click(screen.getByTitle('Add Batch'));
    const qty = await screen.findByDisplayValue('30');  // the quantity default proves the dialog is open
    const dlg = qty.closest('form') as HTMLElement;
    const batch = dlg.querySelector('[data-testid="batch-number"]') as HTMLInputElement;
    expect(batch.value).toBe('');
    expect(batch).toBeRequired();
  });
});

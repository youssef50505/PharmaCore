import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { MedicinesPage } from '@/modules/catalog/pages/MedicinesPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const MED = { id: 5, name_en: 'Panadol', name_ar: 'بنادول', brand_name: '', barcode: '1', category: 'General', total_stock: 10, min_stock: 2, purchase_price: 1, selling_price: 2, margin_percent: 50, is_active: true };

describe('MedicinesPage writes', () => {
  let writes: { url: string; method: string }[];
  beforeEach(() => {
    writes = [];
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('confirm', () => true);
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      const method = (o?.method || 'GET').toUpperCase();
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (method !== 'GET') { writes.push({ url, method }); return new Promise((r) => setTimeout(() => r(json(200, { id: 9 })), 60)); }
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
      return Promise.resolve(json(200, []));
    }));
  });

  it('deactivating twice quickly sends one DELETE', async () => {
    render(<AppProvider><MedicinesPage /></AppProvider>);
    await screen.findByText('بنادول');
    const btn = document.querySelector('button[title*="إيقاف"], button[aria-label*="إيقاف"]') as HTMLElement | null;
    expect(btn).toBeTruthy();
    fireEvent.click(btn!);
    fireEvent.click(btn!);
    await waitFor(() => expect(writes.length).toBeGreaterThan(0));
    await new Promise((r) => setTimeout(r, 100));
    expect(writes.filter((w) => w.method === 'DELETE')).toHaveLength(1);
  });

  it('saving the new-medicine form twice sends one POST', async () => {
    const user = userEvent.setup();
    render(<AppProvider><MedicinesPage /></AppProvider>);
    await screen.findByText('بنادول');
    await user.click(screen.getAllByRole('button', { name: /إضافة|جديد/ })[0]);
    const form = document.querySelector('form') as HTMLFormElement;
    const req = Array.from(form.querySelectorAll('input[required]')) as HTMLInputElement[];
    req.forEach((i) => {
      // numeric fields parse at submit: give them real digits, names any text
      if (i.inputMode === 'decimal' || i.inputMode === 'numeric') fireEvent.change(i, { target: { value: '1' } });
      else if (i.type === 'text' || !i.type) fireEvent.change(i, { target: { value: 'x' } });
    });
    fireEvent.change(form.querySelector('[data-testid="batch-number"]') as HTMLInputElement, { target: { value: 'LOT-1' } });  // the printed lot is typed (#1462)
    fireEvent.submit(form);
    fireEvent.submit(form);
    await new Promise((r) => setTimeout(r, 120));
    expect(writes.filter((w) => w.method === 'POST')).toHaveLength(1);
  });
});

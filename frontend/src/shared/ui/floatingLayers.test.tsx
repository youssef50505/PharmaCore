import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider, useApp } from '@/shared/state/AppContext';
import { MedicinesPage } from '@/modules/catalog/pages/MedicinesPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const MED = { id: 5, name_en: 'Panadol', name_ar: 'بنادول', brand_name: '', barcode: '1', category: 'General', total_stock: 10, min_stock: 2, purchase_price: 1, selling_price: 2, margin_percent: 50, is_active: true, available_quantity: 5, expired_quantity: 0, is_low_stock: false, batches: [], active_ingredient: '', storage_requirements: '', manufacturer: '' };

// A real toast from the provider, the same stack the welcome message uses.
function ToastProbe() {
  const { notify } = useApp();
  return <button onClick={() => notify('رسالة تجريبية', 'success')}>toast</button>;
}

/** z-index of the first z-<n> class on an element, or 0 when it has none. */
function zIndexOf(el: Element): number {
  const match = String((el as HTMLElement).className).match(/\bz-(\d+)\b/);
  return match ? Number(match[1]) : 0;
}

describe('a toast never covers a dialog', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
      return Promise.resolve(json(200, []));
    }));
  });

  it('keeps every full-screen dialog above the toast layer, with a toast on screen', async () => {
    render(<AppProvider><ToastProbe /><MedicinesPage /></AppProvider>);
    fireEvent.click(await screen.findByRole('button', { name: /إضافة دواء/ }));
    // the dialog is open and a toast lands on it, the way the welcome toast landed on the Save button at 1024
    fireEvent.click(screen.getByRole('button', { name: 'toast' }));
    const toast = await screen.findByRole('status');
    await waitFor(() => expect(toast.textContent).toContain('رسالة تجريبية'));

    const overlays = Array.from(document.querySelectorAll('.fixed.inset-0'));
    expect(overlays.length).toBeGreaterThan(0);
    const toastZ = zIndexOf(toast);
    for (const overlay of overlays) {
      expect(zIndexOf(overlay), String(overlay.className)).toBeGreaterThan(toastZ);
    }
  });
});

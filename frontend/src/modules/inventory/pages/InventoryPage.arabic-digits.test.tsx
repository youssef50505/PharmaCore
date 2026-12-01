import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { InventoryPage } from '@/modules/inventory/pages/InventoryPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const BATCH = { id: 3, medicine_id: 5, branch_id: 1, batch_number: 'B1', quantity: 10, expiry_date: '2027-01-01', days_left: 30, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', branch_name_en: 'Main', branch_name_ar: 'الرئيسي', purchase_price: 1, status: 'active' };
const MOVES = [{ id: 1, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', batch_number: 'B1', movement_type: 'damage', quantity_change: -3, reason: 'x', user_name: 'u', created_at: '2026-12-01T03:00:00' }];
const OVERVIEW = { valuation: {}, batches: [BATCH], reorder_suggestions: [], movements: MOVES };

let posts: any[];
beforeEach(() => {
  posts = [];
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', 'ar');
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
    const method = (o?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (method !== 'GET') { posts.push({ url, body: JSON.parse(String(o?.body)) }); return Promise.resolve(json(200, {})); }
    if (url.includes('/api/inventory/overview')) return Promise.resolve(json(200, OVERVIEW));
    return Promise.resolve(json(200, []));
  }));
});

describe('Inventory adjust quantity in Arabic', () => {
  it('reads Arabic-Indic digits instead of snapping to 0', async () => {
    render(<AppProvider><InventoryPage /></AppProvider>);
    fireEvent.click(await screen.findByRole('button', { name: /تسوية/ }));
    const form = (await waitFor(() => { const f = document.querySelector('form'); expect(f).toBeTruthy(); return f; })) as HTMLFormElement;
    fireEvent.change(form.querySelector('select') as HTMLSelectElement, { target: { value: '3' } });
    const inputs = form.querySelectorAll('input');
    fireEvent.change(inputs[0], { target: { value: '٧' } });
    expect((inputs[0] as HTMLInputElement).value).toBe('7');
    fireEvent.change(inputs[1], { target: { value: 'سبب' } });
    fireEvent.submit(form);
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body.quantity).toBe(7);
  });

  it('shows the movement type as an Arabic label', async () => {
    render(<AppProvider><InventoryPage /></AppProvider>);
    fireEvent.click(await screen.findByRole('button', { name: /سجل الحركات/ }));
    expect(await screen.findByText('تالف / مكسور')).toBeTruthy();
    expect(screen.queryByText(/damage/i)).toBeNull();
  });
});

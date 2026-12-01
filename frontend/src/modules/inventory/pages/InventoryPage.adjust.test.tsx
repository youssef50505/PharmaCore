import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { InventoryPage } from '@/modules/inventory/pages/InventoryPage';
import { ShortageModal } from '@/modules/inventory/components/ShortageModal';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const mk = (id: number, q: number, n: string) => ({ id, medicine_id: id, branch_id: 1, batch_number: `B${id}`, quantity: q, expiry_date: '2027-01-01', medicine_name_en: n, medicine_name_ar: n, name_en: n, name_ar: n });
const OVERVIEW = { valuation: {}, batches: [mk(1, 10, 'Panadol'), mk(2, 4, 'Cataflam')], reorder_suggestions: [], movements: [] };

let posts: any[];
async function open(lang: 'en' | 'ar') {
  posts = [];
  localStorage.clear(); localStorage.setItem('pharmacore_lang', lang); localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
    const method = (o?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (method !== 'GET') { posts.push({ url, body: o?.body ? JSON.parse(String(o.body)) : null }); return Promise.resolve(json(200, {})); }
    if (url.includes('/api/inventory/overview')) return Promise.resolve(json(200, OVERVIEW));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><InventoryPage /></AppProvider>);
  await userEvent.click(await screen.findByRole('button', { name: /Adjust \/ Damage \/ Return|تسوية \/ تالف \/ مرتجع/ }));
}

describe('inventory adjust form', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('accepts Arabic-Indic digits in the quantity and posts the parsed number', async () => {
    await open('en');
    await userEvent.selectOptions((await screen.findAllByRole('combobox'))[0], '1');
    const boxes = screen.getAllByRole('textbox');
    const qty = boxes[0] as HTMLInputElement;
    await userEvent.clear(qty);
    await userEvent.type(qty, '٧');
    await userEvent.type(boxes[1], 'crushed box');
    await userEvent.click(screen.getByRole('button', { name: /Apply Stock Adjustment/ }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].url).toContain('/api/inventory/adjust');
    expect(posts[0].body.quantity).toBe(7);
  });

  it('refuses a blank quantity instead of posting NaN', async () => {
    await open('en');
    await userEvent.selectOptions((await screen.findAllByRole('combobox'))[0], '1');
    const boxes = screen.getAllByRole('textbox');
    const qty = boxes[0] as HTMLInputElement;
    await userEvent.clear(qty);
    await userEvent.type(boxes[1], 'x');
    await userEvent.click(screen.getByRole('button', { name: /Apply Stock Adjustment/ }));
    await new Promise((r) => setTimeout(r, 200));
    expect(posts).toHaveLength(0);
  });

  it('shows Arabic labels in Arabic mode, no raw English', async () => {
    await open('ar');
    expect(screen.queryByText(/Select Medicine Batch/)).toBeNull();
    expect(screen.queryByText(/-- Choose Batch --/)).toBeNull();
    expect(screen.getByText(/اختار تشغيلة الدواء/)).toBeInTheDocument();
  });
});

describe('shortage modal quantity', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('accepts Arabic-Indic digits and posts the parsed quantity', async () => {
    posts = [];
    localStorage.clear(); localStorage.setItem('pharmacore_lang', 'en'); localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      const method = (o?.method || 'GET').toUpperCase();
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (method !== 'GET') { posts.push({ url, body: o?.body ? JSON.parse(String(o.body)) : null }); return Promise.resolve(json(200, {})); }
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><ShortageModal onClose={() => {}} /></AppProvider>);
    await userEvent.type(await screen.findByLabelText(/Item name/), 'Panadol');
    const qty = screen.getByLabelText(/Requested quantity/) as HTMLInputElement;
    await userEvent.clear(qty);
    await userEvent.type(qty, '٣');
    await userEvent.click(screen.getByRole('button', { name: /Log|تسجيل|Save|Add/i }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].url).toContain('/api/shortages');
    expect(posts[0].body.requested_qty).toBe(3);
  });
});

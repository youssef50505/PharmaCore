import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AppProvider } from '../context/AppContext';
import { ExpirationsPage } from './ExpirationsPage';

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const BATCH = { id: 3, medicine_id: 5, batch_number: 'B1', quantity: 4, expiry_date: '2026-01-01', days_to_expiry: -300, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', name_en: 'Panadol', name_ar: 'بنادول', value: 10, supplier_name: 'S' };

describe('Expirations actions', () => {
  let writes: string[];
  beforeEach(() => {
    writes = [];
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('confirm', () => true);
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      const method = (o?.method || 'GET').toUpperCase();
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (method !== 'GET') { writes.push(url); return new Promise((r) => setTimeout(() => r(json(200, {})), 60)); }
      if (url.includes('/api/expirations')) return Promise.resolve(json(200, { counts: { expired: 1 }, buckets: { expired: [BATCH], critical_30: [], warning_90: [], safe: [] } }));
      return Promise.resolve(json(200, []));
    }));
  });

  it('clicking "return to supplier" twice sends one request (a second credit would be wrong)', async () => {
    render(<AppProvider><ExpirationsPage /></AppProvider>);
    const btn = await screen.findByTitle(/supplier/i).catch(() => null) || (await screen.findAllByRole('button')).find((b) => /return/i.test(b.textContent || '') || /supplier/i.test(b.getAttribute('title') || ''))!;
    fireEvent.click(btn);
    fireEvent.click(btn);
    await new Promise((r) => setTimeout(r, 120));
    expect(writes.filter((u) => u.includes('/api/expirations/3/action'))).toHaveLength(1);
  });
});

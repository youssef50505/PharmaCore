import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { AdvancesPage } from '@/modules/hr/pages/AdvancesPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const keyOf = (init: any) => String(new Headers(init.headers).get('Idempotency-Key'));

// The network drops after the server saved the advance; the owner taps Record again. Same key, so no second advance.
describe('AdvancesPage retry after a dropped connection', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
  });
  it('reuses the Idempotency-Key when Record advance is tapped again after a network failure', async () => {
    const writes: any[] = [];
    let failed = false;
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.endsWith('/api/advances') && init?.method === 'POST') {
        writes.push({ url, init });
        if (!failed) { failed = true; return Promise.reject(new TypeError('Failed to fetch')); }
        return Promise.resolve(json(200, {}));
      }
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/advances/balances')) return Promise.resolve(json(200, { employees: [], total_outstanding: 0 }));
      if (url.includes('/api/advances')) return Promise.resolve(json(200, { advances: [] }));
      if (url.includes('/api/users')) return Promise.resolve(json(200, [{ id: 5, full_name_en: 'Mona', full_name_ar: 'منى', is_active: true }]));
      return Promise.resolve(json(200, []));
    }));
    const u = userEvent.setup();
    render(<AppProvider><AdvancesPage /></AppProvider>);
    await u.selectOptions(await screen.findByLabelText('Employee'), '5');
    await u.type(screen.getByLabelText('Amount'), '600');
    await u.click(screen.getByRole('button', { name: /Record advance/i }));
    await waitFor(() => expect(writes).toHaveLength(1));
    await waitFor(() => expect(screen.getByRole('button', { name: /Record advance/i })).toBeEnabled());
    await u.click(screen.getByRole('button', { name: /Record advance/i }));
    await waitFor(() => expect(writes).toHaveLength(2));
    expect(keyOf(writes[1].init)).toBe(keyOf(writes[0].init));
  });
});

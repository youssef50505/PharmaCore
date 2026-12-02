import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };
const SARA = { id: 7, code: '7', name_en: 'Sara', name_ar: 'سارة', phone: '01110000007', address: '2 Palm St' };

describe('POSPage recent customers strip', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  function stub(recent: unknown) {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/customers/recent')) return Promise.resolve(json(200, recent));
      if (url.includes('/api/customers')) return Promise.resolve(json(200, [SARA]));
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, []));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      return Promise.resolve(json(200, []));
    }));
  }

  it('shows recent buyers as chips and picks one on click', async () => {
    stub([SARA]);
    render(<AppProvider><POSPage /></AppProvider>);
    const chip = await screen.findByRole('button', { name: 'Sara' });
    expect(screen.getByTestId('recent-customers')).toBeInTheDocument();
    await userEvent.click(chip);
    // the customer field now shows the picked customer and the strip hides
    expect((await screen.findAllByDisplayValue(/Sara/)).length).toBeGreaterThan(0);
    expect(screen.queryByTestId('recent-customers')).toBeNull();
  });

  it('stays hidden when nobody bought yet', async () => {
    stub([]);
    render(<AppProvider><POSPage /></AppProvider>);
    await screen.findByPlaceholderText('Customer: no. / name / phone (Alt+C)');
    expect(screen.queryByTestId('recent-customers')).toBeNull();
  });

  it('stays hidden when the recent endpoint fails', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/customers/recent')) return Promise.resolve(json(500, { detail: 'down' }));
      if (url.includes('/api/customers')) return Promise.resolve(json(200, [SARA]));
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, []));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><POSPage /></AppProvider>);
    await screen.findByPlaceholderText('Customer: no. / name / phone (Alt+C)');
    expect(screen.queryByTestId('recent-customers')).toBeNull();
  });
});

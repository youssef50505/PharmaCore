import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json } from '@/test/helpers';

const ADMIN = {
  id: 1,
  username: 'admin',
  full_name_en: 'Owner',
  full_name_ar: 'المدير',
  role: 'admin',
  branch_id: 1,
  branch_name_en: 'Main',
  branch_name_ar: 'الرئيسي',
  email: 'a@b.c',
  permissions: { pages: ['pos'] },
};

const MED = {
  id: 5,
  name_en: 'Panadol 500mg',
  name_ar: 'بنادول ٥٠٠',
  barcode: '6221001',
  price: 10,
  cost_price: 7,
  stock: 100,
  units_per_box: 20,
  strips_per_box: 2,
};

// The till restored an invoice from its draft, so a basket is on screen when the interaction check runs.
const DRAFT = {
  tabs: [{ id: 't1', snap: { cart: [{ lid: 'l1', medicine: MED, boxes: 1, strips: 0, tabs: 0, discount: 0 }] } }],
  activeTab: 't1',
};

describe('POSPage clinical safety check that cannot run', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_pos_tabs_v2', JSON.stringify(DRAFT));
  });

  function stub(clinical: () => Promise<Response>) {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
        if (url.includes('/api/clinical/check')) return clinical();
        if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
        if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
        if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
        return Promise.resolve(json(200, []));
      })
    );
  }

  it('says the interaction check could not run instead of showing a clean basket', async () => {
    stub(() => Promise.resolve(json(500, { detail: 'down' })));
    render(
      <AppProvider>
        <POSPage />
      </AppProvider>
    );
    expect(await screen.findByTestId('clinical-check-failed')).toBeInTheDocument();
    expect(screen.getByText(/could not run/i)).toBeInTheDocument();
  });

  it('says nothing extra when the check runs and finds no interaction', async () => {
    stub(() => Promise.resolve(json(200, { alerts: [] })));
    render(
      <AppProvider>
        <POSPage />
      </AppProvider>
    );
    await new Promise((r) => setTimeout(r, 500));
    expect(screen.queryByTestId('clinical-check-failed')).toBeNull();
  });
});

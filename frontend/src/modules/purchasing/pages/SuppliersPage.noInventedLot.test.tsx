import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const PO = { id: 5, supplier_id: 7, supplier_name_en: 'Ibnsina', supplier_name_ar: 'ابن سينا', status: 'pending', total_cost: 100, created_at: '2026-11-01T10:00:00', items: [{ id: 11, medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', quantity_ordered: 10, unit_cost: 10 }] };

describe('Receive never invents a lot number (#1462)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/purchases')) return Promise.resolve(json(200, [PO]));
      return Promise.resolve(json(200, []));
    }));
  });

  it('opens with an empty, required batch number', async () => {
    const user = userEvent.setup();
    render(<AppProvider><SuppliersPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /receive/i }));
    const lot = await screen.findByLabelText('Batch number');
    expect(lot).toHaveValue('');
    expect(lot).toBeRequired();
  });
});

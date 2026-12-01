import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { BranchesPage } from '@/modules/platform/pages/BranchesPage';
import { json } from '@/test/helpers';

// Ids that are not 1 and 2 on purpose: the form must default to branches that exist.
const BRANCHES = [
  { id: 10, name_en: 'Maadi', name_ar: 'المعادي', code: 'BR-10', address: '', phone: '', manager_name: '', is_main: true, is_active: true, total_sales: 0, active_stock_units: 0 },
  { id: 20, name_en: 'Nasr', name_ar: 'نصر', code: 'BR-20', address: '', phone: '', manager_name: '', is_main: false, is_active: true, total_sales: 0, active_stock_units: 0 },
];
const ADMIN = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 10, branch_name_en: 'Maadi', branch_name_ar: 'المعادي', email: '', permissions: { pages: ['branches'] } };

describe('BranchesPage stock transfer form', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('sends the branches shown in the form, and clears the form after a successful transfer', async () => {
    const posted: any[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/branches/transfers')) {
        if (init?.method === 'POST') { posted.push(JSON.parse(String(init.body))); return Promise.resolve(json(200, { transfer_number: 'T-1' })); }
        return Promise.resolve(json(200, []));
      }
      if (url.includes('/api/branches')) return Promise.resolve(json(200, BRANCHES));
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [{ id: 3, name_en: 'Panadol', name_ar: 'بنادول' }]));
      return Promise.resolve(json(200, []));
    }));
    const user = userEvent.setup();
    render(<AppProvider><BranchesPage /></AppProvider>);
    const med = await screen.findByLabelText('Medicine');
    await screen.findByRole('option', { name: 'Panadol' });
    await user.selectOptions(med, '3');
    await user.type(screen.getByPlaceholderText('Transfer notes'), 'urgent');
    await user.click(screen.getByRole('button', { name: /transfer/i }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ from_branch_id: 10, to_branch_id: 20, medicine_id: 3, notes: 'urgent' });
    await waitFor(() => expect(screen.getByLabelText('Medicine')).toHaveValue(''));
    expect(screen.getByPlaceholderText('Transfer notes')).toHaveValue('');
  });

  it('accepts the transfer quantity in Arabic-Indic digits and rejects junk', async () => {
    const posted: any[] = [];
    localStorage.setItem('pharmacore_lang', 'ar');
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/branches/transfers')) {
        if (init?.method === 'POST') { posted.push(JSON.parse(String(init.body))); return Promise.resolve(json(200, { transfer_number: 'T-2' })); }
        return Promise.resolve(json(200, []));
      }
      if (url.includes('/api/branches')) return Promise.resolve(json(200, BRANCHES));
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [{ id: 3, name_en: 'Panadol', name_ar: 'بنادول' }]));
      return Promise.resolve(json(200, []));
    }));
    const user = userEvent.setup();
    render(<AppProvider><BranchesPage /></AppProvider>);
    const med = await screen.findByLabelText('الدواء');
    await screen.findByRole('option', { name: 'بنادول' });
    await user.selectOptions(med, '3');
    const qty = screen.getByLabelText('الكمية');
    await user.clear(qty);
    await user.type(qty, '١٢');
    await user.click(screen.getByRole('button', { name: /تنفيذ التحويل/ }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0].quantity).toBe(12);

    // junk never reaches the server
    await user.clear(screen.getByLabelText('الكمية'));
    await user.type(screen.getByLabelText('الكمية'), 'abc');
    await user.selectOptions(screen.getByLabelText('الدواء'), '3');
    await user.click(screen.getByRole('button', { name: /تنفيذ التحويل/ }));
    expect(await screen.findByText('اكتب رقم، زي 12.')).toBeInTheDocument();
    expect(posted).toHaveLength(1);
  });
});

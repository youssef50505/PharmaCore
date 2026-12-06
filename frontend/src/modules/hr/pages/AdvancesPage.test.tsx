import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { AdvancesPage } from '@/modules/hr/pages/AdvancesPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const ADV = {
  id: 9, user_id: 5, user_name_ar: 'منى', user_name_en: 'Mona', amount: 600, advance_date: '2026-03-10', note: 'سلفة', installments: 2, status: 'active', outstanding: 600,
  schedule: [{ id: 1, period: '2026-03', amount: 300, status: 'due', skip_reason: '' }, { id: 2, period: '2026-04', amount: 300, status: 'due', skip_reason: '' }],
};

describe('AdvancesPage', () => {
  let calls: { url: string; init?: RequestInit }[] = [];
  beforeEach(() => {
    calls = [];
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      calls.push({ url, init });
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/advances/balances')) return Promise.resolve(json(200, { employees: [{ user_id: 5, name_ar: 'منى', name_en: 'Mona', advances: 1, outstanding: 600 }], total_outstanding: 600 }));
      if (url.includes('/api/advances') && init?.method === 'POST') return Promise.resolve(json(200, ADV));
      if (url.includes('/api/advances')) return Promise.resolve(json(200, { advances: [ADV] }));
      if (url.includes('/api/users')) return Promise.resolve(json(200, [{ id: 5, full_name_en: 'Mona', full_name_ar: 'منى', is_active: true }]));
      return Promise.resolve(json(200, []));
    }));
  });

  it('shows balances and the installment schedule, and creates an advance with the chosen installments', async () => {
    const user = userEvent.setup();
    render(<AppProvider><AdvancesPage /></AppProvider>);
    expect(await screen.findByTestId('advance-card')).toBeInTheDocument();
    expect(screen.getAllByText(/2026-0[34]/).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByRole('button', { name: /Record advance/i })).toBeDisabled();

    await user.selectOptions(screen.getByLabelText('Employee'), '5');
    await user.type(screen.getByLabelText('Amount'), '600');
    const inst = screen.getByLabelText('Installments');
    await user.clear(inst);
    await user.type(inst, '2');
    await user.click(screen.getByRole('button', { name: /Record advance/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/api/advances') && c.init?.method === 'POST')).toBe(true));
    const post = calls.find((c) => c.url.endsWith('/api/advances') && c.init?.method === 'POST')!;
    expect(JSON.parse(String(post.init!.body))).toMatchObject({ user_id: 5, amount: 600, installments: 2 });
  });

  it('accepts Arabic-Indic digits and refuses a fractional or too-large installment count', async () => {
    const user = userEvent.setup();
    render(<AppProvider><AdvancesPage /></AppProvider>);
    await screen.findByTestId('advance-card');
    await user.selectOptions(screen.getByLabelText('Employee'), '5');
    await user.type(screen.getByLabelText('Amount'), '٦٠٠٫٥');
    const inst = screen.getByLabelText('Installments');
    await user.clear(inst);
    await user.type(inst, '٣');
    expect(screen.getByRole('button', { name: /Record advance/i })).toBeEnabled();
    await user.click(screen.getByRole('button', { name: /Record advance/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/api/advances') && c.init?.method === 'POST')).toBe(true));
    const post = calls.find((c) => c.url.endsWith('/api/advances') && c.init?.method === 'POST')!;
    expect(JSON.parse(String(post.init!.body))).toMatchObject({ amount: 600.5, installments: 3 });
    await user.clear(inst);
    await user.type(inst, '2.5');
    expect(screen.getByRole('button', { name: /Record advance/i })).toBeDisabled();
    await user.clear(inst);
    await user.type(inst, '61');
    expect(screen.getByRole('button', { name: /Record advance/i })).toBeDisabled();
  });

  it('sends the way the money left: the drawer by default and the bank when the owner picks it', async () => {
    const user = userEvent.setup();
    render(<AppProvider><AdvancesPage /></AppProvider>);
    await screen.findByTestId('advance-card');
    await user.selectOptions(screen.getByLabelText('Employee'), '5');
    await user.type(screen.getByLabelText('Amount'), '600');
    expect(screen.getByLabelText('Paid from')).toHaveValue('cash');
    await user.selectOptions(screen.getByLabelText('Paid from'), 'bank_transfer');
    await user.click(screen.getByRole('button', { name: /Record advance/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/api/advances') && c.init?.method === 'POST')).toBe(true));
    const post = calls.find((c) => c.url.endsWith('/api/advances') && c.init?.method === 'POST')!;
    expect(JSON.parse(String(post.init!.body))).toMatchObject({ user_id: 5, amount: 600, payment_method: 'bank_transfer' });
  });

  it('asks for the reason it cancels with, and sends it so the audit log keeps it', async () => {
    const user = userEvent.setup();
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const promptSpy = vi.spyOn(window, 'prompt').mockReturnValue('left the company');
    render(<AppProvider><AdvancesPage /></AppProvider>);
    await screen.findByTestId('advance-card');
    await user.click(screen.getByRole('button', { name: /Cancel advance/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/api/advances/9/cancel'))).toBe(true));
    const post = calls.find((c) => c.url.endsWith('/api/advances/9/cancel'))!;
    expect(JSON.parse(String(post.init!.body))).toMatchObject({ reason: 'left the company' });
    confirmSpy.mockRestore();
    promptSpy.mockRestore();
  });
});

import React from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { AppProvider } from '../context/AppContext';
import { BranchesPage } from './BranchesPage';

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

const branches = [
  { id: 1, name_en: 'Main', name_ar: 'الرئيسي', code: 'BR-1', address: '', phone: '', manager_name: '', is_main: true, total_sales: 0, active_stock_units: 0 },
  { id: 2, name_en: 'Maadi', name_ar: 'المعادي', code: 'BR-2', address: '', phone: '', manager_name: '', is_main: false, total_sales: 0, active_stock_units: 0 },
];

function setup(lang: 'en' | 'ar') {
  const user = {
    id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1,
    branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['branches'] },
  };
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/branches/transfers')) return Promise.resolve(json(200, []));
    if (url.includes('/api/branches')) return Promise.resolve(json(200, branches));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, []));
    return Promise.resolve(json(200, []));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', lang);
  render(<AppProvider><BranchesPage /></AppProvider>);
}

describe('BranchesPage', () => {
  beforeEach(() => localStorage.clear());

  it('names the transfer form controls accessibly in English', async () => {
    setup('en');
    await waitFor(() => expect(screen.getByLabelText('From Branch')).toBeInTheDocument());
    expect(screen.getByLabelText('To Branch')).toBeInTheDocument();
    expect(screen.getByLabelText('Medicine')).toBeInTheDocument();
  });

  it('renders Arabic labels in AR mode', async () => {
    setup('ar');
    await waitFor(() => expect(screen.getByLabelText('من فرع')).toBeInTheDocument());
    expect(screen.getByLabelText('إلى فرع')).toBeInTheDocument();
    expect(screen.getByText('المرجع')).toBeInTheDocument();
    expect(screen.getByText('لا توجد تحويلات بين الفروع حتى الآن.')).toBeInTheDocument();
  });

  it('shows an Arabic empty state for transfers once loaded', async () => {
    setup('ar');
    expect(await screen.findByText('لا توجد تحويلات بين الفروع حتى الآن.')).toBeInTheDocument();
  });

  it('shows a skeleton while transfers load', async () => {
    setup('ar');
    expect(screen.getAllByRole('status', { name: 'جاري تحميل التحويلات' }).length).toBeGreaterThan(0);
    await screen.findByText('لا توجد تحويلات بين الفروع حتى الآن.');
  });

  it('blocks a transfer to the same branch with an Arabic hint', async () => {
    setup('ar');
    const to = await screen.findByLabelText('إلى فرع');
    const from = screen.getByLabelText('من فرع');
    fireEvent.change(to, { target: { value: String((from as HTMLSelectElement).value) } });
    expect(await screen.findByText('اختار فرعين مختلفين للتحويل.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /تنفيذ التحويل/ })).toBeDisabled();
  });
});

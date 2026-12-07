import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { InsurancePage } from '@/modules/finance/pages/InsurancePage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const CO = { id: 5, name_en: 'MedLife', name_ar: 'ميدلايف', kind: 'insurer', phone: '0100', contact_person: 'Sara', default_coverage_pct: 80, notes: '', is_active: true };
const STMT = { company: CO, lines: [{ claim_id: 1, sale_id: 7, invoice_number: 'INV-7', date: '2026-11-20T10:00:00', customer: 'Mona', member_no: 'M1', invoice_total: 200, coverage_pct: 80, company_share: 160, reversed: 0, settled: 0, outstanding: 160 }], totals: { opening: 0, claimed: 160, reversed: 0, settled: 0, closing: 160, outstanding: 160 }, settlements: [] };

const currentMonth = () => {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  const month = `${now.getFullYear()}-${pad(now.getMonth() + 1)}`;
  return { from: `${month}-01`, to: `${month}-${pad(new Date(now.getFullYear(), now.getMonth() + 1, 0).getDate())}` };
};

/** The statement the pharmacy hands the insurer: the button asks the server for the same period the screen shows. */
describe('InsurancePage statement PDF', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (String(url).includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (String(url).includes('/statement.pdf')) return Promise.resolve({
        ok: true, status: 200,
        headers: { get: () => 'attachment; filename="insurance-5-statement.pdf"' },
        blob: async () => new Blob([new Uint8Array([37, 80, 68, 70])], { type: 'application/pdf' }),
      } as any);
      if (String(url).includes('/statement')) return Promise.resolve(json(200, STMT));
      if (String(url).includes('/api/insurance/companies')) return Promise.resolve(json(200, [CO]));
      return Promise.resolve(json(200, []));
    }));
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() }));
    HTMLAnchorElement.prototype.click = vi.fn();
  });

  const open = async () => {
    render(<AppProvider><InsurancePage /></AppProvider>);
    await userEvent.click(await screen.findByRole('button', { name: 'كشف الحساب' }));
    expect(await screen.findByText('INV-7')).toBeInTheDocument();
  };

  it('downloads the company statement as a PDF for the current month when no period was chosen', async () => {
    await open();
    await userEvent.click(screen.getByTestId('download-insurance-statement-pdf'));
    const month = currentMonth();
    await waitFor(() => {
      const called = vi.mocked(fetch).mock.calls.map(([url]) => String(url)).find((u) => u.includes('/api/insurance/companies/5/statement.pdf'));
      expect(called).toBeTruthy();
      expect(called).toContain(`from=${month.from}`);
      expect(called).toContain(`to=${month.to}`);
      expect(called).toContain('lang=ar');
    });
    // the screen moves to the same month, so the paper and the page can never disagree
    await waitFor(() => {
      const statement = vi.mocked(fetch).mock.calls.map(([url]) => String(url)).find((u) => u.includes('/statement?'));
      expect(statement).toContain(`from=${month.from}`);
    });
  });

  it('sends the period the user picked to both the screen and the PDF', async () => {
    await open();
    fireEvent.change(screen.getByLabelText('من'), { target: { value: '2026-11-01' } });
    fireEvent.change(screen.getByLabelText('إلى'), { target: { value: '2026-11-30' } });
    await waitFor(() => {
      const urls = vi.mocked(fetch).mock.calls.map(([url]) => String(url));
      expect(urls.some((u) => u.includes('/statement?') && u.includes('from=2026-11-01') && u.includes('to=2026-11-30'))).toBe(true);
    });
    await userEvent.click(screen.getByTestId('download-insurance-statement-pdf'));
    await waitFor(() => {
      const urls = vi.mocked(fetch).mock.calls.map(([url]) => String(url));
      expect(urls.some((u) => u.includes('/statement.pdf') && u.includes('from=2026-11-01') && u.includes('to=2026-11-30'))).toBe(true);
    });
  });

  it('tells the pharmacist when the export guard refuses instead of failing silently', async () => {
    vi.mocked(fetch).mockImplementation(((url: string) => {
      if (String(url).includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (String(url).includes('/statement.pdf')) return Promise.resolve({
        ok: false, status: 429,
        headers: { get: () => null },
        json: async () => ({ detail: 'Too many exports, try again shortly.' }),
      } as any);
      if (String(url).includes('/statement')) return Promise.resolve(json(200, STMT));
      if (String(url).includes('/api/insurance/companies')) return Promise.resolve(json(200, [CO]));
      return Promise.resolve(json(200, []));
    }) as any);
    await open();
    await userEvent.click(screen.getByTestId('download-insurance-statement-pdf'));
    expect(await screen.findByText(/Too many exports|التحميل فشل/)).toBeInTheDocument();
  });
});

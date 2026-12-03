import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { EInvoicePanel } from '@/modules/finance/components/EInvoicePanel';
import { json } from '@/test/helpers';

const user = (role: string) => ({
  id: 1, username: role, full_name_en: 'Owner', full_name_ar: 'المدير', role,
  branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c',
});
const STATUS = { configured: true, enabled: true, missing: [], queue: { counts: { invalid: 1 }, at_risk: 0, deadline_hours: 24 } };
const QUEUE = { items: [{ id: 1, receipt_number: 'R-1', status: 'invalid', kind: 'sale', attempts: 2, last_error: 'bad tax id' }] };

const stub = (role: string) => {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user(role)));
    if (url.includes('/api/einvoice/status')) return Promise.resolve(json(200, STATUS));
    if (url.includes('/api/einvoice/queue')) return Promise.resolve(json(200, QUEUE));
    return Promise.resolve(json(200, {}));
  }));
};

describe('EInvoicePanel owner-only actions', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('gives the legacy "owner" account the run-now and re-issue buttons the API allows it', async () => {
    stub('owner');
    render(<AppProvider><EInvoicePanel /></AppProvider>);
    expect(await screen.findByRole('button', { name: /run now/i })).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: /re-issue/i })).toBeInTheDocument();
  });

  it('still hides both buttons from a pharmacist', async () => {
    stub('pharmacist');
    render(<AppProvider><EInvoicePanel /></AppProvider>);
    expect(await screen.findByText(/R-1/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /run now/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /re-issue/i })).not.toBeInTheDocument();
  });
});

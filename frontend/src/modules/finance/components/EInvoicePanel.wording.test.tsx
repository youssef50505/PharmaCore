import React from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { EInvoicePanel } from '@/modules/finance/components/EInvoicePanel';
import { json } from '@/test/helpers';

// #2199: ETA accepted the submission for review; it did not accept the invoice. The screen must not say "sent".
const admin = { id: 1, username: 'owner', full_name_en: 'O', full_name_ar: 'م', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['finance'] } };

function setup(lang = 'en') {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, { ...admin }));
    if (url.includes('/api/einvoice/status')) {
      return Promise.resolve(json(200, {
        configured: true, enabled: true, missing: [],
        queue: { counts: { submitted: 4, valid: 1 }, at_risk: 0, deadline_hours: 24 },
      }));
    }
    if (url.includes('/api/einvoice/queue/')) return Promise.resolve(json(200, { id: 7, status: 'submitted' }));
    if (url.includes('/api/einvoice/queue')) {
      return Promise.resolve(json(200, { items: [{ id: 7, kind: 'sale', receipt_number: 'R-7', status: 'submitted', attempts: 1, last_error: '' }] }));
    }
    return Promise.resolve(json(200, {}));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', lang);
  render(<AppProvider><EInvoicePanel /></AppProvider>);
}

describe('the submitted state is named for what it is (#2199)', () => {
  beforeEach(() => localStorage.clear());

  it('says submitted for review, and never says the invoice was sent', async () => {
    setup('en');
    await waitFor(() => expect(screen.getByText('R-7')).toBeInTheDocument());
    expect(screen.getAllByText(/Submitted for review/).length).toBeGreaterThan(0);
    expect(screen.queryByText(/\bSent\b/)).not.toBeInTheDocument();
  });

  it('carries the same meaning in Arabic', async () => {
    setup('ar');
    await waitFor(() => expect(screen.getAllByText(/اتبعتت للفحص/).length).toBeGreaterThan(0));
    expect(screen.queryByText(/اتبعت وبنستنى/)).not.toBeInTheDocument();
  });
});

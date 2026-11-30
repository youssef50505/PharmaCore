import React from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { EInvoicePanel } from '@/modules/finance/components/EInvoicePanel';
import { json } from '@/test/helpers';

const admin = { id: 1, username: 'owner', full_name_en: 'O', full_name_ar: 'م', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['finance'] } };

function setup(role = 'admin') {
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push(`${init?.method || 'GET'} ${url}`);
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, { ...admin, role }));
    if (url.includes('/api/einvoice/status')) return Promise.resolve(json(200, { configured: false, enabled: true, missing: ['rin'], queue: { counts: { invalid: 1, valid: 3 }, at_risk: 2, deadline_hours: 24 } }));
    if (url.includes('/api/einvoice/queue/') ) return Promise.resolve(json(200, { id: 7, status: 'queued' }));
    if (url.includes('/api/einvoice/queue')) return Promise.resolve(json(200, { items: [{ id: 7, kind: 'sale', receipt_number: 'R-7', status: 'invalid', attempts: 2, last_error: 'bad tax code' }] }));
    return Promise.resolve(json(200, {}));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'en');
  render(<AppProvider><EInvoicePanel /></AppProvider>);
  return calls;
}

describe('EInvoicePanel', () => {
  beforeEach(() => localStorage.clear());

  it('shows setup problems, receipts at risk and the rejected receipt with its error', async () => {
    setup();
    await waitFor(() => expect(screen.getByText('R-7')).toBeInTheDocument());
    expect(screen.getByText(/Missing: rin/)).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('2 receipt(s) are close to the 24 h limit');
    expect(screen.getByText('bad tax code')).toBeInTheDocument();
  });

  it('lets the owner re-issue a rejected receipt', async () => {
    const calls = setup();
    const btn = await screen.findByRole('button', { name: 'Re-issue' });
    fireEvent.click(btn);
    await waitFor(() => expect(calls.some((c) => c.startsWith('POST') && c.includes('/api/einvoice/queue/7/reissue'))).toBe(true));
  });

  it('hides the action buttons from a non-owner', async () => {
    setup('shift_manager');
    await waitFor(() => expect(screen.getByText('R-7')).toBeInTheDocument());
    expect(screen.queryByRole('button', { name: 'Re-issue' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Run now' })).toBeNull();
  });
});

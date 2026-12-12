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
    if (url.includes('/api/eptts/events?status=pending')) return Promise.resolve(json(200, { items: [
      { id: 41, type: 'dispense', gtin: '06212345678903', serial: 'SER1', batch: 'B1', units: 1, status: 'pending', occurred_at: '2026-12-06T10:00:00' },
      { id: 42, type: 'return', gtin: '06212345678903', serial: 'SER2', batch: 'B1', units: 1, status: 'pending', occurred_at: '2026-12-06T11:00:00' },
    ] }));
    if (url.includes('/api/eptts/events/exported')) return Promise.resolve(json(200, { marked: 2 }));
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

  // Pins a product decision (the EPTTS endpoint is kept and wired, not deleted): the pending pack events are
  // closed from this screen, and the POST carries the ids that are on screen, nothing else.
  it('closes the EPTTS outbox from the ETA screen, with the ids it is showing', async () => {
    const calls = setup();
    const btn = await screen.findByRole('button', { name: 'Mark 2 as handed to EDA' });
    vi.stubGlobal('confirm', vi.fn(() => true));
    fireEvent.click(btn);
    await waitFor(() => expect(calls.some((c) => c.startsWith('POST') && c.includes('/api/eptts/events/exported'))).toBe(true));
    const post = (fetch as any).mock.calls.find((c: any[]) => String(c[0]).includes('/api/eptts/events/exported'));
    expect(JSON.parse(post[1].body)).toEqual({ event_ids: [41, 42] });
  });

  it('does not close the EPTTS outbox when the confirmation is declined', async () => {
    const calls = setup();
    const btn = await screen.findByRole('button', { name: 'Mark 2 as handed to EDA' });
    vi.stubGlobal('confirm', vi.fn(() => false));
    fireEvent.click(btn);
    await new Promise((r) => setTimeout(r, 50));
    expect(calls.some((c) => c.includes('/api/eptts/events/exported'))).toBe(false);
  });

  it('hides the action buttons from a non-owner', async () => {
    const calls = setup('shift_manager');
    await waitFor(() => expect(screen.getByText('R-7')).toBeInTheDocument());
    expect(screen.queryByRole('button', { name: 'Re-issue' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Run now' })).toBeNull();
    expect(calls.some((c) => c.includes('/api/eptts/events'))).toBe(false);
  });
});

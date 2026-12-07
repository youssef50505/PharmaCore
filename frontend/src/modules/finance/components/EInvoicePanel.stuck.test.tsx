import React from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { EInvoicePanel } from '@/modules/finance/components/EInvoicePanel';
import { json } from '@/test/helpers';

const admin = { id: 1, username: 'owner', full_name_en: 'O', full_name_ar: 'م', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['finance'] } };

function setup(lang: 'en' | 'ar', queue: Record<string, unknown>) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, admin));
    if (url.includes('/api/einvoice/status')) return Promise.resolve(json(200, { configured: true, enabled: true, missing: [], queue }));
    if (url.includes('/api/einvoice/queue/')) return Promise.resolve(json(200, {}));
    if (url.includes('/api/einvoice/queue')) return Promise.resolve(json(200, { items: [] }));
    return Promise.resolve(json(200, {}));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', lang);
  render(<AppProvider><EInvoicePanel /></AppProvider>);
}

const stuckQueue = {
  counts: { queued: 3, valid: 10 }, at_risk: 0, deadline_hours: 24, stuck: 2, stuck_attempts: 10,
  stuck_rows: [
    { id: 9, receipt_number: 'R-9', kind: 'sale', status: 'queued', attempts: 12, age_hours: 30.5, last_error: 'ETA busy (HTTP 503)' },
    { id: 4, receipt_number: 'R-4', kind: 'sale', status: 'blocked', attempts: 0, age_hours: 26, last_error: 'missing tax code' },
  ],
};

describe('EInvoicePanel stuck list', () => {
  beforeEach(() => localStorage.clear());

  it('lists stuck receipts in Arabic with tries, age and the last error', async () => {
    setup('ar', stuckQueue);
    const box = await screen.findByTestId('eta-stuck');
    await waitFor(() => expect(box).toHaveTextContent('إيصالين عالقين'));
    expect(box).toHaveTextContent('حد 24 ساعة');
    expect(box).toHaveTextContent('R-9');
    expect(box).toHaveTextContent('12 محاولة');
    expect(box).toHaveTextContent('العمر 30.5 ساعة');
    expect(box).toHaveTextContent('ETA busy (HTTP 503)');
    expect(box).toHaveTextContent('R-4'); // blocked and never tried, still out of time
  });

  it('uses the English wording for the API-facing summary', async () => {
    setup('en', stuckQueue);
    const box = await screen.findByTestId('eta-stuck');
    await waitFor(() => expect(box).toHaveTextContent('2 receipt(s) are stuck'));
    expect(box).toHaveTextContent('tried 12');
    expect(box).toHaveTextContent('R-4');
  });

  it('shows nothing when the queue has no stuck receipt', async () => {
    setup('ar', { counts: { queued: 1 }, at_risk: 0, deadline_hours: 24, stuck: 0, stuck_attempts: 10, stuck_rows: [] });
    await waitFor(() => expect(screen.getByText('الإيصالات الإلكترونية (ETA)')).toBeInTheDocument());
    expect(screen.queryByTestId('eta-stuck')).toBeNull();
  });
});

import React from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { EInvoicePanel } from '@/modules/finance/components/EInvoicePanel';
import { json } from '@/test/helpers';

const admin = { id: 1, username: 'owner', full_name_en: 'O', full_name_ar: 'م', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['finance'] } };

const waitingRows = (page: number, pageSize = 25, total = 60) => {
  const start = (page - 1) * pageSize;
  const count = Math.max(0, Math.min(pageSize, total - start));
  return {
    items: Array.from({ length: count }, (_, i) => ({
      sale_id: start + i + 1, invoice_number: `INV-${start + i + 1}`, sale_date: '2026-11-1' + ((start + i) % 9),
      total_amount: 100 + start + i,
    })),
    total, page, page_size: pageSize,
  };
};

const fetchSpy = vi.fn();

function setup(lang: 'en' | 'ar', status: Record<string, unknown>) {
  fetchSpy.mockClear();
  vi.stubGlobal('fetch', fetchSpy.mockImplementation((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, admin));
    if (url.includes('/api/einvoice/status')) return Promise.resolve(json(200, status));
    if (url.includes('/api/einvoice/pending-config')) {
      const page = Number(new URL(url, 'http://x').searchParams.get('page') || '1');
      return Promise.resolve(json(200, waitingRows(page)));
    }
    if (url.includes('/api/einvoice/queue')) return Promise.resolve(json(200, { items: [] }));
    return Promise.resolve(json(200, {}));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', lang);
  render(<AppProvider><EInvoicePanel /></AppProvider>);
}

const unconfigured = {
  configured: false, enabled: true, missing: ['eta_pos_serial', 'PHARMACORE_ETA_CLIENT_ID'],
  counts: { pending_config: 60, queued: 0, submitted: 0, valid: 0, failed: 0 },
  queue: { counts: { blocked: 0, queued: 0, submitted: 0, valid: 0, invalid: 0, superseded: 0 }, at_risk: 0, stuck: 0, deadline_hours: 24, stuck_rows: [] },
};

describe('EInvoicePanel pending_config', () => {
  beforeEach(() => localStorage.clear());

  it('says how many sales are waiting for the setup, and that they are not in the list', async () => {
    setup('en', unconfigured);
    const box = await screen.findByTestId('eta-pending-config');
    expect(box).toHaveTextContent('60 sale(s) are waiting for the e-invoice setup');
    expect(box).toHaveTextContent('not in the list below');
    expect(box).toHaveTextContent('What is missing is named above');
    // the missing keys belong to the readiness banner above, not twice on the screen
    expect(screen.getAllByText(/eta_pos_serial/)).toHaveLength(1);
  });

  it('reads the same in Arabic and names what is missing', async () => {
    setup('ar', unconfigured);
    const box = await screen.findByTestId('eta-pending-config');
    await waitFor(() => expect(box).toHaveTextContent('60 بيعة مستنية إعداد الفاتورة الإلكترونية'));
    expect(box).toHaveTextContent('الناقص مكتوب فوق');
    expect(screen.getByTestId('eta-pending-config-chip')).toHaveTextContent('مستنية إعداد: 60');
  });

  it('names the waiting sales with invoice number, date and amount', async () => {
    setup('en', unconfigured);
    const list = await screen.findByTestId('eta-pending-config-list');
    expect(list).toHaveTextContent('INV-1');
    expect(list).toHaveTextContent('2026-11-11');
    expect(list).toHaveTextContent('100.00');
    expect(list).toHaveTextContent('1-25 / 60');
    expect(list).not.toHaveTextContent('INV-26'); // the second page, not on the first
  });

  it('pages to the next twenty-five without leaving the panel', async () => {
    setup('en', unconfigured);
    const list = await screen.findByTestId('eta-pending-config-list');
    fireEvent.click(within(list).getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(screen.getByTestId('eta-pending-config-list')).toHaveTextContent('INV-26'));
    expect(screen.getByTestId('eta-pending-config-list')).toHaveTextContent('26-50 / 60');
    expect(fetchSpy.mock.calls.some(([u]) => String(u).includes('/api/einvoice/pending-config?page=2'))).toBe(true);
  });

  it('shows nothing when no sale is waiting for the setup', async () => {
    setup('en', { ...unconfigured, counts: { pending_config: 0, queued: 2 } });
    await screen.findByText('ETA e-receipts');
    expect(screen.queryByTestId('eta-pending-config')).toBeNull();
    expect(screen.queryByTestId('eta-pending-config-chip')).toBeNull();
    expect(screen.queryByTestId('eta-pending-config-list')).toBeNull();
  });
});

import React from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { EInvoicePanel } from '@/modules/finance/components/EInvoicePanel';
import { json } from '@/test/helpers';

const admin = { id: 1, username: 'owner', full_name_en: 'O', full_name_ar: 'م', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['finance'] } };

function setup(lang: 'en' | 'ar', status: Record<string, unknown>) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, admin));
    if (url.includes('/api/einvoice/status')) return Promise.resolve(json(200, status));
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

  it('shows nothing when no sale is waiting for the setup', async () => {
    setup('en', { ...unconfigured, counts: { pending_config: 0, queued: 2 } });
    await screen.findByText('ETA e-receipts');
    expect(screen.queryByTestId('eta-pending-config')).toBeNull();
    expect(screen.queryByTestId('eta-pending-config-chip')).toBeNull();
  });
});

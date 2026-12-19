import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import fs from 'node:fs';
import path from 'node:path';
import { AppProvider } from '@/shared/state/AppContext';
import { OwnerKpiPanel } from '@/modules/dashboard/components/OwnerKpiPanel';
import { json } from '@/test/helpers';

// A dashboard panel is a page, not a till slip: `.print-area` alone puts it on the 80mm receipt roll, so the panel has
// to name the page it prints on (#2109).
const USER = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المالك', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'ر', email: '', permissions: {} };
const KPI = {
  today: { revenue: 400, invoices: 3, avg_ticket: 133.33 }, yesterday: { revenue: 200, invoices: 1, avg_ticket: 200 }, last_week: { revenue: 80, invoices: 1, avg_ticket: 80 },
  vs_yesterday_pct: 100, vs_last_week_pct: null,
  payment_split: { cash: 350, card: 50, other: 0, cash_pct: 87.5, card_pct: 12.5 },
  top_staff: [{ user_id: 4, name_ar: 'منى', name_en: 'Mona', role: 'pharmacist', total: 250, invoices: 1 }],
  trend: [0, 1, 2, 3, 4, 5, 6].map((i) => ({ date: `2026-11-${20 + i}`, revenue: i * 100 })), refunds: { today_count: 2, today_amount: 150, week_count: 5 },
  shift_variance: { closed_shifts: 2, net_difference: -5, shifts_with_difference: 2, worst_difference: -10 },
};

describe('OwnerKpiPanel prints on a document page', () => {
  it('names its page instead of inheriting the receipt roll', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
      if (url.includes('/api/kpi/owner')) return Promise.resolve(json(200, KPI));
      return Promise.resolve(json(200, {}));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><OwnerKpiPanel low={7} /></AppProvider>);
    await waitFor(() => expect(screen.getByTestId('owner-kpi')).toBeInTheDocument());
    expect(screen.getByTestId('owner-kpi').className).toContain('document-sheet');

    // the class is only a name: the page it names has to exist, or the panel falls back to the receipt roll
    const css = fs.readFileSync(path.join(process.cwd(), 'src/index.css'), 'utf8');
    expect(css).toContain('@page document { size: A4');
    expect(css).toMatch(/\.document-sheet\s*\{\s*page:\s*document;/);
  });
});

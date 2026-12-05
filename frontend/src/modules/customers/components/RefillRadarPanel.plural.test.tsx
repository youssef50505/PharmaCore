import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { RefillRadarPanel } from '@/modules/customers/components/RefillRadarPanel';
import { json } from '@/test/helpers';

/** The radar is read in Arabic on the customers page: the day count has to agree with the noun. */
const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['customers'] } };

const item = (name: string, over: Partial<Record<string, unknown>> = {}) => ({
  customer_id: 1, name_en: name, name_ar: name, phone: '010', chronic_conditions: '',
  next_refill_date: '2026-12-10', days_overdue: 0, days_until_due: 3, is_overdue: false,
  last_sale_id: null, last_sale_date: null, last_medicines: [], whatsapp_url: '', ...over,
});

function setup(items: unknown[]) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/shortages/refills-due')) return Promise.resolve(json(200, { items, total: items.length, days: 7 }));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><RefillRadarPanel /></AppProvider>);
}

describe('RefillRadarPanel Arabic day counts', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('uses the plural a reader expects for three days and more', async () => {
    setup([item('Three Days Patient', { days_until_due: 3 }), item('Ten Days Patient', { days_until_due: 10 })]);
    expect(await screen.findByText('خلال ٣ أيام')).toBeInTheDocument();
    expect(screen.getByText('خلال ١٠ أيام')).toBeInTheDocument();
    expect(screen.queryByText('خلال ٣ يوم')).toBeNull();
  });

  it('drops the numeral for one and two days', async () => {
    setup([item('Two Days Patient', { days_until_due: 2 }), item('One Day Patient', { days_until_due: 1 })]);
    expect(await screen.findByText('خلال يومين')).toBeInTheDocument();
    expect(screen.getByText('خلال يوم')).toBeInTheDocument();
  });

  it('words the window choices in the same digits as the rows', async () => {
    setup([item('Three Days Patient', { days_until_due: 3 })]);
    expect(await screen.findByText('خلال ٣ أيام')).toBeInTheDocument();
    const options = Array.from(document.querySelectorAll('option')).map((o) => o.textContent);
    expect(options).toContain('خلال ٧ أيام');
    expect(options).toContain('خلال ١٤ يوم');
    expect(options).toContain('خلال ٣٠ يوم');
    expect(options.some((o) => /[0-9]/.test(o || ''))).toBe(false);
  });

  it('says a late refill the same way', async () => {
    setup([
      item('Late Two Patient', { is_overdue: true, days_overdue: 2, days_until_due: 0 }),
      item('Late Twelve Patient', { is_overdue: true, days_overdue: 12, days_until_due: 0 }),
    ]);
    expect(await screen.findByText('متأخر يومين')).toBeInTheDocument();
    expect(screen.getByText('متأخر ١٢ يوم')).toBeInTheDocument();
  });
});

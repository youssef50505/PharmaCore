import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { RefillRadarPanel } from '@/modules/customers/components/RefillRadarPanel';
import { json } from '@/test/helpers';

/** The radar tells the pharmacist what the customer last bought: a bare «× 5» cannot say 5 boxes or 5 strips. */
const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['customers'] } };

const item = (lastMedicines: unknown[]) => ({
  customer_id: 1, name_en: 'Patient', name_ar: 'مريض', phone: '010', chronic_conditions: '',
  next_refill_date: '2026-12-10', days_overdue: 0, days_until_due: 3, is_overdue: false,
  last_sale_id: 1, last_sale_date: '2026-12-01', last_medicines: lastMedicines, whatsapp_url: '',
});

function setup(items: unknown[]) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/shortages/refills-due')) return Promise.resolve(json(200, { items, total: items.length, days: 7 }));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><RefillRadarPanel /></AppProvider>);
}

describe('the refill radar names the unit', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('says three boxes, not a bare three', async () => {
    setup([item([{ medicine_id: 1, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', quantity: 3, unit: 'box' }])]);
    expect(await screen.findByText(/بنادول/)).toBeInTheDocument();
    expect(screen.getByText(/٣ علب/)).toBeInTheDocument();
    expect(screen.queryByText(/×٣/)).toBeNull();
  });

  it('says two boxes in the counted form Arabic uses for two', async () => {
    setup([item([{ medicine_id: 2, medicine_name_en: 'Augmentin', medicine_name_ar: 'أوجمنتين', quantity: 2, unit: 'box' }])]);
    expect(await screen.findByText(/علبتين/)).toBeInTheDocument();
  });
});

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { ExpirationsPage } from '@/modules/inventory/pages/ExpirationsPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const batch = (id: number, nameAr: string, nameEn: string, batchNumber: string, daysLeft: number) => ({
  id, medicine_id: id, batch_number: batchNumber, quantity: 4, expiry_date: '2026-01-01', days_left: daysLeft,
  medicine_name_en: nameEn, medicine_name_ar: nameAr, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', cost_value: 10,
});
const EXPIRED = [batch(11, 'أسبرين', 'Aspirin', 'A-1', -30)];
const CRITICAL = [batch(12, 'بنادول', 'Panadol', 'B-2', 12)];

function setup() {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/expirations')) return Promise.resolve(json(200, { counts: { expired: 1, critical_30: 1, warning_90: 0, safe: 0, expired_value: 10, near_expiry_value: 0 }, buckets: { expired: EXPIRED, critical_30: CRITICAL, warning_90: [], safe: [] } }));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><ExpirationsPage /></AppProvider>);
}

describe('ExpirationsPage (Arabic)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    vi.restoreAllMocks();
  });

  it('shows the Arabic bucket cards, search placeholder, report button and table headings', async () => {
    setup();
    expect(await screen.findByText('أسبرين')).toBeInTheDocument();
    for (const l of ['منتهي الصلاحية (محظور)', 'حرج (خلال 30 يوم)', 'قرب الانتهاء (31–90 يوم)', 'آمن (> 90 يوم)']) expect(screen.getByText(l)).toBeInTheDocument();
    expect(screen.getByPlaceholderText('بحث في التشغيلات بالاسم أو رقم التشغيلة...')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'تقرير الصلاحيات PDF' })).toBeInTheDocument();
    for (const h of ['الدواء', 'الفرع', 'رقم التشغيلة', 'تاريخ الصلاحية', 'الكمية (علب + أقراص)', 'قيمة التكلفة', 'إجراءات']) expect(screen.getByText(h)).toBeInTheDocument();
  });

  it('writes days left and days ago in Arabic and switches bucket', async () => {
    setup();
    expect(await screen.findByText(/منذ ٣٠ يوم/)).toBeInTheDocument();
    await userEvent.click(screen.getByText('حرج (خلال 30 يوم)'));
    expect(await screen.findByText('بنادول')).toBeInTheDocument();
    expect(screen.getByText(/باقي ١٢ يوم/)).toBeInTheDocument();
    expect(screen.queryByText('أسبرين')).not.toBeInTheDocument();
  });

  it('shows the Arabic return and dispose buttons for the owner', async () => {
    setup();
    await screen.findByText('أسبرين');
    expect(screen.getByRole('button', { name: 'مرتجع للمورد' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'إعدام' })).toBeInTheDocument();
  });
});

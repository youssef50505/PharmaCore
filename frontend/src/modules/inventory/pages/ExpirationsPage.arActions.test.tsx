import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { ExpirationsPage } from '@/modules/inventory/pages/ExpirationsPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const ROW = { id: 11, medicine_id: 11, batch_number: 'A-1', quantity: 4, expiry_date: '2026-01-01', days_left: -30, medicine_name_en: 'Aspirin', medicine_name_ar: 'أسبرين', branch_name_en: 'Main', branch_name_ar: 'الرئيسي', cost_value: 10, supplier_name: 'Alpha Pharma' };  // a lot with a supplier: the plain Arabic sentence still applies

describe('ExpirationsPage dispose and return (Arabic text)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    vi.restoreAllMocks();
  });

  const run = async (lang: string, button: string, confirmText: string, toast: string, action: string) => {
    localStorage.setItem('pharmacore_lang', lang);
    const posts: string[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (init?.method === 'POST') { posts.push(url); return Promise.resolve(json(200, {})); }
      if (url.includes('/api/expirations')) return Promise.resolve(json(200, { counts: { expired: 1 }, buckets: { expired: [ROW], critical_30: [], warning_90: [], safe: [] } }));
      return Promise.resolve(json(200, []));
    }));
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    render(<AppProvider><ExpirationsPage /></AppProvider>);
    await screen.findByText(lang === 'ar' ? 'أسبرين' : 'Aspirin');
    await userEvent.click(screen.getByRole('button', { name: button }));
    expect(confirm).toHaveBeenCalledWith(confirmText);
    expect(await screen.findByText(toast)).toBeInTheDocument();
    expect(posts).toHaveLength(1);
    expect(posts[0]).toContain(`/api/expirations/11/action?action=${action}`);
  };

  it('disposes in Arabic with an Arabic confirm and toast', async () => {
    await run('ar', 'إعدام', 'تأكيد إعدام التشغيلة دي؟ الكمية هتبقى صفر وهتتسجل كخسارة.', 'تم إعدام التشغيلة', 'dispose');
  });

  it('returns to the supplier in Arabic with an Arabic confirm and toast', async () => {
    await run('ar', 'مرتجع للمورد', 'تأكيد إرجاع التشغيلة دي للمورد؟ رصيد المورد هيتزود.', 'تم إرجاع التشغيلة للمورد', 'return_supplier');
  });

  it('keeps the English confirm and toast unchanged in English', async () => {
    await run('en', 'Dispose', 'Confirm disposing this batch? Quantity will be set to 0 and logged as loss.', 'Batch marked disposed', 'dispose');
  });
});

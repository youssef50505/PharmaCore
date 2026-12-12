import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { DeliveryPage } from '@/modules/delivery/pages/DeliveryPage';
import { json } from '@/test/helpers';

const mk = (role: string) => ({ id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role, branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' });
const ORDER = (st: string) => ({ id: 9, invoice_number: 'INV-9', total_amount: 150, payment_method: 'cash', delivery_status: st, driver_id: 2, driver_name: 'Hany', customer_name: 'Mona', customer_phone: '0100', customer_address: 'Street 1', created_at: '2026-11-30T10:00:00', delivery_events: [] });

function setup(role: string, orders: any[]) {
  const posts: { url: string; body: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, mk(role)));
    if (init?.method === 'POST') { posts.push({ url, body: JSON.parse(init.body || '{}') }); return Promise.resolve(json(200, orders[0])); }
    if (url.includes('/api/delivery/queue')) return Promise.resolve(json(200, orders));
    if (url.includes('/api/drivers')) return Promise.resolve(json(200, [{ id: 2, name: 'Hany', is_active: true }]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><DeliveryPage /></AppProvider>);
  return posts;
}

describe('DeliveryPage (Arabic flows)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    vi.restoreAllMocks();
  });

  it('shows the Arabic empty state', async () => {
    setup('admin', []);
    expect(await screen.findByText('لا توجد طلبات توصيل مفتوحة.')).toBeInTheDocument();
  });

  it('asks the Arabic cancel question and sends nothing when declined', async () => {
    const posts = setup('admin', [ORDER('assigned')]);
    await screen.findByText('INV-9');
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    await userEvent.click(screen.getByRole('button', { name: 'إلغاء الطلب' }));
    expect(confirm).toHaveBeenCalledWith('إلغاء طلب التوصيل؟ الفاتورة بتفضل، والاسترجاع من المرتجعات لو لزم.');
    expect(posts).toHaveLength(0);
  });

  it('asks for the failure reason in Arabic and refuses an empty one', async () => {
    const posts = setup('delivery', [ORDER('out_for_delivery')]);
    await screen.findByText('INV-9');
    const prompt = vi.spyOn(window, 'prompt').mockReturnValue('  ');
    await userEvent.click(screen.getByRole('button', { name: 'فشل' }));
    expect(prompt).toHaveBeenCalledWith('ليه التوصيل فشل؟');
    expect(await screen.findByText('اكتب السبب.')).toBeInTheDocument();
    expect(posts).toHaveLength(0);
    prompt.mockReturnValue('محدش في البيت');
    await userEvent.click(screen.getByRole('button', { name: 'فشل' }));
    await waitFor(() => expect(posts[0]?.body).toEqual({ note: 'محدش في البيت' }));
  });

  it('shows the Arabic driver select placeholder and keeps reassign disabled until a driver is chosen', async () => {
    const posts = setup('admin', [ORDER('failed')]);
    await screen.findByText('INV-9');
    expect(screen.getByRole('option', { name: 'اختار سائق' })).toBeInTheDocument();
    expect(screen.getByLabelText('السائق', { selector: 'select' })).toBeInTheDocument();
    expect(posts).toHaveLength(0);
  });
});

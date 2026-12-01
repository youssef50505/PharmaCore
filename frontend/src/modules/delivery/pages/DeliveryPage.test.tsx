import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { DeliveryPage } from '@/modules/delivery/pages/DeliveryPage';
import { json } from '@/test/helpers';

const mk = (role: string) => ({ id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role, branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' });
const ORDER = (st: string, driver = 'Hany') => ({ id: 9, invoice_number: 'INV-9', total_amount: 150, payment_method: 'cash', delivery_status: st, driver_id: 2, driver_name: driver, customer_name: 'Mona', customer_phone: '0100', customer_address: 'Street 1', created_at: '2026-11-30T10:00:00', delivery_events: [] });

function setup(role: string, order: any) {
  const posts: { url: string; body: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, mk(role)));
    if (init?.method === 'POST') { posts.push({ url, body: JSON.parse(init.body || '{}') }); return Promise.resolve(json(200, order)); }
    if (url.includes('/api/delivery/queue')) return Promise.resolve(json(200, [order]));
    if (url.includes('/api/drivers')) return Promise.resolve(json(200, [{ id: 2, name: 'Hany', is_active: true }, { id: 3, name: 'Old', is_active: false }]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><DeliveryPage /></AppProvider>);
  return posts;
}

describe('DeliveryPage', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); });

  it('lets staff reassign a failed order to an active driver only', async () => {
    const posts = setup('admin', ORDER('failed'));
    expect(await screen.findByText('INV-9')).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'Old' })).toBeNull();
    const assign = screen.getByRole('button', { name: 'Reassign' });
    expect(assign).toBeDisabled();
    await userEvent.selectOptions(screen.getByLabelText('Driver', { selector: 'select' }), '2');
    await userEvent.click(assign);
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].url).toContain('/api/sales/9/delivery/assign');
    expect(posts[0].body).toEqual({ driver_id: 2 });
  });

  it('gives a driver start and nothing to assign or cancel', async () => {
    const posts = setup('delivery', ORDER('assigned'));
    await screen.findByText('INV-9');
    expect(screen.queryByRole('button', { name: 'Cancel order' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Assign' })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Start delivery' }));
    await waitFor(() => expect(posts[0]?.url).toContain('/delivery/start'));
  });

  it('hides start/deliver/fail from roles that can never drive (backend would 403)', async () => {
    setup('cashier', ORDER('assigned'));
    await screen.findByText('INV-9');
    expect(screen.queryByRole('button', { name: 'Start delivery' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Assign' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Cancel order' })).toBeNull();
  });

  it('asks for a reason before marking a delivery failed', async () => {
    const posts = setup('delivery', ORDER('out_for_delivery'));
    await screen.findByText('INV-9');
    const p = vi.spyOn(window, 'prompt').mockReturnValue('  ');
    await userEvent.click(screen.getByRole('button', { name: 'Failed' }));
    expect(posts).toHaveLength(0);
    p.mockReturnValue('Nobody home');
    await userEvent.click(screen.getByRole('button', { name: 'Failed' }));
    await waitFor(() => expect(posts[0]?.body).toEqual({ note: 'Nobody home' }));
  });
});

describe('DeliveryPage cash collected at the door', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); });
  const DOOR = { ...ORDER('delivered'), cash_at_door: true, delivery_collected: 150, delivery_remitted: 50, delivery_unremitted: 100 };

  it('shows what the driver still holds and takes it with an Idempotency-Key', async () => {
    const heads: any[] = [];
    const posts = setup('pharmacist', DOOR);
    const f = (globalThis.fetch as any);
    const orig = f.getMockImplementation();
    f.mockImplementation((url: string, init?: any) => { if (init?.headers) heads.push(init.headers); return orig(url, init); });
    expect(await screen.findByTestId('door-cash')).toHaveTextContent('still holds');
    const input = screen.getByLabelText('Amount handed over') as HTMLInputElement;
    expect(input.value).toBe('100');
    await userEvent.clear(input); await userEvent.type(input, '٦٠');
    await userEvent.click(screen.getByRole('button', { name: 'Collect delivery cash' }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].url).toContain('/api/sales/9/delivery/remit');
    expect(posts[0].body).toEqual({ amount: 60 });
    expect(heads.some((h) => h['Idempotency-Key'] && String(h['Idempotency-Key']).startsWith('remit-9-'))).toBe(true);
  });

  it('refuses more than the driver owes without calling the server', async () => {
    const posts = setup('pharmacist', DOOR);
    const input = (await screen.findByLabelText('Amount handed over')) as HTMLInputElement;
    await userEvent.clear(input); await userEvent.type(input, '150');
    await userEvent.click(screen.getByRole('button', { name: 'Collect delivery cash' }));
    expect(await screen.findByText(/only owes/)).toBeInTheDocument();
    expect(posts).toHaveLength(0);
  });

  it('gives the driver no collect button', async () => {
    setup('delivery', DOOR);
    await screen.findByTestId('door-cash');
    expect(screen.queryByRole('button', { name: 'Collect delivery cash' })).toBeNull();
  });
});

describe('DeliveryPage i18n and RTL', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'ar'); });

  it('renders Arabic labels and keeps the invoice number and total left-to-right', async () => {
    setup('admin', ORDER('assigned'));
    const inv = await screen.findByText('INV-9');
    expect(inv.tagName).toBe('BDI');
    expect(inv).toHaveAttribute('dir', 'ltr');
    expect(screen.getByRole('heading', { name: 'طلبات التوصيل' })).toBeInTheDocument();
    expect(screen.getByText('اتسند')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'بدء التوصيل' })).toBeInTheDocument();
    expect(screen.getByText('كاش', { exact: false })).toBeInTheDocument();
    const total = document.querySelector('article span.tabular-nums bdi');
    expect(total).toHaveAttribute('dir', 'ltr');
  });

  it('shows a known payment method in Arabic and an unknown one as is', async () => {
    setup('admin', { ...ORDER('assigned'), payment_method: 'instapay' });
    expect(await screen.findByText(/إنستاباي/)).toBeInTheDocument();
  });

  it('does not say cash is held for a delivered order with nothing owed', async () => {
    setup('admin', ORDER('delivered'));
    await screen.findByText('INV-9');
    expect(screen.getByText('اتسلّم')).toBeInTheDocument();
    expect(screen.queryByText(/والكاش لسه معاه/)).toBeNull();
  });

  it('says a server refusal from its code in the screen language, not the fixed server sentence', async () => {
    const order = ORDER('assigned');
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, mk('delivery')));
      if (init?.method === 'POST') return Promise.resolve(json(409, { detail: 'نص من السيرفر', code: 'delivery_state_invalid' }));
      return Promise.resolve(json(200, url.includes('/api/delivery/queue') ? [order] : []));
    }));
    render(<AppProvider><DeliveryPage /></AppProvider>);
    await userEvent.click(await screen.findByRole('button', { name: 'بدء التوصيل' }));
    expect(await screen.findByText('الخطوة دي مش مسموحة في حالة الطلب الحالية.')).toBeInTheDocument();
    expect(screen.queryByText('نص من السيرفر')).toBeNull();
  });
});

describe('DeliveryPage cash at delivery time', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); });
  const OUT = { ...ORDER('out_for_delivery'), cash_at_door: true, delivery_collected: 0, delivery_unremitted: 0 };

  it('sends the full bill by default when the driver delivers a door order', async () => {
    const posts = setup('delivery', OUT);
    await screen.findByText('INV-9');
    expect((screen.getByLabelText('Cash collected at the door') as HTMLInputElement).value).toBe('150');
    expect(screen.queryByTestId('door-shortfall')).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Delivered' }));
    await waitFor(() => expect(posts[0]?.body).toEqual({ collected_amount: 150 }));
  });

  it('warns about the shortfall and sends the smaller amount, Arabic digits included', async () => {
    const posts = setup('delivery', OUT);
    const input = (await screen.findByLabelText('Cash collected at the door')) as HTMLInputElement;
    await userEvent.clear(input); await userEvent.type(input, '١٢٠');
    expect(screen.getByTestId('door-shortfall')).toHaveTextContent('debt');
    await userEvent.click(screen.getByRole('button', { name: 'Delivered' }));
    await waitFor(() => expect(posts[0]?.body).toEqual({ collected_amount: 120 }));
  });

  it('does not ask for door cash on an order paid at the register', async () => {
    const posts = setup('delivery', ORDER('out_for_delivery'));
    await screen.findByText('INV-9');
    expect(screen.queryByLabelText('Cash collected at the door')).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Delivered' }));
    await waitFor(() => expect(posts[0]?.body).toEqual({}));
  });
});

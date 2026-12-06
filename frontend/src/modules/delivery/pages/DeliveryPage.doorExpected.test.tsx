import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { DeliveryPage } from '@/modules/delivery/pages/DeliveryPage';
import { json } from '@/test/helpers';

const me = (role: string) => ({ id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role, branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' });

/** Two boxes at 100.00 each, one of them returned while the order was still with the pharmacist: the driver
 *  collects 100.00 at the door, not the invoice's 200.00. The queue says so in delivery_expected. */
const PART_RETURNED = {
  id: 12, invoice_number: 'INV-12', total_amount: 200, payment_method: 'cash', delivery_status: 'out_for_delivery',
  driver_id: 2, driver_name: 'Hany', customer_name: 'Mona', customer_phone: '0100', customer_address: 'Street 1',
  cash_at_door: true, delivery_collected: 0, delivery_remitted: 0, delivery_unremitted: 0,
  delivery_expected: 100, created_at: '2026-12-06T10:00:00', delivery_events: [],
};

function setup(order: any) {
  const posts: { url: string; body: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me('admin')));
    if (init?.method === 'POST') {
      posts.push({ url, body: JSON.parse(init.body || '{}') });
      return Promise.resolve(json(200, { ...order, delivery_status: 'delivered' }));
    }
    if (url.includes('/api/delivery/queue')) return Promise.resolve(json(200, [order]));
    if (url.includes('/api/drivers')) return Promise.resolve(json(200, [{ id: 2, name: 'Hany', is_active: true }]));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { register_name: 'Main' } }));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><DeliveryPage /></AppProvider>);
  return posts;
}

describe('DeliveryPage pay-at-the-door amount', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('shows the net bill a part-returned order is collected for, not the gross invoice total', async () => {
    setup(PART_RETURNED);
    const box = await screen.findByTestId('door-cash');
    await waitFor(() => expect(box.textContent).toContain('100.00'));
    expect(box.textContent).not.toContain('200.00');
  });

  it('starts the collected box at the net bill and delivers for it', async () => {
    const posts = setup(PART_RETURNED);
    const input = (await screen.findByLabelText('Cash collected at the door')) as HTMLInputElement;
    expect(input.value).toBe('100');
    await userEvent.click(screen.getByRole('button', { name: 'Delivered' }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body).toEqual({ collected_amount: 100 });
  });

  it('calls a genuine shortfall a shortfall, not a return', async () => {
    setup(PART_RETURNED);
    const input = (await screen.findByLabelText('Cash collected at the door')) as HTMLInputElement;
    await userEvent.clear(input);
    await userEvent.type(input, '60');
    expect(await screen.findByTestId('door-shortfall')).toHaveTextContent('Short by EGP 40.00');
  });
});

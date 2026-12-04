import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { DeliveryPage } from '@/modules/delivery/pages/DeliveryPage';
import { json } from '@/test/helpers';

const me = (role: string) => ({ id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role, branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' });
const AT_DOOR = {
  id: 9, invoice_number: 'INV-9', total_amount: 46, payment_method: 'cash', delivery_status: 'out_for_delivery',
  driver_id: 2, driver_name: 'Hany', customer_name: 'Mona', customer_phone: '0100', customer_address: 'Street 1',
  cash_at_door: true, delivery_collected: 0, delivery_remitted: 0, delivery_unremitted: 0,
  created_at: '2026-11-30T10:00:00', delivery_events: [],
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

describe('DeliveryPage cash at the door', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('will not mark delivered with the amount box emptied', async () => {
    const posts = setup(AT_DOOR);
    const input = (await screen.findByLabelText('Cash collected at the door')) as HTMLInputElement;
    expect(input.value).toBe('46');
    await userEvent.clear(input);
    await userEvent.click(screen.getByRole('button', { name: 'Delivered' }));
    // an empty box is not "the driver collected nothing": it must not book the whole bill as the customer's debt
    expect(await screen.findByText(/Type the cash the driver took at the door/)).toBeInTheDocument();
    expect(posts).toHaveLength(0);
  });

  it('takes an explicit zero as the customer paying nothing', async () => {
    const posts = setup(AT_DOOR);
    const input = (await screen.findByLabelText('Cash collected at the door')) as HTMLInputElement;
    await userEvent.clear(input);
    await userEvent.type(input, '0');
    await userEvent.click(screen.getByRole('button', { name: 'Delivered' }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].url).toContain('/api/sales/9/delivery/deliver');
    expect(posts[0].body).toEqual({ collected_amount: 0 });
  });

  it('still delivers with the bill amount left in the box', async () => {
    const posts = setup(AT_DOOR);
    await screen.findByLabelText('Cash collected at the door');
    await userEvent.click(screen.getByRole('button', { name: 'Delivered' }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body).toEqual({ collected_amount: 46 });
  });
});

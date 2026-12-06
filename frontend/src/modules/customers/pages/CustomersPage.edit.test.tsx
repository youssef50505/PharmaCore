import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { CustomersPage } from '@/modules/customers/pages/CustomersPage';
import { json } from '@/test/helpers';

const me = { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role: 'pharmacist', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const customer = {
  id: 5, etag: '"e5"', code: '5', name_en: 'Mona Adel', name_ar: 'منى عادل', phone: '01055550101', email: '',
  address: 'Cairo', allergies: '', chronic_conditions: '', notes: '', loyalty_points: 0, debt_balance: 0,
  credit_limit: null, next_refill_date: null, total_orders: 0, total_spent: 0,
};

/** The list answers with whatever the last save stored, so the card after a save is the real one. */
function setup(putAnswer?: (body: any) => Response) {
  const state = { ...customer };
  const puts: { url: string; body: any; ifMatch: string | null }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
    if (init?.method === 'PUT' && /\/api\/customers\/\d+$/.test(url)) {
      const body = JSON.parse(String(init.body || '{}'));
      const headers = (init.headers || {}) as Record<string, string>;
      puts.push({ url, body, ifMatch: headers['If-Match'] ?? null });
      if (putAnswer) {
        const res = putAnswer(body);
        if (res.status === 200) Object.assign(state, body);  // a save that went through is what the list shows next
        return Promise.resolve(res);
      }
      Object.assign(state, body);
      return Promise.resolve(json(200, { ...state }));
    }
    if (url.includes('/api/customers')) return Promise.resolve(json(200, [{ ...state }]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><CustomersPage /></AppProvider>);
  return puts;
}

describe('CustomersPage: the pharmacist can correct a customer', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('opens the card for editing with what is on file', async () => {
    setup();
    await screen.findByText('Mona Adel');
    await userEvent.click(screen.getByRole('button', { name: /edit/i }));
    expect((screen.getByTestId('edit-name') as HTMLInputElement).value).toBe('Mona Adel');
    expect((screen.getByTestId('edit-phone') as HTMLInputElement).value).toBe('01055550101');
    expect((screen.getByTestId('edit-address') as HTMLInputElement).value).toBe('Cairo');
  });

  it('saves a new phone number on the customer the card names, and the card shows it', async () => {
    const puts = setup();
    await screen.findByText('Mona Adel');
    await userEvent.click(screen.getByRole('button', { name: /edit/i }));
    const phone = screen.getByTestId('edit-phone') as HTMLInputElement;
    await userEvent.clear(phone);
    await userEvent.type(phone, '01099998888');
    await userEvent.click(screen.getByTestId('edit-save'));

    await waitFor(() => expect(puts.length).toBe(1));
    expect(puts[0].url).toBe('/api/customers/5');
    expect(puts[0].body.phone).toBe('01099998888');
    expect(puts[0].ifMatch).toBe('"e5"');
    expect(await screen.findByText('01099998888')).toBeInTheDocument();
  });

  it('sends Arabic-Indic digits as the number the server stores', async () => {
    const puts = setup();
    await screen.findByText('Mona Adel');
    await userEvent.click(screen.getByRole('button', { name: /edit/i }));
    const phone = screen.getByTestId('edit-phone') as HTMLInputElement;
    await userEvent.clear(phone);
    await userEvent.type(phone, '٠١٠٩٩٩٩٨٨٨٨');
    await userEvent.click(screen.getByTestId('edit-save'));
    await waitFor(() => expect(puts.length).toBe(1));
    expect(puts[0].body.phone).toBe('01099998888');
  });

  it('asks about a number another customer has, in the panel, and keeps what was typed', async () => {
    setup(() => json(409, { detail: 'This number is already on file for Mona Adel.', code: 'customer_phone_shared' }));
    await screen.findByText('Mona Adel');
    await userEvent.click(screen.getByRole('button', { name: /edit/i }));
    const phone = screen.getByTestId('edit-phone') as HTMLInputElement;
    await userEvent.clear(phone);
    await userEvent.type(phone, '01055550202');
    await userEvent.click(screen.getByTestId('edit-save'));

    expect(await screen.findByTestId('edit-shared-phone')).toHaveTextContent('This number is already on file for Mona Adel.');
    expect((screen.getByTestId('edit-phone') as HTMLInputElement).value).toBe('01055550202');
  });

  it('adds the number to this customer when the pharmacist says it is the same line', async () => {
    const puts = setup((body) => (body.allow_shared_phone
      ? json(200, { ...customer, phone: '01055550202' })
      : json(409, { detail: 'This number is already on file for Mona Adel.', code: 'customer_phone_shared' })));
    await screen.findByText('Mona Adel');
    await userEvent.click(screen.getByRole('button', { name: /edit/i }));
    const phone = screen.getByTestId('edit-phone') as HTMLInputElement;
    await userEvent.clear(phone);
    await userEvent.type(phone, '01055550202');
    await userEvent.click(screen.getByTestId('edit-save'));

    // the same words the add panel uses, in the same order: one panel, one vocabulary
    await userEvent.click(await screen.findByRole('button', { name: /add on this number/i }));
    await waitFor(() => expect(puts.length).toBe(2));
    expect(puts[1].body).toMatchObject({ phone: '01055550202', allow_shared_phone: true });
    expect(await screen.findByText('01055550202')).toBeInTheDocument();
  });

  it('opens the customer who already has the number when the pharmacist picks that', async () => {
    setup(() => json(409, { detail: 'This number is already on file for Mona Adel.', code: 'customer_phone_shared' }));
    await screen.findByText('Mona Adel');
    await userEvent.click(screen.getByRole('button', { name: /edit/i }));
    const phone = screen.getByTestId('edit-phone') as HTMLInputElement;
    await userEvent.clear(phone);
    await userEvent.type(phone, '01055550202');
    await userEvent.click(screen.getByTestId('edit-save'));

    await userEvent.click(await screen.findByTestId('edit-shared-open'));
    await waitFor(() => expect(screen.queryByTestId('edit-phone')).toBeNull());
    // the list is asked for the number that is already on file
    expect((screen.getByPlaceholderText(/search/i) as HTMLInputElement).value).toBe('01055550202');
  });
});

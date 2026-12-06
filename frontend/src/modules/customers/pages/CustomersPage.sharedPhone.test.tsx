import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { CustomersPage } from '@/modules/customers/pages/CustomersPage';
import { json } from '@/test/helpers';

const me = { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role: 'pharmacist', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };

/** The number is already on file for another customer: the server warns, and the pharmacist decides. */
function setup() {
  const posts: any[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
    if (url.includes('/api/customers') && init?.method === 'POST') {
      const body = JSON.parse(String(init.body || '{}'));
      posts.push(body);
      if (!body.allow_shared_phone) {
        return Promise.resolve(json(409, { detail: 'This number is already on file for Mona Adel (#5).', code: 'customer_phone_shared' }));
      }
      return Promise.resolve(json(200, { id: 9, name_en: body.name_en, phone: body.phone }));
    }
    if (url.includes('/api/customers')) return Promise.resolve(json(200, []));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><CustomersPage /></AppProvider>);
  return posts;
}

describe('CustomersPage: a number that is already on file', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('names the customer who has the number and lets the pharmacist add a second one on purpose', async () => {
    const posts = setup();
    await userEvent.click(await screen.findByRole('button', { name: /add customer/i }));
    await userEvent.type(screen.getByPlaceholderText('Customer name (Arabic or English) *'), 'Son of Mona');
    await userEvent.type(screen.getByPlaceholderText('Phone Number *'), '01055550101');
    await userEvent.type(screen.getByPlaceholderText('Full address (street, area, city) *'), 'Cairo');
    await userEvent.click(screen.getByRole('button', { name: 'Save Customer' }));

    const warning = await screen.findByTestId('shared-phone-warning');
    expect(warning.textContent).toContain('Mona Adel');
    expect(posts).toHaveLength(1);
    expect(posts[0].allow_shared_phone).toBe(false);

    await userEvent.click(screen.getByTestId('shared-phone-add'));
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1].allow_shared_phone).toBe(true);
    expect(posts[1].phone).toBe('01055550101');
  });
});

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';

// the real builders run; only the frame that would talk to the printer is captured
const printed: string[] = [];
vi.mock('@/shared/lib/print', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/shared/lib/print')>();
  return { ...real, printHtmlDocument: vi.fn((html: string) => { printed.push(html); return true; }) };
});

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const SUPPLIER = { id: 7, name_en: 'PharmaOverseas', name_ar: 'فارما أوفرسيز', contact_person: '', phone: '', address: '', payment_terms: 'Net 30', balance_due: 4300, is_active: true };

function j(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
}

const STATEMENT = {
  supplier_id: 7, name_en: 'PharmaOverseas', name_ar: 'فارما أوفرسيز', payment_terms: 'Net 30', is_active: true,
  balance_due: 4300, credit_available: 0, total_purchased: 1000, total_paid: 0,
  opening_balance: 4300, other_adjustments: 0, purchase_orders: [], payments: [],
};

function mockFetch() {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(j(200, ADMIN));
    if (url.includes('/statement')) return Promise.resolve(j(200, STATEMENT));
    if (url.includes('/price-history') || url.includes('/credit-notes') || url.includes('/returnable-batches')) return Promise.resolve(j(200, []));
    if (url.includes('/api/suppliers')) return Promise.resolve(j(200, [SUPPLIER]));
    return Promise.resolve(j(200, []));
  }));
}

/** Every money figure in a piece of markup, in document order. */
const amounts = (html: string) => [...html.matchAll(/class="amount">([^<]+)</g)].map((m) => m[1].trim());

async function openStatement() {
  const user = userEvent.setup();
  render(<AppProvider><SuppliersPage /></AppProvider>);
  await user.click(await screen.findByRole('button', { name: /Suppliers & Payables/ }));
  await user.click(await screen.findByRole('button', { name: /Statement/ }));
  await user.click(await screen.findByTestId('print-statement'));
  return screen.findByTestId('statement-print');
}

describe('the printed supplier statement is a document, not the app page', () => {
  let pagePrint: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    printed.length = 0;
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    pagePrint = vi.spyOn(window, 'print').mockImplementation(() => {});
    mockFetch();
  });

  it('hands the printer a standalone A4 document that carries no part of the app', async () => {
    await openStatement();
    await userEvent.click(screen.getByTestId('print-document'));

    expect(pagePrint).not.toHaveBeenCalled();
    expect(printed).toHaveLength(1);
    const doc = printed[0];
    expect(doc.startsWith('<!DOCTYPE html>')).toBe(true);
    // the sheet must declare its page by name: an unnamed `@page` falls back to the 80mm receipt roll (index.css)
    expect(doc).toContain('@page document { size: A4');
    expect(doc).toContain('PharmaOverseas');
    expect(doc).not.toContain('Statement ready to print');
  });

  it('prints the same money the screen shows', async () => {
    const sheet = await openStatement();
    await userEvent.click(screen.getByTestId('print-document'));
    expect(amounts(printed[0])).toEqual(amounts(sheet.innerHTML));
    expect(amounts(printed[0]).join(' ')).toContain('4,300');
  });

  it('refuses with a named sentence and prints nothing when the sheet could not be built', async () => {
    const sheet = await openStatement();
    sheet.innerHTML = '';
    await userEvent.click(screen.getByTestId('print-document'));

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('could not be built');
    expect(printed).toHaveLength(0);
    expect(pagePrint).not.toHaveBeenCalled();
  });
});

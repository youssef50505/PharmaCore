import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { CustomerAccountModal } from '@/modules/customers/components/CustomerAccountModal';
import { json } from '@/test/helpers';

// the real builders run; only the frame that would talk to the printer is captured, so the test can read what the
// printer would have been handed
const printed: string[] = [];
vi.mock('@/shared/lib/print', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/shared/lib/print')>();
  return {
    ...real,
    printHtmlDocument: vi.fn((html: string) => { printed.push(html); return true; }),
  };
});

const me = { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '' };
const customer = {
  id: 42, code: '42', name_en: 'Mona Ali', name_ar: 'منى علي', phone: '01000000042', email: '',
  address: 'Cairo', allergies: '', chronic_conditions: '', notes: '', loyalty_points: 0, debt_balance: 180,
  credit_limit: null, next_refill_date: null, total_orders: 2, total_spent: 250,
};

/** An old customer: the shop carried a balance for her from before it recorded movements, then sold her 100 on credit. */
const statement = {
  customer: { id: 42, name_en: 'Mona Ali', name_ar: 'منى علي', phone: '01000000042' },
  from: '2026-11-01T00:00:00', to: '2026-11-30T00:00:00',
  opening_balance: 0,
  lines: [{ date: '2026-12-01T10:00:00', type: 'sale', reference: 'INV-1', description: 'Credit sale INV-1', description_ar: 'بيع آجل INV-1', debit: 100, credit: 0, balance: 100 }],
  closing_balance: 100, current_debt_balance: 180, unreconciled: 80,
};

/** Every money figure in a piece of markup, in document order: what the sheet says, not whether a node exists. */
const amounts = (html: string) => [...html.matchAll(/class="amount">([^<]+)</g)].map((m) => m[1].trim());

async function openStatement() {
  render(<AppProvider><CustomerAccountModal customer={customer as any} onClose={() => {}} /></AppProvider>);
  await waitFor(() => expect(screen.getByTestId('print-statement')).toBeEnabled());
  await userEvent.click(screen.getByTestId('print-statement'));
  return screen.findByTestId('statement-print');
}

describe('the printed customer statement is a document, not the app page', () => {
  let pagePrint: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    printed.length = 0;
    // the defect was `window.print()` on the app page: it must not be reached at all
    pagePrint = vi.spyOn(window, 'print').mockImplementation(() => {});
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
      if (url.includes('/statement')) return Promise.resolve(json(200, statement));
      return Promise.resolve(json(200, {}));
    }));
  });

  it('hands the printer a standalone A4 document that carries no part of the app', async () => {
    await openStatement();
    await userEvent.click(screen.getByTestId('print-document'));

    expect(pagePrint).not.toHaveBeenCalled();
    expect(printed).toHaveLength(1);
    const doc = printed[0];
    expect(doc.startsWith('<!DOCTYPE html>')).toBe(true);
    // the page is named: the print screen's own pages default to the 80mm slip, so an unnamed A4 sheet
    // would come out on a receipt roll
    expect(doc).toContain('@page document { size: A4');
    expect(doc).toContain('page: document');
    // the app around the sheet: the modal's own heading, its buttons, and the preview's label
    expect(doc).not.toContain('Statement ready to print');
    expect(doc).not.toContain('Download PDF');
    expect(doc).not.toContain('Customer account');
  });

  it('prints the same money the screen shows: opening, movements, bridge and the closing balance', async () => {
    const paper = await openStatement();
    await userEvent.click(screen.getByTestId('print-document'));

    const doc = printed[0];
    // the headline figures carry .amount on the sheet; the movement rows print in the table cells
    expect(amounts(doc)).toEqual(amounts(paper.innerHTML));
    expect(amounts(doc).join(' ')).toContain('180.00'); // what she actually owes
    expect(amounts(doc).join(' ')).toContain('80.00'); // the bridge the movements do not explain
    expect(doc).toContain('EGP 100.00'); // the one credit sale, as it stands in the movements table
    expect(doc).toContain('INV-1');
  });

  it('names the customer, the print date and the period the sheet covers', async () => {
    await openStatement();
    await userEvent.click(screen.getByTestId('print-document'));

    const doc = printed[0];
    expect(doc).toContain('Mona Ali');
    expect(doc).toContain('Printed');
    expect(doc).toContain('Period');
    expect(doc).toContain('01/11/2026'); // from
    expect(doc).toContain('30/11/2026'); // to
    expect(pagePrint).not.toHaveBeenCalled();
  });

  it('refuses with a named sentence and prints nothing when the sheet could not be built', async () => {
    const paper = await openStatement();
    // the sheet came back empty: there is no document to print, and half a statement on paper is worse than a message
    paper.innerHTML = '';
    await userEvent.click(screen.getByTestId('print-document'));

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('could not be built');
    expect(alert.textContent).toContain('nothing was printed');
    expect(printed).toHaveLength(0);
    expect(pagePrint).not.toHaveBeenCalled();
  });
});

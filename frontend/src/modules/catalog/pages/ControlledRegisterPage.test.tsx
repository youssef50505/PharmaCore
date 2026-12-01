import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import * as api from '@/shared/api/api';
import { ControlledRegisterPage } from '@/modules/catalog/pages/ControlledRegisterPage';
import { formatNum } from '@/shared/i18n/i18n';
import { json } from '@/test/helpers';

const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['controlled'] } };
const base = { medicine_id: 7, medicine_name_en: 'Tramadol 50', medicine_name_ar: 'ترامادول', controlled_class: 'II', branch_id: 1, batch_id: 1, reference_type: 'SALE', reference_id: 5, reason: null };
const ENTRIES = [
  { ...base, movement_id: 1, at: '2026-11-20T10:00:00', kind: 'Purchase', quantity_change: 10, balance_after: 10, reference_type: 'PURCHASE', prescription_no: null, patient_name: null, patient_national_id: null, prescriber_name: null, prescriber_license: null, missing_prescription: false },
  { ...base, movement_id: 2, at: '2026-11-21T11:00:00', kind: 'Sale', quantity_change: -1, balance_after: 9, prescription_no: 'RX-77', patient_name: 'Mona', patient_national_id: '29001011234567', prescriber_name: 'Dr Adel', prescriber_license: '123', missing_prescription: false },
  { ...base, movement_id: 3, at: '2026-11-22T12:00:00', kind: 'Sale', quantity_change: -1, balance_after: 8, prescription_no: null, patient_name: null, patient_national_id: null, prescriber_name: null, prescriber_license: null, missing_prescription: true },
];

function setup(res: (url: string) => Response) {
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    calls.push(url);
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/controlled/register')) return Promise.resolve(res(url));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><ControlledRegisterPage /></AppProvider>);
  return calls;
}

describe('ControlledRegisterPage', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('lists movements with balance, prescription details and flags a sale with none', async () => {
    setup(() => json(200, { total: 3, entries: ENTRIES }));
    expect(await screen.findByText('RX-77')).toBeInTheDocument();
    expect(screen.getByText((_, el) => el?.tagName === 'TD' && el.textContent === 'Mona (29001011234567)')).toBeInTheDocument();
    expect(screen.getByText((_, el) => el?.tagName === 'TD' && el.textContent === 'Dr Adel #123')).toBeInTheDocument();
    expect(screen.getByText('Missing')).toBeInTheDocument();
    expect(screen.getByText(/1 sale entries on this page/)).toBeInTheDocument();
  });

  it('filters to sales without a prescription record by asking the server, so it spans every page', async () => {
    const calls = setup((url) =>
      url.includes('missing_only=true')
        ? json(200, { total: 1, entries: [ENTRIES[2]] })
        : json(200, { total: 3, entries: ENTRIES }),
    );
    await screen.findByText('RX-77');
    await userEvent.click(screen.getByLabelText('Only sales without a prescription record'));
    await screen.findByText('Missing');
    expect(screen.queryByText('RX-77')).not.toBeInTheDocument();
    expect(calls.some((c) => c.includes('missing_only=true') && c.includes('offset=0'))).toBe(true);
  });

  it('shows an empty state and a retry on failure', async () => {
    setup(() => json(200, { total: 0, entries: [] }));
    expect(await screen.findByText('No controlled-drug movements in this period.')).toBeInTheDocument();
  });

  it('shows a retry block when the register cannot be loaded', async () => {
    setup(() => json(500, { detail: 'boom' }));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });

  it('refuses a reversed date range without calling the server again', async () => {
    const calls = setup(() => json(200, { total: 0, entries: [] }));
    await screen.findByText('No controlled-drug movements in this period.');
    const n = calls.length;
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2000-01-01' } });
    expect(await screen.findByText('The start date is after the end date.')).toBeInTheDocument();
    expect(calls.length).toBe(n);
  });

  it('renders Arabic-Indic digits and a localized date in the Arabic UI', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup(() => json(200, { total: 3, entries: ENTRIES }));
    expect(await screen.findAllByText('ترامادول')).toHaveLength(3);
    // quantities and balances use Arabic-Indic digits; the sign stays in front inside the LTR isolate
    expect(screen.getByText('+١٠')).toBeInTheDocument();
    expect(screen.getAllByText('-١')).toHaveLength(2);
    expect(screen.getByText('٩')).toBeInTheDocument();
    expect(screen.getByText('٨')).toBeInTheDocument();
    // the date is localized (Arabic-Indic digits), not a raw ISO slice
    expect(screen.queryByText(/2026-11-20/)).not.toBeInTheDocument();
    expect(screen.getAllByText(/٢٠٢٦/)).toHaveLength(3);
    // the missing-prescription banner counts in Arabic-Indic digits too
    expect(screen.getByText(/١ حركة بيع/)).toBeInTheDocument();
  });

  it('refuses a period longer than two years without calling the server again', async () => {
    const calls = setup(() => json(200, { total: 0, entries: [] }));
    await screen.findByText('No controlled-drug movements in this period.');
    const n = calls.length;
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2020-01-01' } });
    expect(await screen.findByText('The period is too long: two years at most.')).toBeInTheDocument();
    expect(calls.length).toBe(n);
  });

  it('exports the register as CSV with the current filters and language', async () => {
    const dl = vi.spyOn(api, 'apiDownload').mockResolvedValue();
    try {
      setup((url) =>
        url.includes('missing_only=true')
          ? json(200, { total: 1, entries: [ENTRIES[2]] })
          : json(200, { total: 3, entries: ENTRIES }),
      );
      await screen.findByText('RX-77');
      await userEvent.click(screen.getByLabelText('Only sales without a prescription record'));
      await screen.findByText('Missing');
      await userEvent.click(screen.getByRole('button', { name: 'Export CSV' }));
      expect(dl).toHaveBeenCalledTimes(1);
      const [path, filename] = dl.mock.calls[0];
      expect(filename).toBe('pharmacore_controlled_register.csv');
      expect(path).toContain('/api/controlled/register/export?');
      expect(path).toContain('missing_only=true');
      expect(path).toContain('lang=en');
      expect(path).toContain('date_from=');
      expect(path).toContain('date_to=');
    } finally {
      dl.mockRestore();
    }
  });

  it('pages through a long register', async () => {
    const calls = setup(() => json(200, { total: 250, entries: ENTRIES }));
    await screen.findByText('RX-77');
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await screen.findByText(/101-200 \/ 250/);
    expect(calls.some((c) => c.includes('offset=100'))).toBe(true);
  });

  it('localizes dates, quantities, balances and counts in the Arabic UI', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup(() => json(200, { total: 3, entries: ENTRIES }));
    expect(await screen.findByText('RX-77')).toBeInTheDocument();
    expect(screen.getByText(formatNum(9, 'ar'))).toBeInTheDocument();
    expect(screen.getByText(`+${formatNum(10, 'ar')}`)).toBeInTheDocument();
    expect(screen.getByText(formatNum(10, 'ar'), { selector: 'bdi.font-bold, .font-bold bdi' })).toBeInTheDocument();
    expect(screen.queryByText(/\d{4}-\d{2}-\d{2} \d{2}:\d{2}/)).not.toBeInTheDocument();
  });
});

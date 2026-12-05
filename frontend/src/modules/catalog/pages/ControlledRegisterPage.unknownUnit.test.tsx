/**
 * The controlled register leaves out rows whose unit the base-unit migration could not place, and reports how many:
 * an inspector reading the narcotics page must see that N rows are unclassified rather than a balance that silently
 * left them out.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ControlledRegisterPage } from '@/modules/catalog/pages/ControlledRegisterPage';

const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['controlled'] } };
const entry = { movement_id: 2, at: '2026-11-21T11:00:00', medicine_id: 7, medicine_name_en: 'Tramadol 50', medicine_name_ar: 'ترامادول', controlled_class: 'narcotic', branch_id: 1, batch_id: 1, kind: 'sale', quantity_change: -10, unit: 'tablet', units_per_box: 30, balance_after: -10, reference_type: 'SALE', reference_id: 5, reason: null, prescription_no: null, patient_name: null, patient_national_id: null, prescriber_name: null, prescriber_license: null, missing_prescription: false };

function setup(unknown: number, lang = 'en') {
  localStorage.clear();
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', lang);
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(new Response(JSON.stringify(user), { status: 200, headers: { 'content-type': 'application/json' } }));
    if (url.includes('/api/controlled/register')) {
      return Promise.resolve(new Response(JSON.stringify({ total: 1, entries: [entry], unknown_unit_rows: unknown, unknown_unit_row_ids: unknown ? [1] : [] }), { status: 200, headers: { 'content-type': 'application/json' } }));
    }
    return Promise.resolve(new Response(JSON.stringify([]), { status: 200, headers: { 'content-type': 'application/json' } }));
  }));
  render(<AppProvider><ControlledRegisterPage /></AppProvider>);
}

describe('Controlled register unknown-unit rows', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('says how many rows have no recorded unit', async () => {
    setup(1);
    expect(await screen.findByText('Rows with no recorded unit: 1. They are not counted in the balances below.')).toBeInTheDocument();
  });

  it('says nothing when every row has a unit', async () => {
    setup(0);
    expect(await screen.findByText('Tramadol 50')).toBeInTheDocument();
    expect(screen.queryByText(/no recorded unit/)).not.toBeInTheDocument();
  });

  it('says it in Arabic too', async () => {
    setup(1, 'ar');
    expect(await screen.findByText(/حركات من غير وحدة مسجلة/)).toBeInTheDocument();
  });
});

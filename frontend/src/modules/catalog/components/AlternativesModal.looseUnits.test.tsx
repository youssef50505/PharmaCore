/**
 * An opened box holds no whole boxes but still holds tablets. A substitute whose only stock is five loose tablets
 * was rendered as "Out of stock here" with the select button disabled, so a medicine on the shelf read as
 * unavailable. The card must show the opened box and stay selectable.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { AlternativesModal } from '@/modules/catalog/components/AlternativesModal';
import { json } from '@/test/helpers';

const USER = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'pharmacist', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const alt = (over: Record<string, any>) => ({
  id: 2, name_en: 'Amoxil 500', name_ar: 'أموكسيل ٥٠٠', brand_name: 'Amoxil', active_ingredient: 'Amoxicillin',
  strength: '500mg', dosage_form: 'Tablet', barcode: '2', selling_price: 20, available_boxes: 0,
  available_loose_units: 0, nearest_expiry: null, other_branches: [], ...over,
});
const SOURCE = alt({ id: 1, name_en: 'Augmentin 500', name_ar: 'أوجمنتين', available_boxes: 3, available_loose_units: 0 });

function setup(alternatives: any[]) {
  localStorage.clear();
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'en');
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
    if (url.includes('/api/clinical/alternatives')) return Promise.resolve(json(200, { source: SOURCE, exact_generics: alternatives, therapeutic_peers: [] }));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><AlternativesModal medicineId={1} branchId={1} onClose={() => {}} onSelect={() => {}} /></AppProvider>);
}

describe('AlternativesModal loose tablets', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('shows an opened box as stock and keeps the card selectable', async () => {
    setup([alt({ available_boxes: 0, available_loose_units: 5 })]);
    expect(await screen.findByText('Opened box: 5 tablets')).toBeInTheDocument();
    expect(screen.queryByText('Out of stock here')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Replace \/ Select/ })).toBeEnabled();
  });

  it('still says out of stock when there is neither a box nor a tablet', async () => {
    setup([alt({ available_boxes: 0, available_loose_units: 0 })]);
    expect(await screen.findByText('Out of stock here')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Replace \/ Select/ })).toBeDisabled();
  });

  it('names both numbers when the branch holds boxes and loose tablets', async () => {
    setup([alt({ available_boxes: 2, available_loose_units: 5 })]);
    expect(await screen.findByText('In stock: 2 boxes + 5 tablets')).toBeInTheDocument();
  });
});

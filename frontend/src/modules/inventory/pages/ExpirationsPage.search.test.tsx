import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ExpirationsPage } from '@/modules/inventory/pages/ExpirationsPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const batch = (id: number, nameAr: string, nameEn: string, batchNumber: string) => ({
  id, medicine_id: id, batch_number: batchNumber, quantity: 4, expiry_date: '2026-01-01', days_to_expiry: -30,
  medicine_name_en: nameEn, medicine_name_ar: nameAr, name_en: nameEn, name_ar: nameAr, value: 10, supplier_name: 'S',
});
const ROWS = [batch(11, 'أَسْبِرِين', 'Aspirin', 'A-1'), batch(12, 'صيدلية النور', 'Nour Pharmacy', 'B-2')];

describe('Expirations search folds Arabic spellings', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/expirations')) return Promise.resolve(json(200, { counts: { expired: 2 }, buckets: { expired: ROWS, critical_30: [], warning_90: [], safe: [] } }));
      return Promise.resolve(json(200, []));
    }));
  });

  const search = () => screen.getByPlaceholderText(/Search batches/i);

  it('finds a batch typed without the hamza, vowels or tatweel', async () => {
    render(<AppProvider><ExpirationsPage /></AppProvider>);
    await screen.findByText('Aspirin');
    fireEvent.change(search(), { target: { value: 'اسبرين' } });
    await waitFor(() => expect(screen.queryByText('Nour Pharmacy')).not.toBeInTheDocument());
    expect(screen.getByText('Aspirin')).toBeInTheDocument();
  });

  it('finds a name typed with haa instead of taa marbuta', async () => {
    render(<AppProvider><ExpirationsPage /></AppProvider>);
    await screen.findByText('Nour Pharmacy');
    fireEvent.change(search(), { target: { value: 'صيدليه' } });
    await waitFor(() => expect(screen.queryByText('Aspirin')).not.toBeInTheDocument());
    expect(screen.getByText('Nour Pharmacy')).toBeInTheDocument();
  });

  it('finds a batch number typed in Arabic-Indic digits', async () => {
    render(<AppProvider><ExpirationsPage /></AppProvider>);
    await screen.findByText('Aspirin');
    fireEvent.change(search(), { target: { value: 'A-١' } });
    await waitFor(() => expect(screen.queryByText('Nour Pharmacy')).not.toBeInTheDocument());
    expect(screen.getByText('Aspirin')).toBeInTheDocument();
  });
});

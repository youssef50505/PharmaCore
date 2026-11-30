import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSInsurancePicker, estimateShare, useEligiblePolicies } from '@/modules/pos/components/POSInsurancePicker';
import { json } from '@/test/helpers';

const USER = { id: 1, username: 'p', full_name_en: 'P', full_name_ar: 'ص', role: 'pharmacist', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const P = (over: object) => ({ id: 1, company_id: 5, company_name_en: 'MedLife', company_name_ar: 'ميدلايف', member_no: 'M1', coverage_pct: null, per_invoice_limit: null, valid_from: null, valid_to: null, is_active: true, ...over });

const Host: React.FC<{ customerId: number | '' }> = ({ customerId }) => {
  const pols = useEligiblePolicies(customerId);
  const [v, setV] = React.useState<number | ''>('');
  return <POSInsurancePicker policies={pols} value={v} onChange={setV} total={200} />;
};

describe('estimateShare', () => {
  it('applies the percentage, the invoice limit and never more than the total', () => {
    expect(estimateShare(200, { pct: 80, limit: null })).toBe(160);
    expect(estimateShare(200, { pct: 80, limit: 100 })).toBe(100);
    expect(estimateShare(50, { pct: 100, limit: 500 })).toBe(50);
    expect(estimateShare(0, { pct: 80, limit: null })).toBe(0);
  });
});

describe('POSInsurancePicker', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); });
  it('offers only active, in-date policies and shows the estimated split', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
      if (url.includes('/policies')) return Promise.resolve(json(200, [P({ id: 1 }), P({ id: 2, member_no: 'OLD', valid_to: '2020-01-01' }), P({ id: 3, member_no: 'OFF', is_active: false })]));
      if (url.includes('/api/insurance/companies')) return Promise.resolve(json(200, [{ id: 5, default_coverage_pct: 80, is_active: true }]));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><Host customerId={9} /></AppProvider>);
    expect(await screen.findByRole('option', { name: /M1/ })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /OLD/ })).toBeNull();
    expect(screen.queryByRole('option', { name: /OFF/ })).toBeNull();
    await userEvent.selectOptions(screen.getByLabelText('Insurance'), '1');
    expect(screen.getByText(/Company pays/).textContent).toMatch(/160/);
  });
  it('renders nothing for a walk-in customer', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(json(200, []))));
    const { container } = render(<AppProvider><Host customerId="" /></AppProvider>);
    expect(container.querySelector('select')).toBeNull();
  });
});

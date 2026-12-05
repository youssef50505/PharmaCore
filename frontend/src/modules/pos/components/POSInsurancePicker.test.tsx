import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { AppProvider } from '@/shared/state/AppContext';
import { POSInsurancePicker, estimateShare, useEligiblePolicies } from '@/modules/pos/components/POSInsurancePicker';
import { json } from '@/test/helpers';

const USER = { id: 1, username: 'p', full_name_en: 'P', full_name_ar: 'ص', role: 'pharmacist', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const P = (over: object) => ({ id: 1, company_id: 5, company_name_en: 'MedLife', company_name_ar: 'ميدلايف', member_no: 'M1', coverage_pct: null, per_invoice_limit: null, valid_from: null, valid_to: null, is_active: true, ...over });

const Host: React.FC<{ customerId: number | '' }> = ({ customerId }) => {
  const { policies: pols } = useEligiblePolicies(customerId);
  const [v, setV] = React.useState<number | ''>('');
  return <POSInsurancePicker policies={pols} value={v} onChange={setV} total={200} />;
};

const COMPANIES = [{ id: 5, default_coverage_pct: 80, is_active: true }];

const stubPolicies = (pols: object[]) => {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
    if (url.includes('/policies')) return Promise.resolve(json(200, pols));
    if (url.includes('/api/insurance/companies')) return Promise.resolve(json(200, COMPANIES));
    return Promise.resolve(json(200, []));
  }));
};

describe('estimateShare', () => {
  it('applies the percentage, the invoice limit and never more than the total', () => {
    expect(estimateShare(200, { pct: 80, limit: null })).toBe(160);
    expect(estimateShare(200, { pct: 80, limit: 100 })).toBe(100);
    expect(estimateShare(50, { pct: 100, limit: 500 })).toBe(50);
    expect(estimateShare(0, { pct: 80, limit: null })).toBe(0);
  });
});

describe('keyboard-first access', () => {
  it('the policy select carries an accessible label and takes focus through selectRef (Alt+I target)', () => {
    const ref = React.createRef<HTMLSelectElement>();
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
      return Promise.resolve(json(200, []));
    }));
    render(
      <AppProvider>
        <POSInsurancePicker
          policies={[{ id: 1, label: 'MedLife', pct: 80, limit: null, member_no: 'M1' }]}
          value={''}
          onChange={() => {}}
          total={200}
          selectRef={ref}
        />
      </AppProvider>,
    );
    const select = screen.getByRole('combobox', { name: 'Insurance policy' });
    expect(select).toBeInTheDocument();
    (ref.current as HTMLSelectElement | null)?.focus();
    expect(document.activeElement).toBe(select);
  });
});

describe('POSInsurancePicker', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); });
  it('offers only active, in-date policies and shows the estimated split', async () => {
    stubPolicies([P({ id: 1 }), P({ id: 2, member_no: 'OLD', valid_to: '2020-01-01' }), P({ id: 3, member_no: 'OFF', is_active: false })]);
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

describe('POSInsurancePicker policy validity follows the device calendar day', () => {
  // 00:30 on 2026-12-01 in Cairo (UTC+2) is still 2026-11-30 in UTC.
  const INSTANT = '2026-11-30T22:30:00Z';
  const POLS = [
    P({ id: 1, member_no: 'ENDS-YESTERDAY', valid_to: '2026-11-30' }),
    P({ id: 2, member_no: 'ENDS-TODAY', valid_to: '2026-12-01' }),
    P({ id: 3, member_no: 'STARTS-TODAY', valid_from: '2026-12-01' }),
    P({ id: 4, member_no: 'STARTS-TOMORROW', valid_from: '2026-12-02' }),
  ];
  const prevTz = process.env.TZ;
  afterEach(() => { vi.useRealTimers(); process.env.TZ = prevTz; });

  const renderAt = async (tz: string) => {
    process.env.TZ = tz;
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date(INSTANT));
    stubPolicies(POLS);
    render(<AppProvider><Host customerId={9} /></AppProvider>);
    await screen.findAllByRole('option', { name: /ENDS-TODAY|ENDS-YESTERDAY/ });
  };

  it('on a terminal set to the pharmacy timezone, keeps a policy that runs to today and drops yesterday\'s', async () => {
    await renderAt('Africa/Cairo');
    expect(screen.getByRole('option', { name: /ENDS-TODAY/ })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: /STARTS-TODAY/ })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /ENDS-YESTERDAY/ })).toBeNull();
    expect(screen.queryByRole('option', { name: /STARTS-TOMORROW/ })).toBeNull();
  });

  it('documents a remaining limitation: on a terminal left on UTC the picker follows the UTC day, not the pharmacy day', async () => {
    // localIsoDate reads the device clock, not PHARMACORE_TZ (see its docstring and the desktop guide),
    // so this test pins the known divergence instead of claiming unconditional Cairo alignment.
    await renderAt('UTC');
    // UTC day is 2026-11-30: the policy that expired yesterday in Cairo is still offered, and the one
    // starting today is hidden until UTC midnight.
    expect(screen.getByRole('option', { name: /ENDS-YESTERDAY/ })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /STARTS-TODAY/ })).toBeNull();
  });

  it('never builds the business day from toISOString (UTC day)', () => {
    const src = readFileSync(join(process.cwd(), 'src/modules/pos/components/POSInsurancePicker.tsx'), 'utf8');
    expect(src).not.toMatch(/toISOString\(\)\.slice/);
  });
});

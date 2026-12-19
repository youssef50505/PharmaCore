import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider, useApp } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { ExpirationsPage } from '@/modules/inventory/pages/ExpirationsPage';
import { MedicinesPage } from '@/modules/catalog/pages/MedicinesPage';
import { CustomersPage } from '@/modules/customers/pages/CustomersPage';
import { POSSalesHistoryTable } from '@/modules/pos/components/POSSalesHistoryTable';
import { json } from '@/test/helpers';
import { MedicineItem, SaleRecord } from '@/shared/types';

const ADMIN = {
  id: 1,
  username: 'admin',
  full_name_en: 'Owner',
  full_name_ar: 'المدير',
  role: 'admin',
  branch_id: 1,
  branch_name_en: 'Main',
  branch_name_ar: 'الرئيسي',
  email: 'a@b.c',
  permissions: { pages: ['pos', 'shifts', 'expirations', 'medicines', 'customers'] },
};

const MED_IBUPROFEN: MedicineItem = {
  id: 10,
  name_en: 'Ibuprofen 400mg',
  name_ar: 'إيبوبروفين ٤٠٠ مجم',
  brand_name: 'Brufen',
  active_ingredient: 'Ibuprofen',
  barcode: '123',
  category: 'Analgesics',
  manufacturer: 'Abbott',
  dosage_form: 'Tablet',
  strength: '400mg',
  package_size: '20 Tablets',
  purchase_price: 20,
  selling_price: 30,
  margin_percent: 33.3,
  min_stock: 5,
  storage_requirements: 'Room temp',
  image_url: '',
  strips_per_box: 2,
  tablets_per_strip: 10,
  available_tablets: 200,
  requires_prescription: false,
  is_active: true,
  available_quantity: 10,
  expired_quantity: 0,
  is_low_stock: false,
  nearest_expiry: '2027-12-01',
  nearest_batch_number: 'B100',
  days_to_expiry: 365,
  is_near_expiry: false,
  batches: [],
};

const SAMPLE_SALE: SaleRecord = {
  id: 101,
  invoice_number: 'INV-2026-0001',
  branch_id: 1,
  branch_name_en: 'Main',
  branch_name_ar: 'الرئيسي',
  customer_id: null,
  customer_name_en: '',
  customer_name_ar: '',
  customer_name: 'أحمد علي',
  cashier_id: 1,
  cashier_name_en: 'Owner',
  cashier_name_ar: 'المدير',
  subtotal: 30,
  discount_amount: 0,
  tax_amount: 0,
  total_amount: 30,
  total_cost: 20,
  profit: 10,
  amount_paid: 30,
  change_amount: 0,
  payment_method: 'cash',
  status: 'completed',
  loyalty_points_earned: 0,
  loyalty_points_redeemed: 0,
  notes: '',
  created_at: '2026-11-27T10:00:00Z',
  items: [],
};

const PageProbe: React.FC = () => {
  const { page } = useApp();
  return <div data-testid="active-page">{page}</div>;
};

describe('POS search normalization, open-shift banner, and i18n polish', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('matches Arabic alef normalization and Arabic-Indic barcode digits in POS search', async () => {
    const user = userEvent.setup();
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
        if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED_IBUPROFEN]));
        if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
        if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
        return Promise.resolve(json(200, []));
      })
    );

    render(
      <AppProvider>
        <POSPage />
      </AppProvider>
    );

    // Open search dialog via F2 button
    const searchBtn = await screen.findByRole('button', { name: /بحث.*F2/i });
    await user.click(searchBtn);

    const searchInput = await screen.findByPlaceholderText(/امسح الباركود/i);

    // "ايبوبروفين" (bare alef) matches "إيبوبروفين" (alef with hamza below)
    fireEvent.change(searchInput, { target: { value: 'ايبوبروفين' } });
    expect(await screen.findByText(/إيبوبروفين ٤٠٠ مجم/)).toBeInTheDocument();

    // "١٢٣" (Arabic-Indic digits) matches ASCII barcode "123"
    fireEvent.change(searchInput, { target: { value: '١٢٣' } });
    expect(await screen.findByText(/إيبوبروفين ٤٠٠ مجم/)).toBeInTheDocument();
  });

  it('shows "No Open Shift" warning banner when shift is null and navigates to shifts on click', async () => {
    const user = userEvent.setup();
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
        if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift: null }));
        if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
        return Promise.resolve(json(200, []));
      })
    );

    render(
      <AppProvider>
        <PageProbe />
        <POSPage />
      </AppProvider>
    );

    expect(
      await screen.findByText(/لا يمكن إصدار فواتير قبل فتح شيفت لهذا الفرع/)
    ).toBeInTheDocument();

    const openShiftBtn = screen.getByRole('button', { name: 'فتح شيفت الآن' });
    await user.click(openShiftBtn);
    await waitFor(() => expect(screen.getByTestId('active-page')).toHaveTextContent('shifts'));
  });

  it('hides "No Open Shift" warning banner when an open shift exists', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
        if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift: { id: 5, status: 'open' } }));
        if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
        return Promise.resolve(json(200, []));
      })
    );

    render(
      <AppProvider>
        <POSPage />
      </AppProvider>
    );

    await screen.findByRole('button', { name: /شاشة الكاشير/ });
    await waitFor(() => {
      expect(screen.queryByText(/لا يوجد شيفت مفتوح/)).toBeNull();
    });
  });

  it('renders Arabic headers and bilingual labels in POSSalesHistoryTable', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
        return Promise.resolve(json(200, []));
      })
    );

    render(
      <AppProvider>
        <POSSalesHistoryTable
          sales={[SAMPLE_SALE]}
          onViewReceipt={vi.fn()}
          onReturn={vi.fn()}
        />
      </AppProvider>
    );

    for (const h of ['الفاتورة', 'العميل', 'الكاشير', 'الدفع', 'الإجمالي', 'الحالة', 'إجراءات']) {
      expect(await screen.findByRole('columnheader', { name: h })).toBeInTheDocument();
    }
    expect(screen.getByText('نقدي')).toBeInTheDocument();
    expect(screen.getByText('مكتملة')).toBeInTheDocument();
    expect(screen.getByTitle('طباعة الإيصال')).toBeInTheDocument();
    expect(screen.getByTitle('تحميل PDF')).toBeInTheDocument();
    expect(screen.getByTitle('مرتجع مُصرَّح')).toBeInTheDocument();
  });

  it('renders Arabic headers in ExpirationsPage', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
        if (url.includes('/api/expirations')) {
          // an admin always receives the cost-value counts; only cost-blind roles get them omitted
          return Promise.resolve(json(200, { counts: { expired_value: 0, near_expiry_value: 0 }, buckets: { expired: [], critical_30: [], warning_90: [], safe: [] } }));
        }
        return Promise.resolve(json(200, []));
      })
    );

    render(
      <AppProvider>
        <ExpirationsPage />
      </AppProvider>
    );

    for (const h of ['الدواء', 'الفرع', 'رقم التشغيلة', 'تاريخ الصلاحية', 'الكمية (علب + أقراص)', 'قيمة التكلفة', 'إجراءات']) {
      expect(await screen.findByRole('columnheader', { name: h })).toBeInTheDocument();
    }
  });

  it('renders friendly onboarding empty states in MedicinesPage and CustomersPage', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
        return Promise.resolve(json(200, []));
      })
    );

    const { unmount } = render(
      <AppProvider>
        <MedicinesPage />
      </AppProvider>
    );

    expect(await screen.findByText('لا توجد أدوية بعد. ضيف أول دوا أو استورد ملف CSV')).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'كل الفئات' })).toBeInTheDocument();
    unmount();

    render(
      <AppProvider>
        <CustomersPage />
      </AppProvider>
    );

    expect(await screen.findByText('لا يوجد عملاء مسجلون بعد. ضيف أول عميل من زرار «عميل جديد».')).toBeInTheDocument();
  });
});

describe('POSPage shift state follows the server', () => {
  const banner = /قبل فتح شيفت|Sales are blocked until this branch has an open shift/;

  it('re-reads the shift when the till comes back into view, so a shift opened elsewhere clears the banner', async () => {
    let shift: any = null;
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
        if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift }));
        if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
        return Promise.resolve(json(200, []));
      })
    );

    render(
      <AppProvider>
        <POSPage />
      </AppProvider>
    );

    // the till was loaded before the drawer page opened the shift
    expect(await screen.findByText(banner)).toBeInTheDocument();

    // the shift is opened in the drawer page; coming back to the till must re-read it
    shift = { id: 9, status: 'open' };
    act(() => { window.dispatchEvent(new Event('focus')); });

    await waitFor(() => expect(screen.queryByText(banner)).not.toBeInTheDocument());
  });

  it('keeps the shift it already knows when a re-read fails, instead of claiming there is none', async () => {
    let fail = false;
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
        if (url.includes('/api/shifts/current')) {
          if (fail) return Promise.reject(new Error('network down'));
          return Promise.resolve(json(200, { branch_id: 1, shift: { id: 9, status: 'open' } }));
        }
        if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
        return Promise.resolve(json(200, []));
      })
    );

    render(
      <AppProvider>
        <POSPage />
      </AppProvider>
    );

    await waitFor(() => expect(screen.queryByText(banner)).not.toBeInTheDocument());

    fail = true;
    act(() => { window.dispatchEvent(new Event('focus')); });
    await waitFor(() => expect(screen.queryByText(banner)).not.toBeInTheDocument());
  });
});

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import * as api from '@/shared/api/api';
import { ControlledRegisterPage } from '@/modules/catalog/pages/ControlledRegisterPage';
import { json } from '@/test/helpers';

const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['controlled'] } };
const base = { medicine_id: 7, medicine_name_en: 'Tramadol 50', medicine_name_ar: 'ترامادول', controlled_class: 'narcotic', branch_id: 1, batch_id: 1, reference_type: 'SALE', reference_id: 5, reason: null, unit: 'tablet' };
const ENTRIES = [
  { ...base, movement_id: 1, at: '2026-11-20T10:00:00', kind: 'receipt', quantity_change: 10, balance_after: 10, reference_type: 'PURCHASE', prescription_no: null, patient_name: null, patient_national_id: null, prescriber_name: null, prescriber_license: null, missing_prescription: false },
  { ...base, movement_id: 2, at: '2026-11-21T11:00:00', kind: 'sale', quantity_change: -1, balance_after: 9, prescription_no: 'RX-77', patient_name: 'منى', patient_national_id: '29001011234567', prescriber_name: 'د عادل', prescriber_license: '123', missing_prescription: false },
  { ...base, movement_id: 3, at: '2026-11-22T12:00:00', kind: 'sale', quantity_change: -1, balance_after: 8, prescription_no: null, patient_name: null, patient_national_id: null, prescriber_name: null, prescriber_license: null, missing_prescription: true },
];

function setup(res: (url: string) => Response) {
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    calls.push(url);
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/controlled/register')) return Promise.resolve(res(url));
    return Promise.resolve(json(200, []));
  }));
  const { container } = render(<AppProvider><ControlledRegisterPage /></AppProvider>);
  return { calls, container };
}

describe('ControlledRegisterPage (Arabic)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('renders right-to-left with Arabic headings, columns, movement and class labels', async () => {
    const { container } = setup(() => json(200, { total: 3, entries: ENTRIES }));
    expect(await screen.findByText('سجل المواد المخدرة والخاضعة للرقابة')).toBeInTheDocument();
    expect(container.firstElementChild).toHaveAttribute('dir', 'rtl');
    // the two number columns now say which unit they count: the API reports tablet movements, so the header names tablets
    for (const h of ['التاريخ', 'الدواء', 'الجدول', 'الحركة', 'الكمية (أقراص)', 'الرصيد (أقراص)', 'الروشتة', 'المريض', 'الطبيب']) {
      expect(screen.getByText(h)).toBeInTheDocument();
    }
    expect(screen.getByText('استلام')).toBeInTheDocument();
    expect(screen.getAllByText('بيع')).toHaveLength(2);
    expect(screen.getAllByText('مخدر')).toHaveLength(3);
    expect(screen.getByText('ناقصة')).toBeInTheDocument();
    expect(screen.getByText('RX-77')).toBeInTheDocument();
    expect(screen.getByText(/منى \(29001011234567\)/)).toBeInTheDocument();
  });

  it('clicking the Arabic missing-prescription filter asks the server for the whole period', async () => {
    const { calls } = setup((url) =>
      url.includes('missing_only=true')
        ? json(200, { total: 1, entries: [ENTRIES[2]] })
        : json(200, { total: 3, entries: ENTRIES }),
    );
    await screen.findByText('RX-77');
    await userEvent.click(screen.getByLabelText('المبيعات بدون بيانات روشتة فقط'));
    await screen.findByText('ناقصة');
    expect(screen.queryByText('RX-77')).not.toBeInTheDocument();
    expect(calls.some((c) => c.includes('missing_only=true'))).toBe(true);
  });

  it('clicks through pagination with the Arabic buttons', async () => {
    const { calls } = setup(() => json(200, { total: 250, entries: ENTRIES }));
    await screen.findByText('RX-77');
    await userEvent.click(screen.getByRole('button', { name: 'التالي' }));
    await screen.findByText(/١٠١-٢٠٠ \/ ٢٥٠/);
    expect(calls.some((c) => c.includes('offset=100'))).toBe(true);
    await userEvent.click(screen.getByRole('button', { name: 'السابق' }));
    await screen.findByText(/١-١٠٠ \/ ٢٥٠/);
  });

  it('shows the reversed-range warning in Arabic without calling the server again', async () => {
    const { calls } = setup(() => json(200, { total: 0, entries: [] }));
    await screen.findByText('لا توجد حركات مواد خاضعة للرقابة في الفترة دي.');
    const n = calls.length;
    fireEvent.change(screen.getByLabelText('إلى'), { target: { value: '2000-01-01' } });
    expect(await screen.findByText('تاريخ البداية بعد تاريخ النهاية.')).toBeInTheDocument();
    expect(calls.length).toBe(n);
  });

  it('exports the register in Arabic with the current filters', async () => {
    const dl = vi.spyOn(api, 'apiDownload').mockResolvedValue();
    try {
      setup(() => json(200, { total: 3, entries: ENTRIES }));
      await screen.findByText('RX-77');
      await userEvent.click(screen.getByRole('button', { name: 'تصدير CSV' }));
      expect(dl).toHaveBeenCalledTimes(1);
      const [path] = dl.mock.calls[0];
      expect(path).toContain('/api/controlled/register/export?');
      expect(path).toContain('lang=ar');
      expect(path).not.toContain('missing_only=true');
    } finally {
      dl.mockRestore();
    }
  });

  it('warns in Arabic when the period is longer than two years', async () => {
    const { calls } = setup(() => json(200, { total: 0, entries: [] }));
    await screen.findByText('لا توجد حركات مواد خاضعة للرقابة في الفترة دي.');
    const n = calls.length;
    fireEvent.change(screen.getByLabelText('من'), { target: { value: '2020-01-01' } });
    expect(await screen.findByText('الفترة طويلة جدا: سنتين كحد أقصى.')).toBeInTheDocument();
    expect(calls.length).toBe(n);
  });

  it('shows the Arabic empty state when the filtered period has no missing prescriptions', async () => {
    setup((url) =>
      url.includes('missing_only=true')
        ? json(200, { total: 0, entries: [] })
        : json(200, { total: 3, entries: ENTRIES }),
    );
    await screen.findByText('RX-77');
    await userEvent.click(screen.getByLabelText('المبيعات بدون بيانات روشتة فقط'));
    expect(await screen.findByText('لا توجد مبيعات من غير بيانات روشتة في الفترة دي.')).toBeInTheDocument();
  });
});

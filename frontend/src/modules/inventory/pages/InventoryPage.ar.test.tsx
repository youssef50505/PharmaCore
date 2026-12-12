import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { InventoryPage } from '@/modules/inventory/pages/InventoryPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
// the row's money is the API's cost_value (whole boxes plus the loose tablets of an opened box), so the fixture
// carries it the way the server sends it to a role that may see cost
const mk = (id: number, q: number, en: string, ar: string) => ({ id, medicine_id: id, branch_id: 1, batch_number: `B${id}`, quantity: q, loose_units: 0, units_per_box: 10, purchase_price: 5, cost_value: q * 5, expiry_date: '2027-01-01', medicine_name_en: en, medicine_name_ar: ar, name_en: en, name_ar: ar, branch_name_en: 'Main', branch_name_ar: 'الرئيسي' });
const OVERVIEW = { valuation: {}, batches: [mk(1, 10, 'Panadol', 'بنادول'), mk(2, 4, 'Cataflam', 'كتافلام')], reorder_suggestions: [], movements: [] };

let posts: any[];
function setup() {
  posts = [];
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', 'ar');
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
    const method = (o?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (method !== 'GET') { posts.push({ url, body: o?.body ? JSON.parse(String(o.body)) : null }); return Promise.resolve(json(200, { adjusted_count: 1 })); }
    if (url.includes('/api/inventory/overview')) return Promise.resolve(json(200, OVERVIEW));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><InventoryPage /></AppProvider>);
}

describe('InventoryPage (Arabic)', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('shows Arabic tab names and the Arabic batch table headings and names', async () => {
    setup();
    expect(await screen.findByText('بنادول')).toBeInTheDocument();
    for (const t of ['أرصدة التشغيلات', 'تسوية / تالف / مرتجع', 'الجرد الفعلي', 'جرد بالسكان', 'سجل الحركات']) expect(screen.getByRole('button', { name: new RegExp(t.replace(/[\\/()]/g, '\\$&')) })).toBeInTheDocument();
    for (const h of ['الدواء', 'الفرع', 'رقم التشغيلة', 'الصلاحية', 'الكمية', 'قيمة التكلفة', 'الحالة']) expect(screen.getAllByText(h).length).toBeGreaterThan(0);
  });

  it('adjust tab: Arabic movement types and reason label', async () => {
    setup();
    await screen.findByText('بنادول');
    await userEvent.click(screen.getByRole('button', { name: /تسوية/ }));
    expect(await screen.findByRole('option', { name: 'زيادة مخزون (+)' })).toBeInTheDocument();
    for (const o of ['خفض مخزون (-)', 'تالف / مكسور (-)']) expect(screen.getByRole('option', { name: o })).toBeInTheDocument();
    // a supplier return books a credit note, which this screen cannot do: it points at the supplier page instead
    expect(screen.queryByRole('option', { name: 'مرتجع للمورد (-)' })).toBeNull();
    expect(screen.getByText(/اعملها من صفحة المورد/)).toBeInTheDocument();
    expect(screen.getByText('السبب / ملاحظات *')).toBeInTheDocument();
  });

  it('stocktake: Arabic headings, Arabic confirm text with net units, and an Arabic success message', async () => {
    setup();
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    fireEvent.click(await screen.findByRole('button', { name: /الجرد الفعلي/ }));
    for (const h of ['الدواء والتشغيلة', 'كمية النظام', 'الجرد الفعلي', 'الفرق']) expect((await screen.findAllByText(h)).length).toBeGreaterThan(0);
    await userEvent.type(screen.getByLabelText(/الجرد الفعلي: بنادول B1/), '٧');
    expect(screen.getByTestId('count-summary')).toHaveTextContent('اتعد');
    await userEvent.click(screen.getByRole('button', { name: 'اعتماد فروقات الجرد' }));
    expect(confirm).toHaveBeenCalledWith('تطبيق 1 تعديل في المخزون؟ الصافي -3 علبة.');
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body[0]).toMatchObject({ batch_id: 1, physical_quantity: 7, expected_quantity: 10 });
    expect(await screen.findByText(/تم اعتماد الجرد/)).toBeInTheDocument();
  });

  it('stocktake: the panel heading names the variance, the way the tab does', async () => {
    // the panel said «الجرد الفعلي للتشغيلات» while the tab beside it said «الجرد الفعلي»: the screen is the
    // count and its differences, and a heading that says "batches" describes neither
    setup();
    fireEvent.click(await screen.findByRole('button', { name: /الجرد الفعلي/ }));
    expect(await screen.findByRole('heading', { name: 'الجرد الفعلي والفروقات' })).toBeInTheDocument();
  });

  it('stocktake: Arabic info message when nothing was counted and nothing is sent', async () => {
    setup();
    fireEvent.click(await screen.findByRole('button', { name: /الجرد الفعلي/ }));
    await userEvent.click(await screen.findByRole('button', { name: 'اعتماد فروقات الجرد' }));
    expect(await screen.findByText('اكتب الجرد الفعلي لتشغيلة واحدة على الأقل الأول.')).toBeInTheDocument();
    expect(posts).toHaveLength(0);
  });
});

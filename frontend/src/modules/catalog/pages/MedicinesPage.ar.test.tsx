import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { MedicinesPage } from '@/modules/catalog/pages/MedicinesPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const MED = { id: 5, name_en: 'Panadol', name_ar: 'بنادول', brand_name: '', barcode: '1', category: 'General', total_stock: 10, min_stock: 2, purchase_price: 1, selling_price: 2, margin_percent: 50, is_active: true, available_quantity: 5, expired_quantity: 0, is_low_stock: false, batches: [], active_ingredient: '', storage_requirements: '', manufacturer: '' };

describe('MedicinesPage (Arabic)', () => {
  let writes: { url: string; method: string }[];
  beforeEach(() => {
    writes = [];
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.restoreAllMocks();
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      const method = (o?.method || 'GET').toUpperCase();
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (method !== 'GET') { writes.push({ url, method }); return Promise.resolve(json(200, { id: 9 })); }
      if (url.includes('/api/medicines/') && url.includes('/history')) return Promise.resolve(json(200, []));
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
      return Promise.resolve(json(200, []));
    }));
  });

  it('shows the Arabic search box, filters, add button and table headings', async () => {
    render(<AppProvider><MedicinesPage /></AppProvider>);
    expect(await screen.findByText('بنادول')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('بحث بالاسم العربي/الإنجليزي، الباركود أو المادة الفعالة...')).toBeInTheDocument();
    expect(screen.getByLabelText('تصفية بالفئة')).toBeInTheDocument();
    expect(screen.getByText('نواقص فقط')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /إضافة دواء/ })).toBeInTheDocument();
    for (const h of ['الدواء / المادة الفعالة', 'الباركود والفئة', 'الشكل والتركيز', 'الشراء / البيع', 'الرصيد المتاح', 'أقرب صلاحية (FEFO)']) expect(screen.getByText(h)).toBeInTheDocument();
    expect(screen.getByText('نفد المخزون')).toBeInTheDocument();
  });

  it('asks the Arabic deactivate question with the Arabic name and sends nothing when declined', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    render(<AppProvider><MedicinesPage /></AppProvider>);
    await screen.findByText('بنادول');
    const btn = document.querySelector('button[title*="إيقاف"], button[aria-label*="إيقاف"]') as HTMLElement;
    fireEvent.click(btn);
    expect(confirm).toHaveBeenCalledWith('هل تريد إيقاف بنادول؟');
    expect(writes).toHaveLength(0);
  });

  it('opens the add form with Arabic labels, controlled-drug options and the opening batch block', async () => {
    render(<AppProvider><MedicinesPage /></AppProvider>);
    await screen.findByText('بنادول');
    await userEvent.click(screen.getByRole('button', { name: /إضافة دواء/ }));
    expect(await screen.findByText('إضافة دواء جديد')).toBeInTheDocument();
    for (const l of ['الاسم بالإنجليزية *', 'المادة الفعالة', 'الباركود *', 'الشركة المصنعة', 'التصنيف', 'الشكل الدوائي', 'التركيز', 'حجم العبوة', 'سعر الشراء (ج.م) *', 'سعر البيع (ج.م) *', 'حد المخزون الأدنى', 'ظروف التخزين']) {
      expect(screen.getByText(l)).toBeInTheDocument();
    }
    expect(screen.getByRole('option', { name: 'مخدر' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'مؤثر عقلي' })).toBeInTheDocument();
    expect(screen.getByText('بيانات التشغيلة الافتتاحية')).toBeInTheDocument();
  });

  it('opens the history dialog with Arabic section titles', async () => {
    render(<AppProvider><MedicinesPage /></AppProvider>);
    await screen.findByText('بنادول');
    await userEvent.click(screen.getByTitle('السجل والتشغيلات'));
    expect(await screen.findByText('التشغيلات الحالية (FEFO)')).toBeInTheDocument();
    expect(screen.getByText('سجل الحركات')).toBeInTheDocument();
    expect(screen.getByText(/سعر البيع/)).toBeInTheDocument();
  });
});

/**
 * The Medicines page has one import path, and it is the good one.
 *
 * The toolbar's CSV button used to post the file to /api/medicines/import/csv, which reads barcode, names, prices and
 * the stock columns and silently drops strips_per_box and tablets_per_strip: a catalogue imported from the page could
 * not be sold by strip, and nothing said why. The page's other import button already opened the catalogue importer,
 * which previews the file, reports the columns it could not use and keeps the pack. This pins that the page keeps a
 * single import entry point, pointing at that importer.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { MedicinesPage } from '@/modules/catalog/pages/MedicinesPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const MED = { id: 5, name_en: 'Panadol', name_ar: 'بنادول', brand_name: '', barcode: '1', category: 'General', total_stock: 10, min_stock: 2, purchase_price: 1, selling_price: 2, margin_percent: 50, is_active: true };

describe('MedicinesPage import path', () => {
  let posts: string[];
  beforeEach(() => {
    posts = [];
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      const method = (o?.method || 'GET').toUpperCase();
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (method !== 'GET') { posts.push(url); return Promise.resolve(json(200, {})); }
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
      return Promise.resolve(json(200, []));
    }));
  });

  it('opens the catalogue importer instead of posting the file to the lossy route', async () => {
    render(<AppProvider><MedicinesPage /></AppProvider>);
    await screen.findByText('بنادول');

    // the toolbar's import action
    fireEvent.click(screen.getByText('استيراد الكتالوج والأسعار'));

    // the catalogue importer is on screen: it offers its template and asks for a file to preview
    expect(await screen.findByText('نزّل نموذج فاضي')).toBeTruthy();
    expect(posts.filter((u) => u.includes('/api/medicines/import/csv'))).toHaveLength(0);
  });

  it('has no second upload control that could reach the lossy route', async () => {
    render(<AppProvider><MedicinesPage /></AppProvider>);
    await screen.findByText('بنادول');
    // one import entry point in the toolbar, and it is the one above
    const importButtons = screen.getAllByText(/استيراد الكتالوج والأسعار/);
    expect(importButtons).toHaveLength(1);
    expect(document.querySelector('input[type="file"][accept=".csv"]')).toBeNull();
  });
});

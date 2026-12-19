/**
 * #2549: the inventory screen shows expired stock as its own line, and the total it shows is the figure account 1200
 * carries. The backend test owns the numbers (test_valuation_expired_line_2549.py); this one owns what the manager
 * reads on the screen: the expired line present, the total present, and the active figure not silently inflated by it.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { InventoryPage } from '@/modules/inventory/pages/InventoryPage';
import { json } from '@/test/helpers';

const person = {
  id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin',
  branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c',
};

const VALUATION = {
  total_active_units: 24, total_active_units_unit: 'box_equivalent', total_batches: 2, retail_value: 216,
  // the demo shop's own shape: active 140,230.00, expired 1,064.00, total 141,294.00 (the ledger's 1200)
  cost_value: 140230, expired_cost_value: 1064, non_sellable_cost_value: 0, cost_value_total: 141294,
  potential_profit: 50000,
};

function mount(lang: 'en' | 'ar', valuation: any) {
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', lang);
  vi.stubGlobal('fetch', vi.fn((url: any) => {
    const path = String(url);
    if (path.includes('/api/auth/me')) return Promise.resolve(json(200, person));
    if (path.includes('/api/inventory/overview')) {
      return Promise.resolve(json(200, { valuation, batches: [], batches_total: 0, reorder_suggestions: [], movements: [] }));
    }
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><InventoryPage /></AppProvider>);
}

const strip = (t: string) => t.replace(/[؜‎‏⁦-⁩]/g, '');

describe('Inventory page — the expired line and the total (#2549)', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('shows expired stock as its own line beside the active figure, and the total that ties to 1200', async () => {
    mount('en', VALUATION);
    expect(await screen.findByText('Cost Valuation')).toBeInTheDocument();
    expect(screen.getByText(/Expired:/)).toBeInTheDocument();
    expect(screen.getByText(/Total at cost \(ties to account 1200\):/)).toBeInTheDocument();
    const text = strip(document.body.textContent || '');
    expect(text).toContain('1,064');       // the expired line
    expect(text).toContain('141,294');     // the total, the ledger's figure
    expect(text).toContain('140,230');     // the active figure, unchanged
  });

  it('does not print a zero line, because a zero says nothing', async () => {
    mount('en', { ...VALUATION, non_sellable_cost_value: 0 });
    await screen.findByText('Cost Valuation');
    expect(screen.queryByText(/Not sellable:/)).not.toBeInTheDocument();
  });

  it('says both lines in Arabic', async () => {
    mount('ar', VALUATION);
    expect(await screen.findByText('تقييم التكلفة')).toBeInTheDocument();
    expect(screen.getByText(/منتهي الصلاحية:/)).toBeInTheDocument();
    expect(screen.getByText(/الإجمالي بالتكلفة/)).toBeInTheDocument();
  });

  it('puts the goods on the road in the total, so every line under it adds up to the ledger figure', async () => {
    // a shop with a transfer shipped and not received: 80.00 sits in no batch row while 1200 still carries it, so
    // the total has to be 141,294.00 + 80.00 and the lines under it have to reach the same figure
    mount('en', { ...VALUATION, in_transit_cost_value: 80, cost_value_with_in_transit: 140310,
                  cost_value_total_with_in_transit: 141374 });
    await screen.findByText('Cost Valuation');
    expect(screen.getByText(/In transit:/)).toBeInTheDocument();
    const text = strip(document.body.textContent || '');
    expect(text).toContain('80');                    // the in-transit line
    expect(text).toContain('141,374');               // the total, 141,294 + 80
    expect(text).not.toContain('141,294');           // the total is not the batch-row figure on its own
    expect(screen.getByText(/Total at cost \(ties to account 1200\):/)).toBeInTheDocument();
  });

  it('does not print an in-transit line when nothing is on the road', async () => {
    mount('en', VALUATION);
    await screen.findByText('Cost Valuation');
    expect(screen.queryByText(/In transit:/)).not.toBeInTheDocument();
  });

  it('leaves the screen as it was when the server sends no expired figure (an older server)', async () => {
    mount('en', { total_active_units: 24, total_batches: 2, retail_value: 216, cost_value: 120, potential_profit: 96 });
    expect(await screen.findByText('Cost Valuation')).toBeInTheDocument();
    expect(screen.queryByText(/Expired:/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Total at cost/)).not.toBeInTheDocument();
  });
});

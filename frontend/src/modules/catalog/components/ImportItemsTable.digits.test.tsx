import React from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ImportItemsTable } from '@/modules/catalog/components/ImportItemsTable';
import { formatNum } from '@/shared/i18n/i18n';

afterEach(() => localStorage.clear());

// D46: the opening-stock line printed raw Western digits in the Arabic UI while every other number in the table used the Arabic digit style
describe('ImportItemsTable opening stock line', () => {
  const item = { action: 'create', lines: [2], label: 'Panadol', issues: [], opening_stock: { units: 1200, lots: 3 } } as any;
  it('uses Arabic digits in the Arabic UI', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    render(<AppProvider><ImportItemsTable items={[item]} counts={{ create: 1 }} total={1} truncated={false} initialFilter="all" /></AppProvider>);
    const line = screen.getByTestId('opening-stock-line').textContent || '';
    expect(line).toContain(formatNum(1200, 'ar'));
    expect(line).toContain(formatNum(3, 'ar'));
    expect(line).not.toMatch(/[0-9]/);
  });
  it('keeps English digits in English', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    render(<AppProvider><ImportItemsTable items={[item]} counts={{ create: 1 }} total={1} truncated={false} initialFilter="all" /></AppProvider>);
    expect(screen.getByTestId('opening-stock-line').textContent).toBe('Opening stock: 1,200 units in 3 batch(es)');
  });
});

import React from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ImportItemsTable } from '@/modules/catalog/components/ImportItemsTable';

afterEach(() => localStorage.clear());

// #1729: the conflict row said "تعارض" and then explained it in English with the spreadsheet's keys.
describe('ImportItemsTable conflict row in Arabic', () => {
  const item = {
    action: 'conflict',
    lines: [2, 3],
    label: 'Panadol Extra',
    issues: [],
    reason: "Rows 2, 3 are the same product but disagree (name_en: 'Panadol Extra' vs 'Panadol Extra (second line)').",
    conflict_fields: [{ field: 'name_en', values: ['Panadol Extra', 'Panadol Extra (second line)'] }],
  } as any;

  it('explains the conflict in Arabic', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    render(<AppProvider><ImportItemsTable items={[item]} counts={{ conflict: 1 }} total={1} truncated={false} initialFilter="all" /></AppProvider>);
    const text = document.body.textContent || '';
    expect(text).toContain('الاسم الإنجليزي');
    expect(text).toContain('Panadol Extra (second line)');
    expect(text).not.toContain('disagree');
  });

  it('still explains it in English on the English screen', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    render(<AppProvider><ImportItemsTable items={[item]} counts={{ conflict: 1 }} total={1} truncated={false} initialFilter="all" /></AppProvider>);
    expect(document.body.textContent).toContain('English name');
    expect(document.body.textContent).toContain('disagree');
  });
});

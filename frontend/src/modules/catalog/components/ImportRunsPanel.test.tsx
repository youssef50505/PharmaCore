import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { ImportRunsPanel } from '@/modules/catalog/components/ImportRunsPanel';
import { json } from '@/test/helpers';

const RUN = { id: 7, kind: 'price_list', filename: 'eda.csv', file_sha256: 'b'.repeat(64), rows_total: 10, created: 0, updated: 8, unchanged: 1, skipped: 1, source_label: 'EDA Nov', username: 'admin', created_at: '2026-11-20T10:00:00' };

describe('ImportRunsPanel', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('lists the runs and opens the skipped rows of one', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/auth/me')) return Promise.resolve(json(200, { id: 1, username: 'admin', full_name_en: 'O', full_name_ar: 'م', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'ر', email: 'a@b.c' }));
        if (url.includes('/import/runs/7')) {
          return Promise.resolve(json(200, { ...RUN, options: {}, summary: { counts: { unmatched: 1 }, stats: { official_prices: 8, selling_prices: 3, batches_capped: 2 }, skipped_total: 1, skipped: [{ action: 'unmatched', lines: [9], label: 'Unknown drug', issues: [] }] } }));
        }
        if (url.includes('/import/runs')) return Promise.resolve(json(200, [RUN]));
        return Promise.resolve(json(200, []));
      }),
    );
    const u = userEvent.setup();
    render(<AppProvider><ImportRunsPanel /></AppProvider>);
    const row = (await screen.findByText('eda.csv')).closest('tr')!;
    expect(row).toHaveTextContent('Price list');
    expect(row).toHaveTextContent('EDA Nov');
    expect(row).toHaveTextContent('admin');
    await u.click(within(row).getByRole('button', { name: 'Details' }));
    const details = await screen.findByTestId('run-details');
    expect(details).toHaveTextContent('Unknown drug');
    expect(details).toHaveTextContent('Shelf batches capped: 2');
  });

  it('says so when no import was applied yet', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(json(200, []))));
    render(<AppProvider><ImportRunsPanel /></AppProvider>);
    expect(await screen.findByText('No import has been applied yet.')).toBeTruthy();
  });
});

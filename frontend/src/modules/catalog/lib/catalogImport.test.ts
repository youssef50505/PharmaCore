import { describe, expect, it } from 'vitest';
import {
  buildImportForm,
  canImportCatalog,
  checkImportFile,
  clampPct,
  DEFAULT_OPTIONS,
  ISSUE_LABEL,
  labelOf,
  MAX_FILE_BYTES,
  normalizeKind,
  writeSummary,
} from '@/modules/catalog/lib/catalogImport';

describe('catalog import helpers', () => {
  it('only the owner and the pharmacist (old inventory manager included) may import', () => {
    expect(canImportCatalog('admin')).toBe(true);
    expect(canImportCatalog('pharmacist')).toBe(true);
    expect(canImportCatalog('inventory_manager')).toBe(true);
    // the API lets an owner-role account through every 'admin' check (ROLE_ALIASES owner -> admin)
    expect(canImportCatalog('owner')).toBe(true);
    expect(canImportCatalog('assistant')).toBe(false);
    expect(canImportCatalog('delivery')).toBe(false);
    expect(canImportCatalog(undefined)).toBe(false);
  });

  it('checks the file before it is sent', () => {
    expect(checkImportFile({ name: 'list.csv', size: 10 })).toBe('ok');
    expect(checkImportFile({ name: 'LIST.XLSX', size: 10 })).toBe('ok');
    expect(checkImportFile({ name: 'old.xls', size: 10 })).toBe('old_excel');
    expect(checkImportFile({ name: 'photo.png', size: 10 })).toBe('bad_type');
    expect(checkImportFile({ name: 'a.csv', size: 0 })).toBe('empty');
    expect(checkImportFile({ name: 'a.csv', size: MAX_FILE_BYTES + 1 })).toBe('too_big');
    expect(checkImportFile({ name: 'a.csv', size: MAX_FILE_BYTES })).toBe('ok');
  });

  it('keeps the price limit inside what the server accepts', () => {
    expect(clampPct(50)).toBe(50);
    expect(clampPct(0)).toBe(1);
    expect(clampPct(-5)).toBe(1);
    expect(clampPct(5000)).toBe(1000);
    expect(clampPct(Number.NaN)).toBe(50);
    expect(clampPct(12.6)).toBe(13);
  });

  it('builds the multipart form the API expects', () => {
    const file = new File(['a,b'], 'f.csv', { type: 'text/csv' });
    const fd = buildImportForm(file, { ...DEFAULT_OPTIONS, overwrite: true, max_price_change_pct: 0 }, { expected_sha256: 'x'.repeat(64) });
    expect((fd.get('file') as File).name).toBe('f.csv');
    expect(fd.get('overwrite')).toBe('true');
    expect(fd.get('generate_missing_barcodes')).toBe('false');
    expect(fd.get('allow_large_price_changes')).toBe('false');
    expect(fd.get('max_price_change_pct')).toBe('1');
    expect(fd.get('add_stock_to_existing')).toBe('false');
    expect(buildImportForm(file, { ...DEFAULT_OPTIONS, add_stock_to_existing: true }).get('add_stock_to_existing')).toBe('true');
    expect(fd.get('expected_sha256')).toBe('x'.repeat(64));
  });

  it('summarizes what an apply would write', () => {
    expect(writeSummary({ create: 3, update: 2, error: 1, conflict: 1, unmatched: 2, held: 1, unchanged: 9 })).toEqual({
      create: 3,
      update: 2,
      writes: 5,
      skipped: 5,
      unchanged: 9,
    });
    expect(writeSummary({})).toEqual({ create: 0, update: 0, writes: 0, skipped: 0, unchanged: 0 });
  });

  it('accepts both spellings of the kind the server returns', () => {
    expect(normalizeKind('price_list')).toBe('price-list');
    expect(normalizeKind('price-list')).toBe('price-list');
    expect(normalizeKind('catalog')).toBe('catalog');
  });

  it('shows the raw code when a label is unknown instead of hiding it', () => {
    expect(labelOf(ISSUE_LABEL, 'bad_gtin', 'ar')).toMatch(/[\u0600-\u06FF]/);
    expect(labelOf(ISSUE_LABEL, 'brand_new_code', 'en')).toBe('brand_new_code');
  });
});

import { describe, expect, it } from 'vitest';
import { conflictText, issueText, type ImportItem } from './catalogImport';

// #1729: the reason under a conflict row was one English sentence with the spreadsheet's own column keys, printed
// under an Arabic status. The structure now comes from the backend, so the sentence is built in the screen's language.
const conflict = {
  action: 'conflict',
  lines: [2, 3],
  label: 'Panadol Extra',
  issues: [],
  reason: "Rows 2, 3 are the same product but disagree (name_en: 'Panadol Extra' vs 'Panadol Extra (second line)'; purchase_price: '15.76' vs '20.00').",
  conflict_fields: [
    { field: 'name_en', values: ['Panadol Extra', 'Panadol Extra (second line)'] },
    { field: 'purchase_price', values: ['15.76', '20.00'] },
  ],
} as unknown as ImportItem;

describe('conflictText', () => {
  it('names the fields in Arabic and shows both values, with no raw column keys', () => {
    const text = conflictText(conflict, 'ar');
    expect(text).toContain('الاسم الإنجليزي');
    expect(text).toContain('سعر الشراء');
    expect(text).toContain('Panadol Extra (second line)');
    expect(text).toContain('20.00');
    expect(text).not.toMatch(/name_en|purchase_price/);
    expect(text).not.toMatch(/Rows|disagree/);
  });

  it('keeps an English sentence for the English screen', () => {
    const text = conflictText(conflict, 'en');
    expect(text).toContain('English name');
    expect(text).toContain('Purchase price');
    expect(text).toContain('vs');
  });

  it('falls back to the backend sentence when the payload has no structure', () => {
    const bare = { ...conflict, conflict_fields: undefined } as unknown as ImportItem;
    expect(conflictText(bare, 'ar')).toBe(conflict.reason);
  });
});

describe('issueText', () => {
  it('says which field and which value in Arabic', () => {
    const text = issueText({ code: 'bad_number', field: 'purchase_price', message: "purchase_price: 'abc' is not a number.", level: 'error', value: 'abc' }, 'ar');
    expect(text).toContain('الرقم غير صحيح');
    expect(text).toContain('سعر الشراء');
    expect(text).toContain('abc');
    expect(text).not.toMatch(/purchase_price/);
  });

  it('keeps the backend wording for the English screen', () => {
    const text = issueText({ code: 'bad_number', field: 'purchase_price', message: "purchase_price: 'abc' is not a number.", level: 'error' }, 'en');
    expect(text).toContain("purchase_price: 'abc' is not a number.");
  });
});

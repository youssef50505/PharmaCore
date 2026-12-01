import { describe, expect, it } from 'vitest';
import { matchesSearch, normalizeSearch } from '@/shared/lib/searchText';

describe('normalizeSearch', () => {
  it('unifies alef, yaa, taa marbuta and strips diacritics and tatweel', () => {
    expect(normalizeSearch('أَحمد')).toBe(normalizeSearch('احمد'));
    expect(normalizeSearch('إيمان')).toBe(normalizeSearch('ايمان'));
    expect(normalizeSearch('مستشفى')).toBe(normalizeSearch('مستشفي'));
    expect(normalizeSearch('صيدلية')).toBe(normalizeSearch('صيدليه'));
    expect(normalizeSearch('كــــهرباء')).toBe(normalizeSearch('كهرباء'));
  });
  it('turns Arabic-Indic and Persian digits into ASCII', () => {
    expect(normalizeSearch('فاتورة ١٢٣ ۴۵')).toBe('فاتوره 123 45');
  });
  it('lowercases and collapses spaces', () => {
    expect(normalizeSearch('  Rent   MARCH ')).toBe('rent march');
    expect(normalizeSearch(null)).toBe('');
  });
});

describe('matchesSearch', () => {
  it('empty or blank query matches everything', () => {
    expect(matchesSearch('anything', '')).toBe(true);
    expect(matchesSearch('anything', '   ')).toBe(true);
  });
  it('matches partial words in any order', () => {
    expect(matchesSearch('إيجار الفرع الرئيسي مارس', 'مارس ايجار')).toBe(true);
    expect(matchesSearch('إيجار الفرع', 'كهرباء')).toBe(false);
  });
  it('special characters are plain text, not patterns', () => {
    expect(matchesSearch('discount 50% (cash)', '50%')).toBe(true);
    expect(matchesSearch('discount 500', '50%')).toBe(false);
    expect(matchesSearch('a.b', '.*')).toBe(false);
  });
  it('digits typed in Arabic find ASCII numbers', () => {
    expect(matchesSearch('Invoice 1061', '١٠٦١')).toBe(true);
  });
  it('the ڤ spelling matches ف both ways', () => {
    expect(matchesSearch('ڤولتارين 50 مجم', 'فولتارين')).toBe(true);
    expect(matchesSearch('فولتارين', 'ڤولتارين')).toBe(true);
  });
  it('direction marks and zero-width characters in the query or the text are ignored', () => {
    expect(matchesSearch('فيتامين ج', 'فيتامين \u200fج')).toBe(true);
    expect(matchesSearch('فيتامين\u200e ج', 'فيتامين ج\u200b')).toBe(true);
  });
});

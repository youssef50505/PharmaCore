import { describe, expect, it } from 'vitest';
import { csvCell } from '@/shared/lib/csvCell';

describe('csvCell', () => {
  it('quotes the value and doubles inner quotes', () => {
    expect(csvCell('say "hi", ok')).toBe('"say ""hi"", ok"');
  });
  it('neutralises spreadsheet formulas with a leading single quote', () => {
    expect(csvCell('=HYPERLINK("http://x")')).toBe('"\'=HYPERLINK(""http://x"")"');
    expect(csvCell('+1+1')).toBe('"\'+1+1"');
    expect(csvCell('@SUM(A1)')).toBe('"\'@SUM(A1)"');
    expect(csvCell('-cmd')).toBe('"\'-cmd"');
    expect(csvCell('\tcmd')).toBe('"\'\tcmd"');
  });
  it('leaves plain numbers, including negatives, alone', () => {
    expect(csvCell(-50)).toBe('"-50"');
    expect(csvCell('-50.25')).toBe('"-50.25"');
    expect(csvCell('+5')).toBe('"+5"');
  });
  it('turns null and undefined into an empty cell', () => {
    expect(csvCell(null)).toBe('""');
    expect(csvCell(undefined)).toBe('""');
  });
});

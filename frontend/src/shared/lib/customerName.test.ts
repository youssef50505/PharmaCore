import { describe, expect, it } from 'vitest';
import { customerDisplayName } from '@/shared/lib/customerName';

const reg = { customer_name: 'Mahmoud El-Gamal', customer_name_en: 'Mahmoud El-Gamal', customer_name_ar: 'محمود الجمل' };

describe('customerDisplayName', () => {
  it('registered customer: Arabic name in Arabic, English in English', () => {
    expect(customerDisplayName(reg, 'ar')).toBe('محمود الجمل');
    expect(customerDisplayName(reg, 'en')).toBe('Mahmoud El-Gamal');
  });
  it('a name typed by hand is never replaced', () => {
    expect(customerDisplayName({ ...reg, customer_name: 'Hajja Samira' }, 'ar')).toBe('Hajja Samira');
  });
  it('walk-in: falls back to the localized placeholder', () => {
    const w = { customer_name: '', customer_name_en: 'Walk-in Customer', customer_name_ar: 'عميل نقدي' };
    expect(customerDisplayName(w, 'ar')).toBe('عميل نقدي');
    expect(customerDisplayName(w, 'en')).toBe('Walk-in Customer');
  });
  it('Arabic view with no Arabic name keeps the English one', () => {
    expect(customerDisplayName({ customer_name: 'John', customer_name_en: 'John', customer_name_ar: '' }, 'ar')).toBe('John');
  });
});

import { customerRecordName } from '@/shared/lib/customerName';
describe('customerRecordName', () => {
  it('follows the UI language and falls back to whichever name exists', () => {
    expect(customerRecordName({ name_en: 'Mostafa Kamel', name_ar: 'مصطفى كامل' }, 'ar')).toBe('مصطفى كامل');
    expect(customerRecordName({ name_en: 'Mostafa Kamel', name_ar: 'مصطفى كامل' }, 'en')).toBe('Mostafa Kamel');
    expect(customerRecordName({ name_en: 'سلمى', name_ar: '' }, 'ar')).toBe('سلمى');
    expect(customerRecordName({ name_en: '', name_ar: 'سلمى' }, 'en')).toBe('سلمى');
  });
});

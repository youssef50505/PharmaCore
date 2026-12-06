import { afterEach, describe, expect, it, vi } from 'vitest';
import { printFailureNotice, printPage } from '@/shared/lib/print';

describe('printPage', () => {
  afterEach(() => { vi.restoreAllMocks(); document.documentElement.removeAttribute('dir'); document.documentElement.removeAttribute('lang'); });

  it('prints right-to-left in Arabic and restores direction afterwards', () => {
    document.documentElement.setAttribute('dir', 'ltr');
    let seenDir = '';
    vi.spyOn(window, 'print').mockImplementation(() => { seenDir = document.documentElement.getAttribute('dir') || ''; });
    printPage('ar');
    expect(seenDir).toBe('rtl');
    window.dispatchEvent(new Event('afterprint'));
    expect(document.documentElement.getAttribute('dir')).toBe('ltr');
  });

  it('prints left-to-right in English and clears attributes it added', () => {
    const spy = vi.spyOn(window, 'print').mockImplementation(() => {});
    printPage('en');
    expect(spy).toHaveBeenCalledTimes(1);
    expect(document.documentElement.getAttribute('dir')).toBe('ltr');
    window.dispatchEvent(new Event('afterprint'));
    expect(document.documentElement.hasAttribute('dir')).toBe(false);
  });
});

describe('printFailureNotice', () => {
  it('never puts the raw reason in front of an Arabic cashier', () => {
    const text = printFailureNotice('cancelled', 'ar');
    expect(text).not.toMatch(/cancelled/i);
    expect(text).toContain('أُلغيت');
  });
  it('names an unavailable printer in Arabic instead of the spooler English', () => {
    const text = printFailureNotice('The printer name is invalid', 'ar');
    expect(text).not.toMatch(/invalid/i);
    expect(text).toContain('الطابعة غير متاحة');
  });
  it('falls back to a neutral sentence for a reason it does not know, never the raw string', () => {
    const text = printFailureNotice('spooler busy', 'ar');
    expect(text).not.toMatch(/spooler/i);
    expect(text).toContain('تعذرت الطباعة الصامتة');
  });
  it('speaks English on an English till', () => {
    expect(printFailureNotice('cancelled', 'en')).toMatch(/Silent print was cancelled/i);
    expect(printFailureNotice(undefined, 'en')).toMatch(/Silent print failed/i);
  });
});

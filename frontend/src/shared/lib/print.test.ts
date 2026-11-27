import { afterEach, describe, expect, it, vi } from 'vitest';
import { printPage } from '@/shared/lib/print';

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

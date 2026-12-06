import type { Lang } from '@/shared/i18n/i18n';

/**
 * The one way the UI opens the browser print dialog (plain-browser path; the desktop silent printer lives in desktop.ts).
 * Pins document direction and language to the UI language while printing, so Arabic pages print right-to-left
 * even when the print dialog re-lays out the page. Restores both on `afterprint`.
 */
export function printPage(lang: Lang): void {
  const root = document.documentElement;
  const prev = { dir: root.getAttribute('dir'), lang: root.getAttribute('lang') };
  root.setAttribute('dir', lang === 'ar' ? 'rtl' : 'ltr');
  root.setAttribute('lang', lang);
  const restore = () => {
    window.removeEventListener('afterprint', restore);
    if (prev.dir === null) root.removeAttribute('dir'); else root.setAttribute('dir', prev.dir);
    if (prev.lang === null) root.removeAttribute('lang'); else root.setAttribute('lang', prev.lang);
  };
  window.addEventListener('afterprint', restore);
  window.print();
}

/**
 * What the cashier is told when the silent thermal job did not go through.
 *
 * The desktop hands back Electron's own failure reason ("cancelled", "failed") or a raw spooler message, and
 * those are English technical words. Showing them on an Arabic till is a professionalism defect, not a
 * diagnosis: a pharmacist reads "cancelled" above an Arabic sentence and learns nothing. Known reasons get a
 * sentence, anything else gets the neutral one, and the raw text never reaches the screen.
 */
export function printFailureNotice(reason: string | undefined, lang: Lang): string {
  const ar = lang === 'ar';
  const text = (reason || '').trim().toLowerCase();
  if (/cancel/.test(text)) {
    return ar ? 'أُلغيت الطباعة الصامتة، جاري فتح نافذة الطباعة' : 'Silent print was cancelled, opening the print dialog';
  }
  if (/no printer|not found|not installed|offline|unavailable|device|printer name/.test(text)) {
    return ar ? 'الطابعة غير متاحة الآن، جاري فتح نافذة الطباعة' : 'The printer is not available right now, opening the print dialog';
  }
  return ar ? 'تعذرت الطباعة الصامتة، جاري فتح نافذة الطباعة' : 'Silent print failed, opening the print dialog';
}

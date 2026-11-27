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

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
 * Print one document, not the screen it was opened from.
 *
 * `printPage` prints whatever the page holds - the top bar, the modal's close button, the print / open-drawer /
 * export row - so a failed thermal job handed the customer a screenshot of the app instead of a receipt. This
 * writes the receipt document into a hidden frame and prints the frame: same paper the printer would have got.
 */
export function printHtmlDocument(html: string): void {
  if (!html.trim()) return;
  const frame = document.createElement('iframe');
  frame.setAttribute('aria-hidden', 'true');
  frame.setAttribute('tabindex', '-1');
  frame.setAttribute('data-print-frame', '1');
  // off-screen rather than display:none: a frame that is not laid out does not print
  frame.style.cssText = 'position:fixed;inset-inline-end:0;bottom:0;width:0;height:0;border:0;visibility:hidden';
  document.body.appendChild(frame);
  const win = frame.contentWindow;
  if (!win) {
    frame.remove();
    return;
  }
  win.document.open();
  win.document.write(html);
  win.document.close();
  const cleanup = () => window.setTimeout(() => frame.remove(), 1000);
  win.addEventListener('afterprint', cleanup);
  // let the frame lay the document out before asking for the dialog
  window.setTimeout(() => {
    try {
      win.focus();
      win.print();
    } finally {
      cleanup();
    }
  }, 50);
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

/**
 * Nothing to send to the printer: the receipt content is not on the screen, so there is no document to build.
 * The application itself is never a substitute for the paper - a customer would walk out with a sheet carrying
 * the till's own buttons (#2192).
 */
export function printDocumentUnavailable(lang: Lang): string {
  return lang === 'ar'
    ? 'تعذر تجهيز الإيصال للطباعة: محتوى الإيصال مش ظاهر على الشاشة. افتح الفاتورة تاني واطبعها.'
    : 'The receipt could not be prepared for printing: its content is not on screen. Reopen the invoice and print it again.';
}

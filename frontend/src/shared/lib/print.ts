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

/**
 * What the cashier is told when the receipt printed but the cash drawer stayed shut.
 *
 * The automatic kick is a control byte the printer sends down its DK port, and it fails quietly: the paper comes out,
 * the sale is cash, and the drawer never moves. The till cannot open it for the cashier, so it has to say plainly that
 * the paper is done and the drawer is not, instead of showing the spooler's English or nothing at all.
 */
export function drawerFailureNotice(reason: string | undefined, lang: Lang): string {
  const ar = lang === 'ar';
  const text = (reason || '').trim().toLowerCase();
  if (/only supported on windows/.test(text)) {
    return ar
      ? 'الإيصال اطبع، بس الدرج ما اتفتحش — درج النقدية بيتفتح من الطابعة على ويندوز بس. افتحه بالزرار.'
      : 'The receipt printed, but the drawer did not open: the drawer kick is Windows-only. Open it with the button.';
  }
  if (/openprinter|no printer|not found|not installed|unavailable|offline|device|spooler/.test(text)) {
    return ar
      ? 'الإيصال اطبع، بس الدرج ما اتفتحش — الدرج بيتفتح من الطابعة، اتأكد إن كابله في منفذ DK وإن الطابعة شغالة. تقدر تفتحه بالزرار.'
      : 'The receipt printed, but the drawer did not open. Check the drawer cable is in the printer DK port and the printer is on. You can open it with the button.';
  }
  return ar
    ? 'الإيصال اطبع، بس الدرج ما اتفتحش — افتحه بالزرار.'
    : 'The receipt printed, but the drawer did not open. Open it with the button.';
}

/**
 * The A4 sheet a customer statement prints as: a document, not the app page.
 *
 * The statement used to print with `printPage()`, which reduces the page to its `.print-area` by CSS. That works for
 * a slip that sits at the top level of a page, and it fails for a sheet that lives inside a modal: the modal is an
 * ancestor of the print area, so the print CSS keeps it, and the sheet prints inside a `fixed` box capped at 85vh with
 * `overflow-y: auto` - a screenshot of the app with the statement clipped into it. What leaves the shop for a customer
 * has to be the sheet: its own document, its own page box, nothing of the app around it.
 *
 * Same shape as buildThermalReceiptDocument (desktop.ts), A4 instead of a roll.
 */
export function buildStatementDocument(innerHtml: string, lang: Lang, title: string, pageCss = ''): string {
  const dir = lang === 'ar' ? 'rtl' : 'ltr';
  return `<!DOCTYPE html>
<html lang="${lang}" dir="${dir}">
<head>
<meta charset="utf-8" />
<title>${escapeHtml(title)}</title>
<style>
  /* the page this document is printed on is named, not inherited: the print screen declares its own pages
     (receipt at 80mm, labels, document at A4) and anything that declares no page falls back to the 80mm slip.
     A statement that left the page unnamed would come out on a receipt roll. */
  @page document { size: A4; margin: 12mm; }
  /* the sheet is drawn with the app's own classes, so the document carries the app's own stylesheet: without it the
     flex rows and the table collapse into one left-aligned column on paper */
${pageCss}
  /* on paper the sheet is the page: no card, no dashed border, no screen padding */
  .print-area { border: 0 !important; border-radius: 0 !important; max-width: none !important; padding: 0 !important; background: #ffffff !important; }
  html, body {
    page: document;
    margin: 0;
    padding: 0;
    background: #ffffff;
    color: #0f172a;
    font-family: 'Cairo', 'Segoe UI', Arial, sans-serif;
    font-size: 11px;
    line-height: 1.45;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }
  *, *::before, *::after { box-sizing: border-box; }
  table { width: 100%; border-collapse: collapse; }
  thead { display: table-header-group; } /* the column titles repeat on every page of a long account */
  tr { break-inside: avoid; }
  th, td { padding: 4px 6px; text-align: start; border-bottom: 1px solid #cbd5e1; vertical-align: top; }
  th { font-size: 10px; color: #475569; }
  /* the house rule for printed money: at slip size ٥ and ٠ are the same shape (index.css) */
  .amount { font-size: 13px; font-weight: 600; font-variant-numeric: tabular-nums; letter-spacing: 0.02em; white-space: nowrap; }
  [dir='ltr'] { unicode-bidi: isolate; }
</style>
</head>
<body>${innerHtml}</body>
</html>`;
}

/** Every same-origin rule the app is running with, as text. Cross-origin sheets (web fonts) are skipped. */
export function pageStylesheet(): string {
  const out: string[] = [];
  for (const sheet of Array.from(document.styleSheets)) {
    try {
      out.push(Array.from(sheet.cssRules).map((r) => r.cssText).join('\n'));
    } catch {
      // a stylesheet from another origin cannot be read; the document still prints, without those rules
    }
  }
  return out.join('\n');
}

const escapeHtml = (s: string) => s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c] as string));

/**
 * The document, or the reason there is none. A statement that cannot be built is refused with a named sentence and
 * nothing is printed: half a statement on paper is worse than a message that says to download the PDF.
 */
export function statementDocumentOrRefusal(
  innerHtml: string,
  lang: Lang,
  title: string
): { ok: true; html: string } | { ok: false; message: string } {
  if (!innerHtml || !innerHtml.trim()) {
    return {
      ok: false,
      message: lang === 'ar'
        ? 'مش قادرين نجهّز ورقة الكشف، فمفيش حاجة اتطبع. نزّل الـPDF بدل كده.'
        : 'The statement sheet could not be built, so nothing was printed. Download the PDF instead.',
    };
  }
  return { ok: true, html: buildStatementDocument(innerHtml, lang, title, pageStylesheet()) };
}

/**
 * Prints a whole document, not the page it was built from: a hidden iframe takes the HTML, and only that frame goes to
 * the printer. Returns false when the frame could not be created or written, so the caller can refuse instead of
 * printing the app.
 */
export function printHtmlDocument(html: string): boolean {
  if (!html) return false;
  const frame = document.createElement('iframe');
  frame.setAttribute('aria-hidden', 'true');
  frame.setAttribute('data-print-document', '1');
  frame.style.cssText = 'position:fixed;inset-inline-end:0;bottom:0;width:0;height:0;border:0;visibility:hidden';
  document.body.appendChild(frame);
  const win = frame.contentWindow;
  const doc = win && win.document;
  if (!win || !doc) { frame.remove(); return false; }
  try {
    doc.open();
    doc.write(html);
    doc.close();
  } catch {
    frame.remove();
    return false;
  }
  const done = () => {
    window.removeEventListener('afterprint', done);
    setTimeout(() => frame.remove(), 1000);
  };
  window.addEventListener('afterprint', done);
  // a print dialog that never reports back must not leave the frame in the DOM forever
  setTimeout(() => frame.remove(), 60000);
  try {
    win.focus();
    win.print();
  } catch {
    // the document was built; the dialog just did not open, and the caller says so instead of printing the app
    return false;
  }
  return true;
}

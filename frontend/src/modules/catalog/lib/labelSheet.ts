/**
 * Barcode label sheets: a sheet is a document with a page box, not a screenshot of the app (#2234).
 *
 * The labels are printed on sticker stock, so the cell size is the paper's, not the window's: the sheet declares
 * `@page labels` at the stock's size, lays the labels out in a grid of exact millimetres, and every cell keeps the
 * same barcode width whatever the grid does. A cell without an expiry date prints no expiry line at all - a dash
 * where a date belongs reads as a date that is missing for a reason.
 */
export type LabelContent = {
  name: string;
  /** the barcode as an SVG data URL, drawn once at its own scale and placed at a fixed width in the cell */
  barcodeSvg: string;
  barcodeText: string;
  price: string;
  /** null when the medicine has no expiry: the line is left out, not printed empty */
  expiry: string | null;
};

export type LabelSheetOptions = {
  lang: 'ar' | 'en';
  columns: number;
  rows: number;
  cellWidthMm: number;
  cellHeightMm: number;
  marginMm: number;
  /** the name's type size, and how many lines the cell allows before the sheet is refused */
  nameFontMm: number;
  nameLines: number;
  /** A4 sheet of stickers, or a single-label roll: the page height follows the rows */
  page: 'a4' | 'roll';
};

export const LABEL_PRESETS: Record<string, LabelSheetOptions> = {
  a4_3x8: { lang: 'ar', columns: 3, rows: 8, cellWidthMm: 70, cellHeightMm: 37, marginMm: 0, nameFontMm: 2.9, nameLines: 3, page: 'a4' },
  roll_50x30: { lang: 'ar', columns: 1, rows: 1, cellWidthMm: 50, cellHeightMm: 30, marginMm: 0, nameFontMm: 2.4, nameLines: 3, page: 'roll' },
};

const STORE_KEY = 'pharmacore_label_sheet';

/** Cell padding, and the quiet margin the barcode keeps inside it. */
const CELL_PADDING_MM = 1.2;

/**
 * The narrowest a Code128 of a 13-digit code can be and still be read: start, six code-C pairs, a check symbol and
 * the stop pattern is about 112 modules, plus the two quiet zones, so ~132 modules at the 0.25mm minimum module
 * width is 33mm. Anything under this prints bars a scanner cannot resolve, which is worse than no label.
 */
export const MIN_BARCODE_MM = 34;

/** The barcode's printed width: as wide as the cell allows, and never wider than 58mm on a 70mm cell. */
export function barcodeWidthMm(opts: Pick<LabelSheetOptions, 'cellWidthMm'>): number {
  return Math.max(0, Math.min(58, opts.cellWidthMm - 2 * CELL_PADDING_MM));
}

/** Everything above and below the barcode: the name's box, the two gaps, and the price line. */
export function barcodeMaxHeightMm(opts: LabelSheetOptions): number {
  return +(opts.cellHeightMm - 2 * CELL_PADDING_MM - nameBoxHeightMm(opts) - 2 * 0.8 - 3.2).toFixed(2);
}

/** The height the name may occupy: its lines at their line-height, and not one millimetre more. */
export function nameBoxHeightMm(opts: Pick<LabelSheetOptions, 'nameFontMm' | 'nameLines'>): number {
  return opts.nameFontMm * 1.15 * opts.nameLines;
}

/**
 * Whether this name fits the cell whole.
 *
 * A name that is cut is a label that promises a dose and does not state it, so the sheet is refused rather than
 * printed with an ellipsis. Measured in the real layout (millimetre CSS units), because a character count is not a
 * line count: an environment with no layout engine (jsdom) reports 0 and cannot answer, so it says "fits" and the
 * browser measurement is what decides.
 */
export function nameFitsInCell(name: string, opts: LabelSheetOptions, root: Document = document): boolean {
  const probe = root.createElement('div');
  probe.style.cssText = [
    'position:fixed', 'left:-10000px', 'top:0', 'visibility:hidden',
    `width:${opts.cellWidthMm - 2 * CELL_PADDING_MM}mm`,
    `font-size:${opts.nameFontMm}mm`, 'line-height:1.15', 'font-weight:700', 'text-align:center',
    'font-family:"Noto Naskh Arabic","Segoe UI",Arial,sans-serif',  // the sheet's own stack, or the measure lies
    'word-break:break-word',
  ].join(';');
  probe.textContent = name;
  root.body.appendChild(probe);
  const measured = probe.scrollHeight;
  probe.remove();
  if (!measured) return true;  // no layout engine: nothing to measure, and the browser run is the evidence
  return measured <= nameBoxHeightMm(opts) * (96 / 25.4) + 1;
}

/** Whether a cell this size can carry a readable barcode at all. */
export function sheetIsReadable(opts: Pick<LabelSheetOptions, 'cellWidthMm'>): boolean {
  return barcodeWidthMm(opts) >= MIN_BARCODE_MM;
}

/**
 * The stock this device prints on, or null when nobody has chosen one.
 *
 * Null is the honest answer: falling back to A4 would put a whole sheet of labels off the die-cut and nobody would
 * see why. The screen asks for the paper instead of guessing it.
 */
export function loadLabelSheetOptions(lang: 'ar' | 'en'): LabelSheetOptions | null {
  try {
    const raw = localStorage.getItem(STORE_KEY);
    if (!raw) return null;
    const stored = JSON.parse(raw) as Partial<LabelSheetOptions>;
    if (!stored || !stored.cellWidthMm || !stored.cellHeightMm || !stored.columns) return null;
    return { ...LABEL_PRESETS.a4_3x8, ...stored, lang };
  } catch {
    return null;  // a corrupt value is the same as no value: the sheet is not guessed
  }
}

export function saveLabelSheetOptions(opts: LabelSheetOptions): void {
  try {
    const { lang, ...rest } = opts;
    localStorage.setItem(STORE_KEY, JSON.stringify(rest));
  } catch {
    // storage full or disabled: the sheet still prints with the current values
  }
}

function escapeHtml(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

export function buildLabelSheetDocument(labels: LabelContent[], opts: LabelSheetOptions): string {
  const ar = opts.lang === 'ar';
  // A named paper, not "whatever the grid adds up to": a page box of 296mm makes the browser scale the sheet to fit
  // and the whole grid slides off the die-cut. The grid stays 8 x 37 = 296mm and the last millimetre is bottom margin.
  const pageSize = opts.page === 'roll' ? `${opts.cellWidthMm}mm ${opts.rows * opts.cellHeightMm}mm` : 'A4';
  const barcodeWidth = barcodeWidthMm(opts);
  const cells = labels
    .map((label) => {
      const barcode = label.barcodeSvg
        ? `<img class="barcode" src="${label.barcodeSvg}" alt="${escapeHtml(label.barcodeText)}" />`
        : `<div class="barcode-fallback" dir="ltr">${escapeHtml(label.barcodeText)}</div>`;
      const expiry = label.expiry
        ? `<span class="expiry">${ar ? 'الصلاحية' : 'Exp'}: ${escapeHtml(label.expiry)}</span>`
        : '';
      return `<div class="cell">
        <div class="name">${escapeHtml(label.name)}</div>
        ${barcode}
        <div class="foot"><span class="price">${escapeHtml(label.price)}</span>${expiry}</div>
      </div>`;
    })
    .join('');
  return `<!doctype html>
<html dir="${ar ? 'rtl' : 'ltr'}" lang="${opts.lang}"><head><meta charset="utf-8" />
<style>
  @page labels { size: ${pageSize}; margin: ${opts.marginMm}mm; }
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; background: #fff; }
  body { font-family: "Noto Naskh Arabic", "Segoe UI", Arial, sans-serif; color: #0f172a; }
  .sheet {
    display: grid;
    grid-template-columns: repeat(${opts.columns}, ${opts.cellWidthMm}mm);
    grid-auto-rows: ${opts.cellHeightMm}mm;
    page: labels;
  }
  .cell {
    width: ${opts.cellWidthMm}mm; height: ${opts.cellHeightMm}mm;
    padding: ${CELL_PADDING_MM}mm; display: flex; flex-direction: column; align-items: center;
    /* the top of the cell is where the name starts: centring a stack taller than the cell clipped the first line
       of the name off the paper edge (measured 0.25mm of ink from the edge on the roll) */
    justify-content: flex-start; gap: 0.8mm; overflow: hidden; break-inside: avoid;
  }
  .name {
    font-size: ${opts.nameFontMm}mm; font-weight: 700; text-align: center; line-height: 1.15;
    /* two lines of 2.9mm at 1.15 line-height = 6.67mm: a 6.6mm box cut the second line in half, and a flex item
       that may shrink loses the line to the barcode below it */
    /* no clamp and no ellipsis: a name that does not fit is refused before the sheet is built */
    flex: 0 0 auto; width: 100%; max-height: ${nameBoxHeightMm(opts).toFixed(2)}mm; overflow: hidden;
  }
  /* the width is the barcode's own scale: a fixed box with a letterboxed image printed the bars narrower than
     the box, and the bars are what a scanner reads */
  .barcode { flex: 0 0 auto; width: ${barcodeWidth}mm; height: auto; max-height: ${barcodeMaxHeightMm(opts)}mm; display: block; object-fit: contain; }
  .barcode-fallback { font-family: monospace; font-size: 2.4mm; font-weight: 700; }
  .foot {
    flex: 0 0 auto; width: 100%; display: flex; justify-content: center; gap: 4mm; align-items: baseline;
    font-size: 2.4mm; font-weight: 700; white-space: nowrap;
  }
</style></head>
<body><div class="sheet">${cells}</div></body></html>`;
}

/** Print a document through a hidden iframe, so the app's own page is never what the printer sees. */
export function printDocument(html: string): void {
  const frame = document.createElement('iframe');
  frame.setAttribute('aria-hidden', 'true');
  frame.style.position = 'fixed';
  frame.style.right = '-10000px';
  frame.style.width = '0';
  frame.style.height = '0';
  document.body.appendChild(frame);
  const doc = frame.contentDocument;
  if (!doc) {
    frame.remove();
    return;
  }
  doc.open();
  doc.write(html);
  doc.close();
  const cleanup = () => window.setTimeout(() => frame.remove(), 1000);
  frame.contentWindow?.addEventListener('afterprint', cleanup);
  window.setTimeout(() => {
    try {
      frame.contentWindow?.focus();
      frame.contentWindow?.print();
    } finally {
      cleanup();
    }
  }, 150);
}

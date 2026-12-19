// Read a medicine box photo (browser only, free): Tesseract.js OCR plus a small heuristic parser.
// Fully offline: the OCR worker, engine and English and Arabic data are served from our own /tess folder (copied from
// node_modules by scripts/copy-tess.mjs before dev and build) and load on the first scan.

export type ScanLine = { text: string; conf: number; h: number };
export type ScanResult = {
  name: string; nameAr: string; active: string; strength: string; form: string; qty: string;
  conf: { name?: number; active?: number };
  /** Where the active ingredient came from: an explicit "contains" line, or a substance+dose line read off the pack. */
  activeSource?: 'contains' | 'ingredient';
};

// Arabic-Indic digits (٠-٩), the extended Persian forms, and the Arabic units and form words that Egyptian packs print.
// Without this the OCR reads an Arabic box correctly and the parser then throws the numbers away: strength and count
// came back empty on any pack whose dose line is Arabic, which is most of the local market.
const AR_DIGITS = '\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669\u06F0\u06F1\u06F2\u06F3\u06F4\u06F5\u06F6\u06F7\u06F8\u06F9';
const AR_UNITS: [RegExp, string][] = [
  [/\u0645\u064a\u0643\u0631\u0648\u062c\u0631\u0627\u0645|\u0645\u064a\u0643\u0631\u0648\u063a\u0631\u0627\u0645/g, 'mcg'],
  [/\u0645\u0644\u0644\u062c\u0631\u0627\u0645|\u0645\u0644\u062c\u0645|\u0645\u0644\u063a|\u0645\u062c\u0645|\u0645\u0644\u064a\u062c\u0631\u0627\u0645/g, 'mg'],
  [/\u062c\u0631\u0627\u0645|\u063a\u0631\u0627\u0645|\u062c\u0645/g, 'g'],
  [/\u0648\u062d\u062f\u0629 \u062f\u0648\u0644\u064a\u0629/g, 'IU'],
  [/\u066a|\u06D4/g, '%'],
  [/\u0645\u0644/g, 'ml'],
];

/** Fold Arabic-Indic digits and Arabic units to their Latin equivalents so the same patterns read both scripts. */
export function normalizeUnits(text: string): string {
  let out = '';
  for (const ch of text) {
    const i = AR_DIGITS.indexOf(ch);
    out += i >= 0 ? String(i % 10) : ch;
  }
  for (const [re, to] of AR_UNITS) out = out.replace(re, to);
  return out;
}

const FORMS: Record<string, RegExp> = {
  Tablet: /tablets?|film[- ]coated|\btabs?\b|\u0623\u0642\u0631\u0627\u0635|\u0642\u0631\u0635/i,
  Capsule: /capsules?|\bcaps?\b|\u0643\u0628\u0633\u0648\u0644\u0627\u062a|\u0643\u0628\u0633\u0648\u0644\u0629/i,
  Syrup: /syrup|\u0634\u0631\u0627\u0628/i, Suspension: /suspension|\u0645\u0639\u0644\u0642/i,
  Injection: /injection|ampoules?|vials?|\bi\.?[vm]\b|\u0623\u0645\u0628\u0648\u0644\u0627\u062a|\u062d\u0642\u0646/i,
  Cream: /cream|\u0643\u0631\u064a\u0645/i, Ointment: /ointment|\u0645\u0631\u0647\u0645/i,
  Drops: /drops?|\u0642\u0637\u0631\u0629|\u0642\u0637\u0631\u0627\u062a/i, Sachet: /sachets?|\u0623\u0643\u064a\u0627\u0633|\u0643\u064a\u0633/i,
  Suppository: /suppositor|\u0644\u0628\u0648\u0633/i,
};
const NOISE = /^(each|contains|keep|store|manufactured|made in|egypt|batch|b\.?no|exp|mfg|price|rx|only|for|use|dosage|dose|warning|read|leaflet|pharma|pharmaceutical|industries|co\b)/i;

export function parseDrug(lines: ScanLine[], text: string): ScanResult {
  const out: ScanResult = { name: '', nameAr: '', active: '', strength: '', form: '', qty: '', conf: {} };
  // Every numeric and unit read happens on the folded text; names keep the script they were printed in.
  const flat = normalizeUnits(text);
  const sm = flat.match(/(\d+(?:[.,]\d+)?)\s*(mg|mcg|µg|g|iu|%)\s*(?:\/\s*(\d+(?:[.,]\d+)?)\s*(ml|g))?/i);
  if (sm) out.strength = sm[0].replace(/\s*\/\s*/, '/').replace(/\s+/g, ' ').trim();
  for (const k of Object.keys(FORMS)) if (FORMS[k].test(flat)) { out.form = k; break; }
  const qm = flat.match(/(\d+)\s*(?:film[- ]coated\s*)?(tablets?|capsules?|tabs?|caps?|ampoules?|sachets?|vials?|\u0642\u0631\u0635|\u0623\u0642\u0631\u0627\u0635|\u0643\u0628\u0633\u0648\u0644\u0629|\u0643\u0628\u0633\u0648\u0644\u0627\u062a|\u0623\u0645\u0628\u0648\u0644\u0629|\u0623\u0645\u0628\u0648\u0644\u0627\u062a|\u0643\u064a\u0633|\u0623\u0643\u064a\u0627\u0633)/i);
  if (qm) {
    const u = qm[2];
    const unit = /^cap/i.test(u) || /\u0643\u0628\u0633/.test(u) ? 'Capsules'
      : /^tab/i.test(u) || /\u0642\u0631\u0635|\u0623\u0642\u0631\u0627\u0635/.test(u) ? 'Tablets'
        : /\u0623\u0645\u0628\u0648\u0644/.test(u) ? 'Ampoules'
          : /\u0643\u064a\u0633|\u0623\u0643\u064a\u0627\u0633/.test(u) ? 'Sachets'
            : u[0].toUpperCase() + u.slice(1).toLowerCase().replace(/s?$/, 's');
    out.qty = `${qm[1]} ${unit}`;
  } else if (out.form === 'Syrup' || out.form === 'Suspension' || /\b(oral\s+)?(syrup|suspension|solution)\b/i.test(flat)) {
    // syrups: the bottle volume, the number NOT after a slash ("100 ml", not "/5 ml")
    const vm = Array.from(flat.matchAll(/(?<![/\d.]\s?)(\d{2,4})\s*ml\b/gi)).map((m) => m[1]);
    if (vm.length) out.qty = `${vm[0]} ml`;
  }
  const cm = flat.match(/(?:contains|containing|active ingredient|each[^:\n]{0,40}contains)\s*[:-]?\s*\n?\s*([A-Za-z][A-Za-z -]{3,40}?)(?:\s*(?:B\.?P\.?|U\.?S\.?P\.?|\d)|\n|$)/i);
  if (cm) out.active = cm[1].trim();
  const cand = lines.filter((l) => {
    const t = l.text.trim();
    return t.length >= 3 && /[A-Za-z]{3}/.test(t) && !NOISE.test(t) && !/^\d/.test(t) && l.conf > 40;
  });
  cand.sort((a, b) => b.h - a.h);
  if (cand.length) {
    out.name = cand[0].text.trim().replace(/[^A-Za-z0-9 \-+.]/g, '').trim();
    out.conf.name = cand[0].conf;
  }
  // Arabic brand name: the tallest line with real Arabic letters (digits and Latin are dropped, they are read elsewhere)
  const arLines = lines.filter((l) => (l.text.match(/[\u0621-\u064A]/g) || []).length >= 3 && l.conf > 40);
  arLines.sort((a, b) => b.h - a.h);
  if (arLines.length) out.nameAr = arLines[0].text.replace(/[^\u0621-\u064A\s]/g, '').replace(/\s+/g, ' ').trim();
  // The active ingredient comes from an ingredient line alone - never from the brand or the manufacturer (#1738).
  // "CID Egypt" or "AUGMENTIN" in this field silently weakens the interaction and duplicate-therapy checks, so when the
  // line cannot be identified the field stays empty: an empty field is honest, a wrong one is not.
  if (out.active) {
    const source = lines.find((l) => /(?:contains|containing|active ingredient)/i.test(l.text));
    out.conf.active = source ? source.conf : undefined;
    out.activeSource = 'contains';
  } else {
    // No "contains" line: a substance followed by a dose is an ingredient line ("Paracetamol 500 mg"), but a brand
    // followed by a dose is not ("AUGMENTIN 1g"). Anything sharing a word with the brand or the manufacturer is
    // rejected, and so is the brand line itself - so a brand name can never land in this field (#1738).
    const brandWords = new Set(
      [out.name, ...lines.filter((l) => /pharma|industr|co\b|ltd|company|egypt/i.test(l.text)).map((l) => l.text)]
        .join(' ').toLowerCase().match(/[a-z]{4,}/g) || [],
    );
    const dose = lines.find((l) => {
      const t = normalizeUnits(l.text).trim();
      if (!/^[A-Za-z][A-Za-z -]{3,}\s+\d+\s*(mg|mcg|g|iu|%)\b/i.test(t)) return false;
      const first = (t.toLowerCase().match(/[a-z]{4,}/) || [''])[0];
      return first !== '' && !brandWords.has(first) && t !== (out.name || '');
    });
    if (dose) {
      out.active = normalizeUnits(dose.text).trim().replace(/\s+\d.*$/, '');
      out.conf.active = dose.conf;
      out.activeSource = 'ingredient';
    }
  }
  return out;
}

let workerPromise: Promise<any> | null = null;
async function getWorker() {
  if (!workerPromise) {
    workerPromise = (async () => {
      const { createWorker } = await import('tesseract.js');
      // Our own files only: no CDN, so it also works on a pharmacy PC without internet.
      const base = `${import.meta.env.BASE_URL}tess`;
      const w = await createWorker('eng+ara', 1, { workerPath: `${base}/worker.min.js`, corePath: base, langPath: base });
      await w.setParameters({ tessedit_pageseg_mode: '11' as any }); // sparse text, good for boxes
      return w;
    })().catch((e) => { workerPromise = null; throw e; });
  }
  return workerPromise;
}

function preprocess(src: CanvasImageSource, w: number, h: number): HTMLCanvasElement {
  const s = Math.min(1, 1600 / w);
  const c = document.createElement('canvas');
  c.width = Math.round(w * s); c.height = Math.round(h * s);
  const x = c.getContext('2d')!;
  x.drawImage(src, 0, 0, c.width, c.height);
  const d = x.getImageData(0, 0, c.width, c.height), p = d.data;
  let lo = 255, hi = 0;
  for (let i = 0; i < p.length; i += 4) { const g = 0.299 * p[i] + 0.587 * p[i + 1] + 0.114 * p[i + 2]; p[i] = p[i + 1] = p[i + 2] = g; lo = Math.min(lo, g); hi = Math.max(hi, g); }
  const k = 255 / Math.max(1, hi - lo);
  for (let i = 0; i < p.length; i += 4) { const v = (p[i] - lo) * k; p[i] = p[i + 1] = p[i + 2] = v; }
  x.putImageData(d, 0, 0);
  return c;
}

/** The comparison key for "the same line": letters and digits only, case-folded, Arabic kept. */
const scanKey = (t: string) => t.toLowerCase().replace(/[^a-z0-9\u0621-\u064A]/g, '');

export async function scanBox(src: CanvasImageSource, w: number, h: number): Promise<ScanResult & { raw: string }> {
  const worker = await getWorker();
  const lines: ScanLine[] = [];
  const canvas = preprocess(src, w, h);
  // `minConf` is only the floor a pass has to clear to be heard; the score stored on the line is the
  // confidence Tesseract reported for that line in that pass, so the two passes are comparable.
  const collect = (r: any, minConf: number) => (r.data.blocks || []).forEach((b: any) => b.paragraphs.forEach((p: any) => p.lines.forEach((l: any) => {
    const t = String(l.text).replace(/\n/g, ' ').trim();
    const key = scanKey(t);
    if (l.confidence < minConf || key.length < 4) return;
    const seen = lines.findIndex((o) => scanKey(o.text) === key);
    if (seen === -1) {
      lines.push({ text: t, conf: l.confidence, h: l.bbox.y1 - l.bbox.y0 });
      return;
    }
    // The same line read by both passes: a confident reading must never lose to a weaker one, because
    // wrong text off a box becomes wrong stock. Equal confidence keeps the pass that read it first.
    if (l.confidence > lines[seen].conf) lines[seen] = { text: t, conf: l.confidence, h: l.bbox.y1 - l.bbox.y0 };
  })));
  collect(await worker.recognize(canvas, {}, { blocks: true }), 0);
  // Light text on a coloured band can vanish after grayscale and contrast stretch, so also read the plain colour image.
  const plain = document.createElement('canvas');
  const sc = Math.min(1, 1600 / w);
  plain.width = Math.round(w * sc); plain.height = Math.round(h * sc);
  plain.getContext('2d')!.drawImage(src, 0, 0, plain.width, plain.height);
  collect(await worker.recognize(plain, {}, { blocks: true }), 80);
  const text = lines.map((l) => l.text).join('\n');
  return { ...parseDrug(lines, text), raw: text };
}

/** The form fields a scan may fill. */
export type ScanFillable = {
  name_en?: string;
  name_ar?: string;
  active_ingredient?: string;
  strength?: string;
  package_size?: string;
};

/**
 * Merge a scan into the form, filling empty fields only. A value the pharmacist typed - or one an earlier scan
 * accepted - is never replaced by OCR (#1738): a wrong strength or ingredient on a medicine is a money-and-safety
 * defect, and the person typing already made a decision the camera should not undo.
 */
export const fillEmpty = <T extends ScanFillable>(form: T, r: ScanResult): T => {
  const typed = (v?: string) => (v || '').trim() !== '';
  return {
    ...form,
    name_en: typed(form.name_en) ? form.name_en : r.name || form.name_en,
    name_ar: typed(form.name_ar) ? form.name_ar : r.nameAr || form.name_ar,
    active_ingredient: typed(form.active_ingredient) ? form.active_ingredient : r.active || form.active_ingredient,
    strength: typed(form.strength) ? form.strength : r.strength || form.strength,
    package_size: typed(form.package_size) ? form.package_size : r.qty || form.package_size,
  };
};

// Read a medicine box photo (browser only, free): Tesseract.js OCR plus a small heuristic parser.
// Fully offline: the OCR worker, engine and English and Arabic data are served from our own /tess folder (copied from
// node_modules by scripts/copy-tess.mjs before dev and build) and load on the first scan.

export type ScanLine = { text: string; conf: number; h: number };
export type ScanResult = { name: string; nameAr: string; active: string; strength: string; form: string; qty: string; conf: { name?: number; active?: number } };

const FORMS: Record<string, RegExp> = {
  Tablet: /tablets?|film[- ]coated|\btabs?\b/i, Capsule: /capsules?|\bcaps?\b/i, Syrup: /syrup/i, Suspension: /suspension/i,
  Injection: /injection|ampoules?|vials?|\bi\.?[vm]\b/i, Cream: /cream/i, Ointment: /ointment/i, Drops: /drops?/i,
  Sachet: /sachets?/i, Suppository: /suppositor/i,
};
const NOISE = /^(each|contains|keep|store|manufactured|made in|egypt|batch|b\.?no|exp|mfg|price|rx|only|for|use|dosage|dose|warning|read|leaflet|pharma|pharmaceutical|industries|co\b)/i;

export function parseDrug(lines: ScanLine[], text: string): ScanResult {
  const out: ScanResult = { name: '', nameAr: '', active: '', strength: '', form: '', qty: '', conf: {} };
  const sm = text.match(/(\d+(?:[.,]\d+)?)\s*(mg|mcg|µg|g|iu|%)\s*(?:\/\s*(\d+(?:[.,]\d+)?)\s*(ml|g))?/i);
  if (sm) out.strength = sm[0].replace(/\s*\/\s*/, '/').replace(/\s+/g, ' ').trim();
  for (const k of Object.keys(FORMS)) if (FORMS[k].test(text)) { out.form = k; break; }
  const qm = text.match(/(\d+)\s*(?:film[- ]coated\s*)?(tablets?|capsules?|tabs?|caps?|ampoules?|sachets?|vials?)/i);
  if (qm) {
    const unit = /^cap/i.test(qm[2]) ? 'Capsules' : /^tab/i.test(qm[2]) ? 'Tablets' : qm[2][0].toUpperCase() + qm[2].slice(1).toLowerCase().replace(/s?$/, 's');
    out.qty = `${qm[1]} ${unit}`;
  } else if (out.form === 'Syrup' || out.form === 'Suspension' || /\b(oral\s+)?(syrup|suspension|solution)\b/i.test(text)) {
    // syrups: the bottle volume, the number NOT after a slash ("100 ml", not "/5 ml")
    const vm = Array.from(text.matchAll(/(?<![/\d.]\s?)(\d{2,4})\s*ml\b/gi)).map((m) => m[1]);
    if (vm.length) out.qty = `${vm[0]} ml`;
  }
  const cm = text.match(/(?:contains|containing|active ingredient|each[^:\n]{0,40}contains)\s*[:-]?\s*\n?\s*([A-Za-z][A-Za-z -]{3,40}?)(?:\s*(?:B\.?P\.?|U\.?S\.?P\.?|\d)|\n|$)/i);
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
  if (!out.active) {
    const rest = cand.filter((l) => l !== cand[0] && /^[A-Za-z][A-Za-z -]{4,}$/.test(l.text.trim()));
    const withMg = lines.find((l) => /^[A-Za-z][A-Za-z -]{3,}\s+\d+\s*(mg|mcg|g)\b/i.test(l.text.trim()));
    if (withMg) out.active = withMg.text.trim().replace(/\s+\d.*$/, '');
    else if (rest.length) out.active = rest[0].text.trim();
    out.conf.active = 0;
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

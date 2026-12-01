/**
 * Render the RTL receipt/label ESC/POS layouts as paper-accurate images.
 * Builds the byte streams, runs them through the emulator (what a real printer
 * would do), renders that document as HTML at the true paper width, and
 * screenshots each document with headless Chromium.
 *
 * Usage: node scripts/receipt-preview.mjs <out-dir>
 */
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const DESKTOP = path.resolve(here, '..');
const REPO = path.resolve(DESKTOP, '..');
const outDir = path.resolve(process.argv[2] || '/downloads/shots/receipts');
fs.mkdirSync(outDir, { recursive: true });

// bundle the TS hardware modules once, then require the bundle
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'receipt-preview-'));
const bundle = path.join(tmp, 'bundle.cjs');
execFileSync(path.join(DESKTOP, 'node_modules/.bin/esbuild'), [
  path.join(DESKTOP, 'src/hardware/receiptLayout.ts'), '--bundle', '--platform=node',
  '--format=cjs', `--outfile=${bundle}`,
], { stdio: 'inherit' });
const require = createRequire(import.meta.url);
const layout = require(bundle);
const emulator = require(path.join(DESKTOP, 'node_modules/.bin/../..') && bundle.replace('bundle.cjs', 'emu.cjs') && (() => {
  const emuPath = path.join(tmp, 'emu.cjs');
  execFileSync(path.join(DESKTOP, 'node_modules/.bin/esbuild'), [
    path.join(DESKTOP, 'src/hardware/escposEmulator.ts'), '--bundle', '--platform=node',
    '--format=cjs', `--outfile=${emuPath}`,
  ], { stdio: 'inherit' });
  return emuPath;
})());
const { chromium } = require(path.join(REPO, 'frontend/node_modules/playwright-core'));

const RECEIPT = {
  storeNameAr: 'صيدلية الشفاء',
  storeNameEn: 'El Shifa Pharmacy',
  branchLine: 'فرع الإسماعيلية - شارع شبين',
  phone: '01234567890',
  invoiceNumber: 'INV-2026-0041',
  dateTime: '2026-12-01 14:35',
  cashier: 'أحمد',
  items: [
    { name: 'بانادول إكسترا 24 قرص', qty: '2', unitPrice: '36.50', amount: '73.00' },
    { name: 'Amoxicillin 500mg capsules - a name long enough to wrap on any paper width', qty: '1', unitPrice: '85.00', amount: '85.00' },
    { name: 'فيتامين سي 1000 مجم فوار', qty: '3', unitPrice: '42.00', amount: '126.00' },
  ],
  subtotal: '284.00',
  discount: '14.00',
  total: '270.00',
  paid: '300.00',
  change: '30.00',
  qrPayload: 'https://example.test/receipt/INV-2026-0041',
};
const LABEL = {
  nameAr: 'بانادول إكسترا 24 قرص',
  nameEn: 'Panadol Extra 24 tablets',
  price: '36.50 ج.م',
  barcode: '6221001234567',
  expiry: 'EXP 2027-05',
  packInfo: 'علبة 2 شريط',
};

const escapeHtml = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

function docHtml(title, em, paperWidthMm, columns) {
  // ch units: exactly `columns` monospace characters per line, as on paper
  // blocks (barcodes, QR codes) interleave at their print position
  const blocks = [
    ...em.barcodes.map((b) => ({ afterLine: b.afterLine, html: `<div style="text-align:center;margin:6px 0;"><div style="display:inline-block;background:repeating-linear-gradient(90deg,#000 0 2px,#fff 2px 5px);height:44px;width:150px;"></div><div style="font-size:12px;letter-spacing:2px;">${escapeHtml(b.data)}</div></div>` })),
    ...em.qrCodes.map(() => ({ afterLine: 0, html: '', isQr: true })),
  ];
  const qrHtml = `<div style="text-align:center;margin:6px 0;"><div style="display:inline-block;width:70px;height:70px;background:repeating-conic-gradient(#000 0% 25%,#fff 0% 50%) 0 0/12px 12px;border:6px solid #fff;outline:2px solid #000;"></div></div>`;
  const blockAt = (n) => {
    const parts = [];
    for (const b of em.barcodes) if (b.afterLine === n) parts.push(blocks.find((x) => x.html.includes(b.data))?.html ?? '');
    for (const q of em.qrCodes) if (q.afterLine === n) parts.push(qrHtml);
    return parts.join('');
  };
  const lines = em.lines.map((l, idx) => {
    const scale = Math.max(l.scaleX, l.scaleY) || 1;
    const align = l.align === 'center' ? 'center' : l.align === 'right' ? 'right' : 'left';
    const style = `text-align:${align};font-weight:${l.bold ? '700' : '400'};font-size:${13 * scale}px;line-height:${19 * scale}px;`;
    const text = escapeHtml(l.text).replace(/ /g, '&nbsp;');
    return `<div style="${style}">${text || '&nbsp;'}</div>${blockAt(idx + 1)}`;
  }).join('');
  const barcodes = '';
  const qrs = '' + blockAt(em.lines.length);
  return `<!doctype html><html><head><meta charset="utf-8"></head><body style="background:#e8e8e8;margin:0;padding:24px;font-family:'DejaVu Sans Mono',monospace;">
    <div style="width:${columns}ch;margin:0 auto;background:#fff;padding:12px 1ch;box-shadow:0 2px 8px rgba(0,0,0,.25);color:#111;overflow:hidden;">
      <div style="text-align:center;font-size:11px;color:#666;font-family:sans-serif;margin-bottom:8px;">${escapeHtml(title)}</div>
      ${lines}${barcodes}${qrs}
      <div style="text-align:center;color:#999;margin-top:8px;">✂ - - - - - - - - - - - -</div>
    </div></body></html>`;
}

const jobs = [
  ['receipt-80mm', layout.buildSaleReceipt(RECEIPT, { paperWidthMm: 80 }), 80],
  ['receipt-58mm', layout.buildSaleReceipt(RECEIPT, { paperWidthMm: 58 }), 58],
  ['label-80mm', layout.buildShelfLabel(LABEL, { paperWidthMm: 80 }), 80],
  ['label-58mm', layout.buildShelfLabel(LABEL, { paperWidthMm: 58 }), 58],
];

const browser = await chromium.launch({ headless: true });
try {
  for (const [name, bytes, mm] of jobs) {
    const em = emulator.emulateEscPos(bytes);
    const issues = emulator.validateEscPos(em, { paperWidthMm: mm });
    if (issues.length) throw new Error(`${name}: ${issues.join('; ')}`);
    const columns = mm === 58 ? 32 : 48;
    const htmlPath = path.join(tmp, `${name}.html`);
    fs.writeFileSync(htmlPath, docHtml(name, em, mm, columns));
    const page = await browser.newPage({ viewport: { width: Math.round(columns * 9.5) + 80, height: 800 } });
    await page.goto(`file://${htmlPath}`);
    const target = path.join(outDir, `${name}.png`);
    await page.screenshot({ path: target, fullPage: true });
    await page.close();
    console.log(`[preview] ${target} (${em.lines.length} lines, ${em.barcodes.length} barcodes, ${em.qrCodes.length} QR)`);
  }
} finally {
  await browser.close();
}

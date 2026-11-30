// Copies the OCR engine for "scan the box" out of node_modules into public/tess, so the app reads boxes
// without the internet (the desktop app's security policy blocks every outside address anyway).
// Runs before `dev` and `build`; the copied files are not committed.
import { copyFileSync, existsSync, mkdirSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(root, 'public', 'tess');
mkdirSync(out, { recursive: true });

const worker = join(root, 'node_modules', 'tesseract.js', 'dist', 'worker.min.js');
const coreDir = join(root, 'node_modules', 'tesseract.js-core');
const lang = join(root, 'node_modules', '@tesseract.js-data', 'eng', '4.0.0_best_int', 'eng.traineddata.gz');
const langAr = join(root, 'node_modules', '@tesseract.js-data', 'ara', '4.0.0_best_int', 'ara.traineddata.gz');
for (const f of [worker, coreDir, lang, langAr]) {
  if (!existsSync(f)) throw new Error(`copy-tess: missing ${f}. Run "npm ci" in frontend first.`);
}

copyFileSync(worker, join(out, 'worker.min.js'));
// the app uses the LSTM engine only (createWorker('eng+ara', 1)): three builds, the browser picks the fastest it supports
for (const f of readdirSync(coreDir)) {
  if (/^tesseract-core(-relaxedsimd|-simd)?-lstm\.wasm\.js$/.test(f)) copyFileSync(join(coreDir, f), join(out, f));
}
copyFileSync(lang, join(out, 'eng.traineddata.gz'));
copyFileSync(langAr, join(out, 'ara.traineddata.gz'));
console.log('copy-tess: OCR engine copied to public/tess');

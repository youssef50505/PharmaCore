import { chromium } from 'playwright';

const API = 'http://127.0.0.1:8000';
const WEB = 'http://127.0.0.1:5173';

const j = async (r) => { try { return await r.json(); } catch { return null; } };

// owner login
const boot = await fetch(API + '/api/auth/login', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ username: 'owner', password: 'Str0ngPass!23' }) });
const tok = (await j(boot))?.access_token;
const H = { Authorization: 'Bearer ' + tok, 'content-type': 'application/json' };

const month = new Date().toISOString().slice(0, 7);
const sum = await j(await fetch(`${API}/api/finance/summary?month=${month}`, { headers: H }));

const browser = await chromium.launch({ executablePath: '/usr/bin/google-chrome' });
const page = await browser.newPage({ viewport: { width: 1440, height: 1600 } });
await page.addInitScript((t) => { localStorage.setItem('pharmacore_token', t); localStorage.setItem('pharmacore_lang', 'ar'); }, tok);
const SCREEN = process.env.QC_SCREEN || '/finance';
await page.goto(WEB + SCREEN, { waitUntil: 'networkidle' });
await page.waitForTimeout(2500);

const shown = await page.evaluate(() => {
  const out = [];
  document.querySelectorAll('[data-testid], .amount, td, .font-extrabold').forEach((el) => {
    const t = (el.textContent || '').trim();
    if (!t || t.length > 60) return;
    if (!/[0-9٠-٩]/.test(t)) return;
    const card = el.closest('[data-testid], tr, div');
    let label = '';
    let n = el;
    for (let i = 0; i < 4 && n; i++) { n = n.parentElement; if (n) { const h = n.querySelector('h1,h2,h3,h4,label,th,.font-bold'); if (h && h !== el) { label = (h.textContent || '').trim().slice(0, 60); break; } } }
    out.push({ testid: el.getAttribute('data-testid') || '', text: t, label, ctx: (card?.textContent || '').trim().slice(0, 90) });
  });
  return out;
});

const zeros = shown.filter((s) => /^[٠0][.,،]?[٠0]{0,2}$/.test(s.text.replace(/\s/g, '')));

console.log('API /api/finance/summary keys:', sum ? Object.keys(sum).join(',') : 'none');
console.log('expenses_count:', sum?.expenses_count, 'expenses total:', sum?.expenses, 'pnl revenue:', sum?.pnl?.revenue);
console.log('elements with numbers on the screen:', shown.length);
console.log('--- elements showing exactly zero:');
for (const z of zeros.slice(0, 40)) console.log(JSON.stringify(z));

const blocks = await page.evaluate(() => {
  const out = [];
  document.querySelectorAll('section, [data-testid]').forEach((el) => {
    const t = (el.textContent || '').replace(/\s+/g, ' ').trim();
    if (t.includes('ملخص المالك') || t.includes('ابدأ من هنا')) out.push(t.slice(0, 300));
  });
  return Array.from(new Set(out));
});
console.log('--- blocks:'); for (const b of blocks) console.log(' *', b);
await page.screenshot({ path: '/downloads/fin_zeros.png', fullPage: false });
await browser.close();

import crypto from 'node:crypto';

/**
 * Content Security Policy for the pages the desktop shell shows.
 *
 * Two kinds of page exist:
 * - the React app, served by the loopback server (`server/loopback.ts` sends APP_CSP as a header);
 * - small local pages (splash, setup wizard, engine error) opened from `assets/`. Their inline script is pinned by
 *   hash in a <meta> tag, so nothing else can run there. `tests/security-csp.test.ts` fails when a page's script
 *   changes without its hash being refreshed (`node scripts/csp-hashes.mjs`).
 *
 * Neither kind may talk to the internet: the app only calls its own origin (the loopback proxy forwards to the
 * engine or the LAN server), and fonts and icons are bundled.
 */

export const APP_CSP = [
  "default-src 'self'",
  // 'wasm-unsafe-eval' lets the bundled OCR engine (WebAssembly) start; it does not allow eval() or inline scripts.
  "script-src 'self' 'wasm-unsafe-eval'",
  // React and chart libraries set style attributes; scripts stay strict.
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob:",
  "font-src 'self' data:",
  "connect-src 'self'",
  "worker-src 'self' blob:",
  "object-src 'none'",
  "frame-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
  "frame-ancestors 'none'",
].join('; ');

export function sha256Source(scriptText: string): string {
  // Per the HTML spec, browsers normalize CRLF/CR to LF before hashing inline scripts for CSP.
  const normalized = scriptText.replace(/\r\n?/g, '\n');
  return `'sha256-${crypto.createHash('sha256').update(normalized, 'utf8').digest('base64')}'`;
}

/** Policy for a local page whose inline scripts are listed by their sha256 sources. */
export function buildLocalPageCsp(scriptSources: string[]): string {
  return [
    "default-src 'none'",
    `script-src ${scriptSources.length > 0 ? scriptSources.join(' ') : "'none'"}`,
    "style-src 'unsafe-inline'",
    "img-src 'self' data:",
    "connect-src 'none'",
    "object-src 'none'",
    "frame-src 'none'",
    "base-uri 'none'",
    "form-action 'none'",
  ].join('; ');
}

const INLINE_SCRIPT = /<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/gi;
const CSP_META = /<meta\s+http-equiv="Content-Security-Policy"\s+content="([^"]*)"\s*\/?>/i;

/** The exact text of each inline <script> in a page, in document order. */
export function inlineScripts(html: string): string[] {
  const found: string[] = [];
  for (const match of html.matchAll(INLINE_SCRIPT)) found.push(match[1]);
  return found;
}

export function expectedLocalPageCsp(html: string): string {
  return buildLocalPageCsp(inlineScripts(html).map(sha256Source));
}

export function declaredLocalPageCsp(html: string): string | null {
  const match = CSP_META.exec(html);
  return match ? match[1] : null;
}

/** Rewrites the CSP <meta> tag of a page so it matches the page's own inline scripts. */
export function withFreshCsp(html: string): string {
  const tag = `<meta http-equiv="Content-Security-Policy" content="${expectedLocalPageCsp(html)}" />`;
  if (CSP_META.test(html)) return html.replace(CSP_META, tag);
  return html.replace(/<head>/i, `<head>\n  ${tag}`);
}

/**
 * The first-run wizard must never print machinery at the person setting up the shop (#1719).
 *
 * `createSetupRunner` reports every failure as {step, code, error}, and for an engine that will not start it also
 * carries the shell's own pharmacist-facing copy (`failure`: title, summary, log file). The screen used to print
 * `r.error` verbatim, so a backup folder that refuses writes read "EACCES: permission denied" and a dead engine
 * read "the engine exited with code 1" on a bilingual page.
 *
 * The copy table and friendlyError() are lifted out of the shipped HTML and run here, so this fails if the screen
 * drifts back to printing the raw text as the headline.
 */
import { describe, expect, it } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const desktop = path.resolve(here, '..');
const html = fs.readFileSync(path.join(desktop, 'assets', 'setup-wizard.html'), 'utf8');

const begin = html.indexOf('/* #1719 failure copy: begin */');
const end = html.indexOf('/* #1719 failure copy: end */');
const ipcStart = html.indexOf('var IPC_ERROR_AR = {');

if (begin < 0 || end < 0 || ipcStart < 0) throw new Error('the wizard failure copy block is missing from setup-wizard.html');
const source = html.slice(ipcStart, end);
const friendlyError: (e: unknown, r?: any) => string = new Function(`${source}; return friendlyError;`)();

const headline = (text: string) => text.split('\n')[0];
const detail = (text: string) => text.split('\n')[1] ?? '';

describe('setup wizard failure copy', () => {
  it('a backup folder that refuses writes says so, and keeps EACCES off the headline', () => {
    const text = friendlyError('EACCES: permission denied, mkdir \'/backups\'', { ok: false, step: 'backup', code: 'folder_unusable', error: 'EACCES: permission denied, mkdir \'/backups\'' });
    expect(headline(text)).toContain('مش قابل للكتابة');
    expect(headline(text)).toContain('cannot be written to');
    expect(headline(text)).not.toContain('EACCES');
    expect(detail(text)).toContain('EACCES: permission denied');
  });

  it('a full disk and a read-only disk get their own next step', () => {
    const full = friendlyError('ENOSPC: no space left on device', { ok: false, step: 'backup', code: 'folder_unusable', error: 'ENOSPC: no space left on device' });
    expect(headline(full)).toContain('مساحة');
    const ro = friendlyError('EROFS: read-only file system', { ok: false, step: 'backup', code: 'folder_unusable', error: 'EROFS: read-only file system' });
    expect(headline(ro)).toContain('للقراءة بس');
  });

  it('an engine that will not start shows the shell\'s own copy and the log path', () => {
    const failure = {
      kind: 'engine_missing',
      title: { ar: 'التثبيت غير مكتمل', en: 'This installation is incomplete' },
      summary: { ar: 'البرنامج مثبّت بدون محركه.', en: 'PharmaCore is installed without its engine.' },
      steps: { ar: [], en: [] },
      technical: 'spawn ENOENT',
      canRunUpgrade: false,
      dataUntouched: true,
      backupDir: '/backups',
      logFile: '/home/pharmacist/.config/PharmaCore/logs/engine.log',
    };
    const text = friendlyError('the engine exited with code 1', { ok: false, step: 'engine', code: 'engine_failed', error: 'the engine exited with code 1', failure });
    expect(headline(text)).toContain('التثبيت غير مكتمل');
    expect(headline(text)).toContain('This installation is incomplete');
    expect(headline(text)).not.toContain('exited with code 1');
    expect(detail(text)).toContain('engine.log');
  });

  it('an engine failure with no copy still gets a sentence and the raw line underneath', () => {
    const text = friendlyError('the engine exited with code 1', { ok: false, step: 'engine', code: 'engine_failed', error: 'the engine exited with code 1' });
    expect(headline(text)).toContain('مقدرناش نكمّل الإعداد');
    expect(headline(text)).not.toContain('exited with code 1');
    expect(detail(text)).toBe('the engine exited with code 1');
  });

  it('an owner account the engine refused names the step that has to be fixed', () => {
    const text = friendlyError('InvalidIpcArgument: password must be at least 8 characters', { ok: false, step: 'account', code: 'invalid', error: 'InvalidIpcArgument: password must be at least 8 characters' });
    expect(headline(text)).toContain('كلمة المرور: 8 أحرف على الأقل');
  });

  it('an unreachable engine at the account step points at Finish, not at the password', () => {
    const text = friendlyError('fetch failed', { ok: false, step: 'account', code: 'engine_error', error: 'fetch failed' });
    expect(headline(text)).toContain('المحرك مش متاح');
    expect(detail(text)).toBe('fetch failed');
  });

  it('a slow first start keeps its own retry message', () => {
    const raw = 'The engine did not respond on http://127.0.0.1:8000 after 300 s. Check logs at /logs/engine.log';
    const text = friendlyError(raw, { ok: false, step: 'engine', code: 'engine_failed', error: raw });
    expect(headline(text)).toContain('Press Finish to retry');
    expect(headline(text)).toContain('/logs/engine.log');
  });

  it('never prints a multi-line engine dump as the headline', () => {
    const raw = 'Traceback (most recent call last):\n  File "x.py", line 1\nRuntimeError: boom';
    const text = friendlyError(raw, { ok: false, step: 'finish', error: raw });
    expect(text.split('\n').length).toBe(2);
    expect(headline(text)).toContain('مقدرناش نكمّل الإعداد');
    expect(detail(text)).toContain('Traceback');
  });
});

// Skipping the printer step is allowed, and it silently turns silent printing off: every receipt then opens the
// Windows print dialog. The screen has to say so before the person walks into their first sale.
describe('the printer step says what skipping it costs', () => {
  it('carries the warning about silent printing', () => {
    const hint = /pr-skip-hint/.test(html);
    expect(hint).toBe(true);
    expect(html).toContain('الطباعة الصامتة هتفضل مقفولة');
    expect(html).toContain('silent printing stays off');
  });
});

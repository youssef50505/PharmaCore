import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { createGuardedHandle, createSenderCheck, UntrustedSenderError } from '../src/ipc/guard';
import { createGuardedSenderChecks } from '../src/ipc/senders';
import { InvalidIpcArgument, validateConfigPatch, validateFolderPath, validateOpenTarget, validateServerUrlArg, validateSetupInput } from '../src/ipc/validators';
import { APP_CSP, declaredLocalPageCsp, expectedLocalPageCsp, inlineScripts, withFreshCsp } from '../src/security/csp';
import { isAllowedExternalUrl, isLocalAssetPage, isLoopbackAppUrl } from '../src/security/navigation';

const assetsDir = path.resolve(__dirname, '..', 'assets');
const ctx = { assetsDir, getLoopbackPort: () => 4100 };
const fileUrl = (name: string) => `file://${path.join(assetsDir, name)}`;

describe('navigation policy', () => {
  it('opens only https links to the allowed hosts', () => {
    expect(isAllowedExternalUrl('https://wa.me/201000000000')).toBe(true);
    expect(isAllowedExternalUrl('http://wa.me/1')).toBe(false);
    expect(isAllowedExternalUrl('https://evil.example/wa.me')).toBe(false);
    expect(isAllowedExternalUrl('https://user:pw@wa.me/1')).toBe(false);
    expect(isAllowedExternalUrl('file:///etc/passwd')).toBe(false);
    expect(isAllowedExternalUrl('javascript:alert(1)')).toBe(false);
    expect(isAllowedExternalUrl('not a url')).toBe(false);
  });
  it('trusts only this machine on the loopback port', () => {
    expect(isLoopbackAppUrl('http://127.0.0.1:4100/pos', 4100)).toBe(true);
    expect(isLoopbackAppUrl('http://127.0.0.1:4101/', 4100)).toBe(false);
    expect(isLoopbackAppUrl('http://localhost:4100/', 4100)).toBe(false);
    expect(isLoopbackAppUrl('https://127.0.0.1:4100/', 4100)).toBe(false);
    expect(isLoopbackAppUrl('http://127.0.0.1:4100/', 0)).toBe(false);
  });
  it('trusts only html pages inside assets/', () => {
    expect(isLocalAssetPage(fileUrl('splash.html'), assetsDir)).toBe(true);
    expect(isLocalAssetPage(fileUrl('icon.png'), assetsDir)).toBe(false);
    expect(isLocalAssetPage('file:///tmp/other.html', assetsDir)).toBe(false);
    expect(isLocalAssetPage(`file://${assetsDir}/../package.json`, assetsDir)).toBe(false);
    expect(isLocalAssetPage('file://evil-host/x/assets/splash.html', assetsDir)).toBe(false);
  });
});

describe('ipc sender guard', () => {
  it('accepts top-level frames of our own pages only', () => {
    const check = createSenderCheck(ctx);
    expect(check({ senderFrame: { url: 'http://127.0.0.1:4100/' } })).toBe(true);
    expect(check({ senderFrame: { url: 'http://127.0.0.1:4100/', parent: {} } })).toBe(false);
    expect(check({ senderFrame: { url: 'https://evil.example/' } })).toBe(false);
    expect(check({ senderFrame: null })).toBe(false);
    expect(check({})).toBe(false);
  });
  it('limits the wizard channels to the wizard page', () => {
    const { wizard, app } = createGuardedSenderChecks(ctx);
    expect(wizard({ senderFrame: { url: fileUrl('setup-wizard.html') } })).toBe(true);
    expect(wizard({ senderFrame: { url: fileUrl('splash.html') } })).toBe(false);
    expect(wizard({ senderFrame: { url: 'http://127.0.0.1:4100/' } })).toBe(false);
    expect(app({ senderFrame: { url: 'http://127.0.0.1:4100/' } })).toBe(true);
  });
  it('refuses before the handler runs and logs it', () => {
    const handlers = new Map<string, (e: unknown, ...a: unknown[]) => unknown>();
    const logs: string[] = [];
    const handle = createGuardedHandle({ handle: (c, l) => handlers.set(c, l) }, createSenderCheck(ctx), (m) => logs.push(m));
    let ran = false;
    handle('x', () => { ran = true; return 1; });
    expect(() => handlers.get('x')!({ senderFrame: { url: 'https://evil.example/' } })).toThrow(UntrustedSenderError);
    expect(ran).toBe(false);
    expect(logs).toHaveLength(1);
    expect(handlers.get('x')!({ senderFrame: { url: 'http://127.0.0.1:4100/' } })).toBe(1);
  });
});

describe('ipc validators', () => {
  it('rejects non-objects and unknown or badly typed config keys', () => {
    expect(() => validateConfigPatch('x')).toThrow(InvalidIpcArgument);
    expect(() => validateConfigPatch({ paperWidthMm: 99 })).toThrow(InvalidIpcArgument);
    expect(() => validateConfigPatch({ autoBackupKeep: 'many' })).toThrow(InvalidIpcArgument);
    const ok = validateConfigPatch({ autoBackupKeep: 7 });
    expect(ok.autoBackupKeep).toBe(7);
    expect(Object.keys(validateConfigPatch({ nope: 1 } as never))).not.toContain('nope');
  });
  it('limits open targets and folder paths', () => {
    expect(validateOpenTarget('logs')).toBe('logs');
    expect(() => validateOpenTarget('C:\\Windows')).toThrow(InvalidIpcArgument);
    expect(() => validateFolderPath('relative/dir', 'folder', false)).toThrow(InvalidIpcArgument);
    expect(() => validateFolderPath('a\0b', 'folder', false)).toThrow(InvalidIpcArgument);
    expect(validateFolderPath('', 'folder', true)).toBe('');
  });
  it('accepts only http(s) server addresses', () => {
    expect(() => validateServerUrlArg('file:///etc/passwd')).toThrow(InvalidIpcArgument);
    expect(() => validateServerUrlArg(42)).toThrow(InvalidIpcArgument);
  });
  it('checks the setup input', () => {
    const base = {
      mode: 'local', lanServerUrl: '',
      backup: { dir: path.resolve('/tmp/bk'), enabled: true, intervalHours: 12, keep: 14, onExit: true },
      printer: { name: '', paperWidthMm: 80, autoOpenCashDrawer: false },
      admin: { pharmacyNameAr: 'ص', pharmacyNameEn: 'P', branchNameAr: 'ف', branchNameEn: 'B', ownerUsername: 'owner', ownerFullNameAr: 'م', ownerFullNameEn: 'O', ownerPassword: 'longenough1' },
    };
    expect(validateSetupInput(base).admin?.ownerUsername).toBe('owner');
    expect(() => validateSetupInput({ ...base, admin: { ...base.admin, ownerPassword: 'short' } })).toThrow(InvalidIpcArgument);
    expect(() => validateSetupInput({ ...base, admin: { ...base.admin, ownerUsername: 'a b' } })).toThrow(InvalidIpcArgument);
    expect(() => validateSetupInput({ ...base, mode: 'cloud' })).toThrow(InvalidIpcArgument);
  });
});

describe('content security policy', () => {
  it('keeps the app policy closed to remote code and frames', () => {
    expect(APP_CSP).toContain("script-src 'self' 'wasm-unsafe-eval'");
    expect(APP_CSP).not.toContain("'unsafe-eval'");
    expect(APP_CSP).toContain("object-src 'none'");
    expect(APP_CSP).toContain("frame-ancestors 'none'");
  });
  for (const page of ['splash.html', 'setup-wizard.html', 'engine-error.html', 'version-mismatch.html']) {
    it(`${page} pins its inline script by hash (run node scripts/csp-hashes.mjs if this fails)`, () => {
      const html = fs.readFileSync(path.join(assetsDir, page), 'utf8');
      expect(declaredLocalPageCsp(html)).toBe(expectedLocalPageCsp(html));
      expect(declaredLocalPageCsp(html)).not.toContain("'unsafe-inline'; connect");
      expect(declaredLocalPageCsp(html)).toContain("connect-src 'none'");
    });
  }
  it('withFreshCsp is idempotent and tracks script changes', () => {
    const html = '<html><head></head><body><script>1</script></body></html>';
    const once = withFreshCsp(html);
    expect(withFreshCsp(once)).toBe(once);
    expect(withFreshCsp(once.replace('<script>1', '<script>2'))).not.toBe(once);
    expect(inlineScripts(once)).toEqual(['1']);
  });
});

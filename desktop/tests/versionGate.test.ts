import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { compareServerVersion, versionMismatchMessage } from '../src/server/versionGate';

const DESKTOP_ROOT = path.resolve(__dirname, '..');

describe('compareServerVersion', () => {
  it('accepts only the exact same version string', () => {
    expect(compareServerVersion('2.0.10', '2.0.10')).toBe('ok');
    expect(compareServerVersion(' 2.0.10 ', '2.0.10')).toBe('ok');
  });

  it('refuses a patch bump: in this project the contract breaks at any digit', () => {
    expect(compareServerVersion('2.0.11', '2.0.10')).toBe('mismatch');
    expect(compareServerVersion('2.0.1', '2.0.10')).toBe('mismatch');
    expect(compareServerVersion('2.1.0', '2.0.10')).toBe('mismatch');
    expect(compareServerVersion('1.9.9', '2.0.10')).toBe('mismatch');
  });

  it('a server that declares no version is unknown, never a pass', () => {
    expect(compareServerVersion(undefined, '2.0.10')).toBe('unknown');
    expect(compareServerVersion('', '2.0.10')).toBe('unknown');
    expect(compareServerVersion('   ', '2.0.10')).toBe('unknown');
  });
});

describe('versionMismatchMessage', () => {
  it('names both versions and says who can fix it', () => {
    const m = versionMismatchMessage('2.0.11', '2.0.10');
    expect(m).toContain('2.0.11');
    expect(m).toContain('2.0.10');
    expect(m).toContain('مسؤول النظام');
  });

  it('does not invent a server version when the server declares none', () => {
    const m = versionMismatchMessage(null, '2.0.10');
    expect(m).toContain('2.0.10');
    expect(m).not.toContain('null');
    expect(m).not.toContain('undefined');
    expect(m).not.toMatch(/\bX\b/);
    expect(m).toContain('مش معلن');
  });
});

describe('wiring', () => {
  it('main.ts gives the monitor this build version and swaps in the mismatch page', () => {
    const main = fs.readFileSync(path.join(DESKTOP_ROOT, 'src', 'main.ts'), 'utf-8');
    expect(main).toContain('clientVersion: appVersion');
    expect(main).toContain('loadVersionMismatch');
  });

  it('the mismatch page is a real asset that the window manager loads by file', () => {
    const wm = fs.readFileSync(path.join(DESKTOP_ROOT, 'src', 'window', 'windowManager.ts'), 'utf-8');
    expect(wm).toContain("'version-mismatch.html'");
    expect(fs.existsSync(path.join(DESKTOP_ROOT, 'assets', 'version-mismatch.html'))).toBe(true);
  });
});

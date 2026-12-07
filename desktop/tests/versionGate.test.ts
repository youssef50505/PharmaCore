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

// "مسؤول النظام" (system administrator) is the intended addressee, not a typo for the product's usual "المدير":
// a shared LAN server is updated by whoever runs it, which is not always the owner.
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
  it('the shell builds the monitor with this build version and passes it to startup as the gate', () => {
    const main = fs.readFileSync(path.join(DESKTOP_ROOT, 'src', 'main.ts'), 'utf-8');
    expect(main).toContain('createLanGate({ getTarget:');
    expect(main).toContain('serverGate: serverMonitor');
  });

  it('the gate is the monitor, told this build version, and it swaps in the mismatch page', () => {
    const gate = fs.readFileSync(path.join(DESKTOP_ROOT, 'src', 'lifecycle', 'lanMonitor.ts'), 'utf-8');
    expect(gate).toContain('clientVersion: opts.appVersion');
    expect(gate).toContain('loadVersionMismatch');
    expect(gate).toContain('loadApp');
  });

  it('the mismatch page is a real asset that the window manager loads by file', () => {
    const wm = fs.readFileSync(path.join(DESKTOP_ROOT, 'src', 'window', 'windowManager.ts'), 'utf-8');
    expect(wm).toContain("'version-mismatch.html'");
    expect(fs.existsSync(path.join(DESKTOP_ROOT, 'assets', 'version-mismatch.html'))).toBe(true);
  });
});

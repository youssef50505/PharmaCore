import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { compareServerVersion, versionNoteMessage, majorMinor, versionMismatchMessage } from '../src/server/versionGate';

const DESKTOP_ROOT = path.resolve(__dirname, '..');

// The rule is `major.minor`, not the whole string, and it refuses only on evidence of incompatibility: a patch gap
// is release bookkeeping (three independent literals nothing forces to move together), and a missing version is a
// missing fact. Both are allowed and logged; only another `major.minor` closes the till.
describe('compareServerVersion', () => {
  it('the same build is ok', () => {
    expect(compareServerVersion('2.0.10', '2.0.10')).toBe('ok');
    expect(compareServerVersion(' 2.0.10 ', '2.0.10')).toBe('ok');
  });

  it('a patch difference is allowed, never a mismatch', () => {
    expect(compareServerVersion('2.0.11', '2.0.10')).toBe('patch');
    expect(compareServerVersion('2.0.9', '2.0.10')).toBe('patch');
    expect(compareServerVersion('2.0.110', '2.0.10')).toBe('patch');
  });

  it('an -rc build of the same major.minor is allowed', () => {
    expect(compareServerVersion('2.0.11', '2.0.11-rc2')).toBe('patch');
    expect(compareServerVersion('2.0.11-rc2', '2.0.11')).toBe('patch');
    expect(compareServerVersion('2.0.10', '2.0.10-rc1')).toBe('patch');
  });

  it('another major.minor is a mismatch', () => {
    expect(compareServerVersion('2.1.0', '2.0.10')).toBe('mismatch');
    expect(compareServerVersion('3.0.0', '2.0.10')).toBe('mismatch');
    expect(compareServerVersion('1.9.9', '2.0.10')).toBe('mismatch');
  });

  it('a server that declares no version is unknown, and unknown allows selling', () => {
    expect(compareServerVersion(undefined, '2.0.10')).toBe('unknown');
    expect(compareServerVersion('', '2.0.10')).toBe('unknown');
    expect(compareServerVersion('   ', '2.0.10')).toBe('unknown');
    // the installed v2.0.10 server answers without a `version` field: blocking on that stops every terminal
    expect(compareServerVersion(undefined, '2.0.10')).not.toBe('mismatch');
  });

  it('an unreadable version is unknown too, not a guess', () => {
    expect(compareServerVersion('dev', '2.0.10')).toBe('unknown');
    expect(compareServerVersion('2.0.10', 'dev')).toBe('unknown');
  });

  it('reads the pair out of a normal version string', () => {
    expect(majorMinor('2.0.10')).toBe('2.0');
    expect(majorMinor('v2.0.10')).toBe('2.0');
    expect(majorMinor('2.0.11-rc3')).toBe('2.0');
    expect(majorMinor('dev')).toBeNull();
  });
});

// "مسؤول النظام" (system administrator) is the intended addressee, not a typo for the product's usual "المدير":
// a shared LAN server is updated by whoever runs it, which is not always the owner.
describe('versionMismatchMessage', () => {
  // The sentence has to say which side moves. A terminal updates itself and a LAN server is updated by whoever runs
  // it, so "update the program" on a terminal that is already the newer build sends the cashier to do nothing.
  it('a newer server: update the program, and the administrator is still an option', () => {
    const m = versionMismatchMessage('2.1.0', '2.0.10');
    expect(m).toContain('2.1.0');
    expect(m).toContain('2.0.10');
    expect(m).toContain('حدّث البرنامج');
    expect(m).toContain('مسؤول النظام');
    expect(m).not.toContain('لتحديث السيرفر');
  });

  it('a newer program: the server is what needs updating', () => {
    const m = versionMismatchMessage('2.0.10', '2.1.0');
    expect(m).toContain('2.1.0');
    expect(m).toContain('2.0.10');
    expect(m).toContain('لتحديث السيرفر');
    expect(m).not.toContain('حدّث البرنامج');
  });

  it('a difference with no clear direction says only what is true', () => {
    // only reachable when a version string carries no readable pair: then no side can be named as the one to move
    const m = versionMismatchMessage('2.1.0', 'dev');
    expect(m).toContain('مسؤول النظام');
    expect(m).not.toContain('حدّث البرنامج');
    expect(m).not.toContain('لتحديث السيرفر');
  });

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

  // The same gate refuses a return, a refund and a payment on an account. A cashier holding a customer who wants
  // their money back must not be told to update the program "so you can sell".
  it('money the till gives back is told what it is refused for', () => {
    const ahead = versionMismatchMessage('2.1.0', '2.0.10', 'money');
    expect(ahead).toContain('2.1.0');
    expect(ahead).toContain('2.0.10');
    expect(ahead).toContain('حدّث البرنامج');
    expect(ahead).toContain('مرتجع');
    expect(ahead).not.toContain('عشان تقدر تبيع');

    const behind = versionMismatchMessage('2.0.10', '2.1.0', 'money');
    expect(behind).toContain('لتحديث السيرفر');
    expect(behind).toContain('مرتجع');
    expect(behind).not.toContain('عشان تقدر تبيع');

    // the sale sentence is the one the shell stores in its snapshot: it does not move when a second purpose is added
    expect(versionMismatchMessage('2.1.0', '2.0.10')).toContain('عشان تقدر تبيع');
  });
});

describe('wiring', () => {
  it('the shell builds the gate with this build version and passes it to startup', () => {
    const main = fs.readFileSync(path.join(DESKTOP_ROOT, 'src', 'main.ts'), 'utf-8');
    expect(main).toContain('createLanGate({ getTarget:');
    expect(main).toContain('serverGate: serverMonitor');
  });

  it('the gate is told this build version, and it never swaps the window', () => {
    const gate = fs.readFileSync(path.join(DESKTOP_ROOT, 'src', 'lifecycle', 'lanMonitor.ts'), 'utf-8');
    expect(gate).toContain('clientVersion: opts.appVersion');
    // the old design loaded a version page over the whole app, which also closed settings and support
    expect(gate).not.toContain('loadVersionMismatch');
    expect(gate).not.toContain('loadApp');
  });

  it('the quiet line names both sides, and never reads like a refusal', () => {
    const patch = versionNoteMessage('2.0.10', '2.0.11');
    expect(patch.ar).toContain('2.0.10');
    expect(patch.ar).toContain('2.0.11');
    expect(patch.ar).toContain('البيع شغال');
    expect(patch.ar).not.toContain('مش ممكن');
    expect(patch.en).toContain('Selling is allowed');
    const unknown = versionNoteMessage(null, '2.0.11');
    expect(unknown.ar).toContain('مش معلن إصداره');
    expect(unknown.ar).toContain('2.0.11');
    expect(unknown.ar).toContain('البيع شغال');
  });

  it('the mismatch page is gone, so nothing can close the app over a version number', () => {
    const wm = fs.readFileSync(path.join(DESKTOP_ROOT, 'src', 'window', 'windowManager.ts'), 'utf-8');
    expect(wm).not.toContain('version-mismatch.html');
    expect(fs.existsSync(path.join(DESKTOP_ROOT, 'assets', 'version-mismatch.html'))).toBe(false);
  });

  it('the till writes are refused at the proxy, which is where every cashier write passes', () => {
    const loopback = fs.readFileSync(path.join(DESKTOP_ROOT, 'src', 'server', 'loopback.ts'), 'utf-8');
    // every path the till uses to move money or stock, in both directions - not just the two documents the gate
    // started with: the return screen posts a return against an invoice, and a refund is a path of its own
    expect(loopback).toContain('/^\\/api\\/sales$/,');
    expect(loopback).toContain('/^\\/api\\/returns$/');
    expect(loopback).toContain('/^\\/api\\/sales\\/\\d+\\/returns$/');
    expect(loopback).toContain('/^\\/api\\/sales\\/\\d+\\/refund$/');
    expect(loopback).toContain('/^\\/api\\/customers\\/\\d+\\/payments$/');
    expect(loopback).toContain('client_version_mismatch');
    expect(loopback).toContain("snap?.state === 'version_mismatch' && isTillWrite(");
  });
});

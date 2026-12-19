/**
 * The desktop installer provisions the owner itself, through the engine's first-run endpoint (#1975). That endpoint
 * now refuses every write until the one-time code the engine printed is presented, so the request has to carry it -
 * and read it from the same file the engine writes, or the installer is refused on a fresh machine.
 */
import { describe, expect, it } from 'vitest';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { readSetupToken, provisionOwner, SETUP_TOKEN_FILENAME } from '../src/setup/provision';

const here = path.dirname(fileURLToPath(import.meta.url));
const desktop = path.resolve(here, '..');
const repo = path.resolve(desktop, '..');

const admin = {
  pharmacyNameAr: 'صيدلية', pharmacyNameEn: 'Pharmacy', branchNameAr: 'فرع', branchNameEn: 'Branch',
  ownerUsername: 'owner1', ownerFullNameAr: 'مالك', ownerFullNameEn: 'Owner', ownerPassword: 'Passw0rd!',
};
const backup = { enabled: false, intervalHours: 24, keep: 7 };

function tmp(): string {
  return fs.mkdtempSync(path.join(os.tmpdir(), 'pc-setup-token-'));
}

describe('the setup code the desktop sends', () => {
  it('is read from the file the engine writes, trimmed', () => {
    const dir = tmp();
    fs.writeFileSync(path.join(dir, SETUP_TOKEN_FILENAME), '  code-123\n');
    expect(readSetupToken(dir)).toBe('code-123');
  });

  it('is undefined when there is no file: a finished setup, or a build that never made one', () => {
    expect(readSetupToken(tmp())).toBeUndefined();
    const dir = tmp();
    fs.writeFileSync(path.join(dir, SETUP_TOKEN_FILENAME), '   \n');
    expect(readSetupToken(dir)).toBeUndefined();
  });

  it('travels on the bootstrap request', async () => {
    const seen: { method: string; pathName: string; options?: { setupToken?: string } }[] = [];
    const request = async (_base: string, method: string, pathName: string, options?: { setupToken?: string }) => {
      seen.push({ method, pathName, options });
      if (pathName === '/api/setup/state') return { status: 200, json: { needs_setup: true } };
      if (pathName === '/api/setup/bootstrap') return { status: 200, json: { status: 'ok' } };
      return { status: 200, json: {} };
    };
    const result = await provisionOwner('http://127.0.0.1:1', admin as never, backup, request as never, 'code-123');
    expect(result.ok).toBe(true);
    const post = seen.find((s) => s.pathName === '/api/setup/bootstrap');
    expect(post?.options?.setupToken).toBe('code-123');
  });

  it('sends nothing when the file is gone, and the engine decides', async () => {
    const seen: { pathName: string; options?: { setupToken?: string } }[] = [];
    const request = async (_base: string, _method: string, pathName: string, options?: { setupToken?: string }) => {
      seen.push({ pathName, options });
      if (pathName === '/api/setup/state') return { status: 200, json: { needs_setup: true } };
      return { status: 200, json: {} };
    };
    await provisionOwner('http://127.0.0.1:1', admin as never, backup, request as never, readSetupToken(tmp()));
    expect(seen.find((s) => s.pathName === '/api/setup/bootstrap')?.options?.setupToken).toBeUndefined();
  });

  it('a refusal names the code and where to find it, not "the engine answered 403"', async () => {
    const request = async (_base: string, _method: string, pathName: string) => {
      if (pathName === '/api/setup/state') return { status: 200, json: { needs_setup: true } };
      return { status: 403, json: { code: 'setup_token_required', detail: 'The setup code this server printed is required.' } };
    };
    const result = await provisionOwner('http://127.0.0.1:1', admin as never, backup, request as never, 'stale');
    expect(result.ok).toBe(false);
    expect(result.error).toContain('The setup code this server printed is required.');
    expect(result.error).toContain(SETUP_TOKEN_FILENAME);
  });

  it('reads the same file name and header the engine uses', () => {
    const engine = fs.readFileSync(path.join(repo, 'backend', 'app', 'modules', 'auth', 'setup_token.py'), 'utf8');
    expect(engine).toContain(`TOKEN_FILENAME = "${SETUP_TOKEN_FILENAME}"`);
    expect(engine).toContain('TOKEN_HEADER = "X-Setup-Token"');
    const api = fs.readFileSync(path.join(desktop, 'src', 'setup', 'engineApi.ts'), 'utf8');
    expect(api).toContain("headers['X-Setup-Token'] = options.setupToken");
  });
});

import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { saveDiagnosticsToDisk } from '../src/diagnostics/shareDiagnostics';

const tempDirs: string[] = [];
function makeTempDir(prefix: string): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), prefix));
  tempDirs.push(dir);
  return dir;
}
afterEach(() => {
  while (tempDirs.length > 0) fs.rmSync(tempDirs.pop()!, { recursive: true, force: true });
});

describe('saveDiagnosticsToDisk', () => {
  it('saves the bundle and reveals it in the file manager', async () => {
    const dir = makeTempDir('diag-share-');
    const dest = path.join(dir, 'bundle.json');
    const reveal = vi.fn();
    const res = await saveDiagnosticsToDisk({
      json: '{"versions":{}}',
      suggestedName: 'pharmacore-diagnostics-2026.json',
      showSaveDialogFn: async () => ({ canceled: false, filePath: dest }),
      revealFn: reveal,
    });
    expect(res).toEqual({ ok: true, savedTo: dest });
    expect(fs.readFileSync(dest, 'utf-8')).toBe('{"versions":{}}');
    expect(reveal).toHaveBeenCalledWith(dest);
  });

  it('rejects a payload that is not a JSON object', async () => {
    const res = await saveDiagnosticsToDisk({ json: '[1,2]', showSaveDialogFn: async () => ({ canceled: true }) });
    expect(res.ok).toBe(false);
    expect(res.error).toMatch(/Invalid/);
  });

  it('reports a canceled dialog without touching disk', async () => {
    const res = await saveDiagnosticsToDisk({
      json: '{}',
      showSaveDialogFn: async () => ({ canceled: true }),
    });
    expect(res).toEqual({ ok: false, canceled: true });
  });

  it('sanitizes the suggested name to a basename with .json', async () => {
    const dir = makeTempDir('diag-share-');
    let usedPath = '';
    const res = await saveDiagnosticsToDisk({
      json: '{}',
      suggestedName: '../escape',
      showSaveDialogFn: async (opts) => {
        expect(path.basename(String(opts.defaultPath))).toBe('escape.json');
        usedPath = path.join(dir, 'escape.json');
        return { canceled: false, filePath: usedPath };
      },
      revealFn: () => {},
    });
    expect(res.ok).toBe(true);
    expect(fs.existsSync(usedPath)).toBe(true);
  });

  it('survives a reveal failure (file is already saved)', async () => {
    const dir = makeTempDir('diag-share-');
    const dest = path.join(dir, 'b.json');
    const res = await saveDiagnosticsToDisk({
      json: '{}',
      showSaveDialogFn: async () => ({ canceled: false, filePath: dest }),
      revealFn: () => { throw new Error('no file manager'); },
    });
    expect(res).toEqual({ ok: true, savedTo: dest });
  });
});

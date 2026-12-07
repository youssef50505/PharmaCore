import path from 'node:path';
import os from 'node:os';
import { describe, expect, it } from 'vitest';
import { startOrSetUp } from '../src/setup/startup';

interface GateSnapshot {
  state: string;
  serverVersion: string | null;
  clientVersion: string;
}

function makeDeps(gate?: { checkNow: () => Promise<GateSnapshot> }) {
  const dir = path.join(os.tmpdir(), 'pharmacore-version-gate-test');
  const shown: string[] = [];
  return {
    shown,
    deps: {
      configStore: {
        getUserDataDirs: () => ({ userData: dir, dataDir: dir, logDir: dir, backupDir: dir }),
        getConfigPath: () => path.join(dir, 'config.json'),
        loadConfig: () => ({ mode: 'lan', lanServerUrl: 'http://192.168.1.100:8000' }),
      },
      stateStore: { load: () => ({ version: 1 as const, completed: true }), markDone: () => {} },
      sidecar: {
        getStatus: () => ({ state: 'lan', mode: 'lan', apiUrl: 'http://192.168.1.100:8000' }),
        start: async () => {},
      },
      windowManager: {
        loadSplash: async () => { shown.push('splash'); },
        loadApp: async () => { shown.push('app'); },
        loadWizard: async () => { shown.push('wizard'); },
        loadVersionMismatch: async (serverVersion: string | null, clientVersion: string) => {
          shown.push(`mismatch:${serverVersion ?? 'none'}:${clientVersion}`);
        },
        sendStatus: () => {},
      },
      loopbackPort: 4123,
      isPackaged: false,
      env: {},
      log: () => {},
      serverGate: gate,
    },
  };
}

describe('startOrSetUp version gate', () => {
  it('refuses to open the selling screen when the server is on another version', async () => {
    const { deps, shown } = makeDeps({
      checkNow: async () => ({ state: 'version_mismatch', serverVersion: '2.0.11', clientVersion: '2.0.10' }),
    });
    const result = await startOrSetUp(deps as never);
    expect(result).toBe('version-mismatch');
    expect(shown).toEqual(['splash', 'mismatch:2.0.11:2.0.10']);
    expect(shown).not.toContain('app');
  });

  it('refuses when the server declares no version at all', async () => {
    const { deps, shown } = makeDeps({
      checkNow: async () => ({ state: 'version_mismatch', serverVersion: null, clientVersion: '2.0.10' }),
    });
    expect(await startOrSetUp(deps as never)).toBe('version-mismatch');
    expect(shown).toEqual(['splash', 'mismatch:none:2.0.10']);
  });

  it('opens the app when the versions match', async () => {
    const { deps, shown } = makeDeps({
      checkNow: async () => ({ state: 'online', serverVersion: '2.0.10', clientVersion: '2.0.10' }),
    });
    expect(await startOrSetUp(deps as never)).toBe('app');
    expect(shown).toEqual(['splash', 'app']);
  });

  it('a local-engine install has no gate and opens as before', async () => {
    const { deps, shown } = makeDeps(undefined);
    expect(await startOrSetUp(deps as never)).toBe('app');
    expect(shown).toEqual(['splash', 'app']);
  });
});

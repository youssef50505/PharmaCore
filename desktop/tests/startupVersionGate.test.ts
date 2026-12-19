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
  const logs: string[] = [];
  return {
    shown,
    logs,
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
        sendStatus: () => {},
      },
      loopbackPort: 4123,
      isPackaged: false,
      env: {},
      log: (m: string) => { logs.push(m); },
      serverGate: gate,
    },
  };
}

// The check runs once at connect for the log and for the state the till reads, and it never closes the app: a
// pharmacy on an incompatible server keeps settings, reports and support open, and only its till writes are
// refused (server/loopback.ts). Closing the whole app over a version number is a second problem, not a fix.
describe('startOrSetUp version check', () => {
  it('opens the app on an incompatible server, and logs it', async () => {
    const { deps, shown, logs } = makeDeps({
      checkNow: async () => ({ state: 'version_mismatch', serverVersion: '2.1.0', clientVersion: '2.0.10' }),
    });
    expect(await startOrSetUp(deps as never)).toBe('app');
    expect(shown).toEqual(['splash', 'app']);
    expect(logs.join('\n')).toContain('version_mismatch');
    expect(logs.join('\n')).toContain('2.1.0');
  });

  it('opens the app when the server declares no version at all', async () => {
    const { deps, shown, logs } = makeDeps({
      checkNow: async () => ({ state: 'online', serverVersion: null, clientVersion: '2.0.10' }),
    });
    expect(await startOrSetUp(deps as never)).toBe('app');
    expect(shown).toEqual(['splash', 'app']);
    expect(logs.join('\n')).toContain('declares no version');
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

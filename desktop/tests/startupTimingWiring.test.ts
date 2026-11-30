import { describe, expect, it } from 'vitest';
import os from 'node:os';
import path from 'node:path';
import { startOrSetUp } from '../src/setup/startup';

function makeDeps(logs: string[], startImpl: () => Promise<void>) {
  const dir = path.join(os.tmpdir(), 'pharmacore-startup-test');
  return {
    configStore: {
      getUserDataDirs: () => ({ userData: dir, dataDir: dir, logDir: dir, backupDir: dir }),
      getConfigPath: () => path.join(dir, 'config.json'),
      loadConfig: () => ({}),
    },
    stateStore: { load: () => null, markDone: () => {} },
    sidecar: { getStatus: () => ({ state: 'stopped' }), start: startImpl },
    windowManager: { loadSplash: async () => {}, loadApp: async () => {}, loadWizard: async () => {}, sendStatus: () => {} },
    loopbackPort: 4123,
    isPackaged: false,
    env: {},
    log: (m: string) => logs.push(m),
  } as any;
}

describe('startOrSetUp startup timing', () => {
  it('logs how long the splash, the engine and the app load took', async () => {
    const logs: string[] = [];
    const result = await startOrSetUp(makeDeps(logs, async () => {}));
    expect(result).toBe('app');
    const line = logs.find((l) => l.startsWith('Startup timing:'));
    expect(line).toBeDefined();
    expect(line).toContain('splash');
    expect(line).toContain('engine');
    expect(line).toContain('app');
    expect(line).toMatch(/splash \d+ms/);
  });

  it('still logs a timing line when the engine fails to start', async () => {
    const logs: string[] = [];
    const result = await startOrSetUp(makeDeps(logs, async () => { throw new Error('engine did not answer'); }));
    expect(result).toBe('error');
    expect(logs.some((l) => l.includes('engine did not answer'))).toBe(true);
    const line = logs.find((l) => l.startsWith('Startup timing:'));
    expect(line).toContain('engine-failed');
  });
});

/**
 * A local install finished without an owner in the form asks the engine whether this database
 * already has accounts. If that answer cannot be read, setup must not finish: a pharmacy with no
 * owner account has nobody who can approve discounts or change settings, and the app would open
 * as if everything was fine.
 */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ConfigStore } from '../src/config/store';
import { SetupStateStore } from '../src/setup/firstRun';
import { createSetupRunner, WizardDeps } from '../src/setup/wizard';
import { SetupCompleteInput } from '../src/shared/types';

let dir: string;

beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'pc-owner-check-'));
});

afterEach(() => {
  fs.rmSync(dir, { recursive: true, force: true });
});

const input: SetupCompleteInput = {
  mode: 'local',
  lanServerUrl: '',
  backup: { dir: '', enabled: false, intervalHours: 12, keep: 14, onExit: false },
  printer: { name: '', paperWidthMm: 80, autoOpenCashDrawer: false },
};

function runner(requestState: WizardDeps['requestState']) {
  const loadApp = vi.fn(async () => {});
  const deps: WizardDeps = {
    configStore: new ConfigStore(dir),
    sidecar: {
      setDirs: () => {},
      start: async () => {},
      getStatus: () => ({ apiUrl: 'http://127.0.0.1:9' }),
    } as unknown as WizardDeps['sidecar'],
    windowManager: { loadApp, isShowingSplash: () => false } as unknown as WizardDeps['windowManager'],
    stateStore: new SetupStateStore(dir),
    getLoopbackPort: () => 5180,
    appVersion: '2.0.2',
    isPackaged: true,
    requestState,
  };
  return { complete: createSetupRunner(deps), loadApp, deps };
}

describe('setup owner check fails closed', () => {
  it('does not finish setup when the engine state call rejects', async () => {
    const { complete, loadApp } = runner(async () => {
      throw new Error('engine unreachable');
    });
    const result = await complete(input);
    expect(result.ok).toBe(false);
    expect(result.step).toBe('account');
    expect(result.code).toBe('owner_check_failed');
    expect(result.error).toContain('engine unreachable');
    expect(loadApp).not.toHaveBeenCalled();
  });

  it('does not finish setup when the engine answers 500', async () => {
    const { complete, loadApp } = runner(async () => ({ status: 500, json: null }));
    const result = await complete(input);
    expect(result.ok).toBe(false);
    expect(result.step).toBe('account');
    expect(result.code).toBe('owner_check_failed');
    expect(loadApp).not.toHaveBeenCalled();
  });

  it('does not finish setup when the engine answers 200 with no readable body', async () => {
    const { complete } = runner(async () => ({ status: 200, json: null }));
    const result = await complete(input);
    expect(result.ok).toBe(false);
    expect(result.code).toBe('owner_check_failed');
  });

  it('still asks for the owner account when the engine says it needs setup', async () => {
    const { complete, loadApp } = runner(async () => ({ status: 200, json: { needs_setup: true } }));
    const result = await complete(input);
    expect(result).toMatchObject({ ok: false, step: 'account', code: 'admin_required' });
    expect(loadApp).not.toHaveBeenCalled();
  });

  it('still finishes when the engine says accounts already exist', async () => {
    const { complete, loadApp } = runner(async () => ({ status: 200, json: { needs_setup: false } }));
    const result = await complete(input);
    expect(result).toEqual({ ok: true });
    expect(loadApp).toHaveBeenCalledWith(5180);
  });
});

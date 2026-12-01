import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { SETUP_STATE_FILE, SetupStateStore, sanitizeSetupDraft } from '../src/setup/firstRun';
import { buildSetupState } from '../src/setup/wizard';
import { ConfigStore } from '../src/config/store';

let dir: string;

beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'pharmacore-resume-'));
});

afterEach(() => {
  fs.rmSync(dir, { recursive: true, force: true });
});

describe('setup draft (wizard resume)', () => {
  it('saves non-secret fields and loads them back', () => {
    const store = new SetupStateStore(dir);
    store.saveDraft({ pharmacyNameAr: 'صيدلية النور', ownerUsername: 'nour' });
    const loaded = store.load();
    expect(loaded?.draft).toEqual({ pharmacyNameAr: 'صيدلية النور', ownerUsername: 'nour' });
  });

  it('never persists a password or other unlisted keys', () => {
    const store = new SetupStateStore(dir);
    store.saveDraft({ ownerUsername: 'nour', ownerPassword: 'secret123', password: 'secret123', hacker: '<script>' });
    const raw = JSON.parse(fs.readFileSync(path.join(dir, SETUP_STATE_FILE), 'utf-8'));
    expect(JSON.stringify(raw)).not.toContain('secret123');
    expect(JSON.stringify(raw)).not.toContain('hacker');
    expect(raw.draft).toEqual({ ownerUsername: 'nour' });
  });

  it('trims, caps length, and drops empty values', () => {
    const draft = sanitizeSetupDraft({ ownerUsername: '  nour  ', pharmacyNameAr: '   ', branchNameAr: 'x'.repeat(500) });
    expect(draft?.ownerUsername).toBe('nour');
    expect(draft?.pharmacyNameAr).toBeUndefined();
    expect(draft?.branchNameAr).toHaveLength(200);
    expect(sanitizeSetupDraft({})).toBeUndefined();
    expect(sanitizeSetupDraft('junk')).toBeUndefined();
  });

  it('keeps an existing started/completed state when saving a draft', () => {
    const store = new SetupStateStore(dir);
    store.markStarted();
    store.saveDraft({ ownerUsername: 'nour' });
    const loaded = store.load();
    expect(loaded?.completed).toBe(false);
    expect(loaded?.draft?.ownerUsername).toBe('nour');
  });

  it('clears the draft when the wizard is finished', () => {
    const store = new SetupStateStore(dir);
    store.saveDraft({ ownerUsername: 'nour' });
    store.markDone('wizard', 'local');
    expect(store.load()?.draft).toBeUndefined();
  });

  it('buildSetupState exposes the saved draft to the wizard page', () => {
    const stateStore = new SetupStateStore(dir);
    stateStore.saveDraft({ ownerUsername: 'nour', pharmacyNameAr: 'صيدلية النور' });
    const configStore = new ConfigStore(dir);
    const state = buildSetupState({ configStore, appVersion: '2.0.2', isPackaged: true, stateStore });
    expect(state.draft).toEqual({ ownerUsername: 'nour', pharmacyNameAr: 'صيدلية النور' });
  });
});

describe('setup-wizard.html resume wiring', () => {
  const html = fs.readFileSync(path.join(__dirname, '..', 'assets', 'setup-wizard.html'), 'utf-8');

  it('saves the draft on input and pre-fills it on load', () => {
    expect(html).toContain('saveDraft');
    expect(html).toContain('prefillDraft(state.draft)');
    expect(html).toContain("addEventListener('input', saveDraftSoon)");
  });

  it('draft field map never includes the password field', () => {
    const mapLine = html.split('\n').find((line) => line.includes('DRAFT_FIELDS = {'));
    expect(mapLine).toBeDefined();
    expect(mapLine).not.toContain('ow-pass');
    expect(mapLine).not.toContain('assword');
  });
});

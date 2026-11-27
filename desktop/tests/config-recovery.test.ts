import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { listLocalBackups } from '../src/backup/localBackup';
import { ConfigStore, DEFAULT_CONFIG } from '../src/config/store';

const dirs: string[] = [];
function tmp(): string {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), 'pharmacore-cfg-'));
  dirs.push(d);
  return d;
}
afterEach(() => {
  while (dirs.length) fs.rmSync(dirs.pop()!, { recursive: true, force: true });
});

describe('config corruption recovery', () => {
  it('restores the last saved settings when the file is damaged, so a LAN counter stays a LAN counter', () => {
    const store = new ConfigStore(tmp());
    store.saveConfig({ mode: 'lan', lanServerUrl: 'http://192.168.1.50:8000' });
    store.saveConfig({ printerName: 'Counter 1' });
    fs.writeFileSync(store.getConfigPath(), '{"mode": "lan", "lanServ');

    const messages: string[] = [];
    const cfg = store.loadConfig((m) => messages.push(m));
    expect(cfg.mode).toBe('lan');
    expect(cfg.lanServerUrl).toBe('http://192.168.1.50:8000');
    expect(messages).toHaveLength(1);
    expect(messages[0]).toContain('restored');
    // The damaged file is kept for inspection and the repaired config is on disk again.
    const kept = fs.readdirSync(path.dirname(store.getConfigPath())).filter((f) => f.includes('.corrupt-'));
    expect(kept).toHaveLength(1);
    expect(JSON.parse(fs.readFileSync(store.getConfigPath(), 'utf-8')).mode).toBe('lan');
    expect(store.loadConfig((m) => messages.push(m)).mode).toBe('lan');
    expect(messages).toHaveLength(1);
  });

  it('falls back to defaults and says so when there is no earlier copy', () => {
    const store = new ConfigStore(tmp());
    store.getUserDataDirs();
    fs.writeFileSync(store.getConfigPath(), 'not json at all');
    const messages: string[] = [];
    expect(store.loadConfig((m) => messages.push(m))).toEqual(DEFAULT_CONFIG);
    expect(messages[0]).toContain('defaults');
  });

  it('treats a JSON value that is not an object as damaged', () => {
    const store = new ConfigStore(tmp());
    store.saveConfig({ localPort: 19000 });
    store.saveConfig({ localPort: 19001 });
    fs.writeFileSync(store.getConfigPath(), '[1,2,3]');
    expect(store.loadConfig().localPort).toBe(19000);
  });

  it('does not report a missing config as damage (first run)', () => {
    const store = new ConfigStore(tmp());
    const messages: string[] = [];
    expect(store.loadConfig((m) => messages.push(m))).toEqual(DEFAULT_CONFIG);
    expect(messages).toEqual([]);
  });

  it('does not copy a damaged file over the last good backup on save', () => {
    const store = new ConfigStore(tmp());
    store.saveConfig({ localPort: 19000 });
    store.saveConfig({ localPort: 19001 });
    fs.writeFileSync(store.getConfigPath(), '{broken');
    store.saveConfig({ printerName: 'X' });
    expect(JSON.parse(fs.readFileSync(store.getConfigBackupPath(), 'utf-8')).localPort).toBe(19000);
  });
});

describe('backup listing', () => {
  it('never lists a snapshot that is still being written', () => {
    const dir = tmp();
    fs.writeFileSync(path.join(dir, 'pharmacore_backup_1.db'), 'x');
    fs.writeFileSync(path.join(dir, 'pharmacore_backup_2.db.partial'), 'x');
    fs.writeFileSync(path.join(dir, 'pharmacore_backup_3.db.tmp'), 'x');
    expect(listLocalBackups(dir).map((b) => b.name)).toEqual(['pharmacore_backup_1.db']);
  });
});

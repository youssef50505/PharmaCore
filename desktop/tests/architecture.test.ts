import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const DESKTOP_ROOT = path.resolve(__dirname, '..');
const PNG_SIGNATURE = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);

function readPngDimensions(filePath: string): { width: number; height: number } {
  const buf = fs.readFileSync(filePath);
  expect(buf.subarray(0, 8)).toEqual(PNG_SIGNATURE);
  expect(buf.subarray(12, 16).toString('ascii')).toBe('IHDR');
  return {
    width: buf.readUInt32BE(16),
    height: buf.readUInt32BE(20),
  };
}

describe('Desktop architecture & commercial asset invariants', () => {
  it('provides all required brand icons with valid PNG and multi-size Windows ICO headers', () => {
    const assetsDir = path.join(DESKTOP_ROOT, 'assets');
    for (const file of ['icon.svg', 'icon.png', 'tray.png', 'icon.ico', 'splash.html']) {
      const full = path.join(assetsDir, file);
      expect(fs.existsSync(full), `Missing asset: ${file}`).toBe(true);
      expect(fs.statSync(full).size, `Empty asset: ${file}`).toBeGreaterThan(0);
    }

    expect(readPngDimensions(path.join(assetsDir, 'icon.png'))).toEqual({ width: 512, height: 512 });
    expect(readPngDimensions(path.join(assetsDir, 'tray.png'))).toEqual({ width: 32, height: 32 });

    // Validate Windows ICO binary header & embedded PNG frames (16, 32, 48, 64, 128, 256)
    const ico = fs.readFileSync(path.join(assetsDir, 'icon.ico'));
    expect(ico.readUInt16LE(0)).toBe(0); // reserved
    expect(ico.readUInt16LE(2)).toBe(1); // type = ICO
    const count = ico.readUInt16LE(4);
    expect(count).toBe(6);

    const sizes: number[] = [];
    for (let i = 0; i < count; i++) {
      const base = 6 + i * 16;
      const w = ico[base] === 0 ? 256 : ico[base];
      const h = ico[base + 1] === 0 ? 256 : ico[base + 1];
      const bytesInRes = ico.readUInt32LE(base + 8);
      const imageOffset = ico.readUInt32LE(base + 12);
      expect(w).toBe(h);
      sizes.push(w);
      expect(bytesInRes).toBeGreaterThan(32);
      expect(ico.subarray(imageOffset, imageOffset + 8)).toEqual(PNG_SIGNATURE);
    }
    expect(sizes).toEqual([16, 32, 48, 64, 128, 256]);
  });

  it('maintains modular src/ directory layout and keeps main.ts as a thin composition root', () => {
    const requiredModules = [
      'src/shared/types.ts',
      'src/shared/channels.ts',
      'src/config/store.ts',
      'src/logging/logger.ts',
      'src/sidecar/health.ts',
      'src/sidecar/manager.ts',
      'src/server/loopback.ts',
      'src/hardware/printer.ts',
      'src/backup/localBackup.ts',
      'src/updater/autoUpdater.ts',
      'src/window/tray.ts',
      'src/window/statusLabels.ts',
      'src/window/notifier.ts',
      'src/lifecycle/shutdown.ts',
      'src/window/menu.ts',
      'src/window/windowManager.ts',
      'src/ipc/handlers.ts',
      'src/preload.ts',
      'src/main.ts',
      'build/installer.nsh',
      'scripts/ensure-electron.cjs',
      'scripts/generate-icons.mjs',
      'scripts/build-sidecar.mjs',
      'electron-builder.config.cjs',
    ];

    for (const rel of requiredModules) {
      expect(fs.existsSync(path.join(DESKTOP_ROOT, rel)), `Missing module: ${rel}`).toBe(true);
    }

    const mainLines = fs.readFileSync(path.join(DESKTOP_ROOT, 'src', 'main.ts'), 'utf-8').split(/\r?\n/).length;
    // Exact, not a budget: main.ts is at its cap, so the next thing that wants a line here goes to lifecycle/
    // instead (the LAN version gate lives in lifecycle/lanMonitor.ts for that reason).
    expect(mainLines).toBeLessThanOrEqual(199);
  });

  it('uses centralized IPC_CHANNELS constants in preload.ts and ipc/handlers.ts (no magic strings)', () => {
    const preloadSrc = fs.readFileSync(path.join(DESKTOP_ROOT, 'src', 'preload.ts'), 'utf-8');
    const handlersSrc = fs.readFileSync(path.join(DESKTOP_ROOT, 'src', 'ipc', 'handlers.ts'), 'utf-8');

    expect(preloadSrc).toContain('IPC_CHANNELS');
    expect(preloadSrc).not.toMatch(/['"]pharmacore:/);
    expect(handlersSrc).toContain('IPC_CHANNELS');
    expect(handlersSrc).not.toMatch(/['"]pharmacore:/);
  });
});

import fs from 'node:fs';
import path from 'node:path';
import type { BrowserWindow, SaveDialogOptions, SaveDialogReturnValue } from 'electron';
import { DesktopBackupEntry } from '../shared/types';

export function listLocalBackups(backupDir: string): DesktopBackupEntry[] {
  if (!fs.existsSync(backupDir)) {
    return [];
  }

  const entries: DesktopBackupEntry[] = [];
  for (const name of fs.readdirSync(backupDir)) {
    // `.partial` is the engine's side file while a snapshot is being written; `.tmp` is ours.
    if (name.endsWith('.tmp') || name.endsWith('.partial') || name.startsWith('.')) continue;
    const fullPath = path.join(backupDir, name);
    try {
      const stat = fs.statSync(fullPath);
      if (!stat.isFile()) continue;
      entries.push({
        name,
        sizeBytes: stat.size,
        modifiedAt: stat.mtime.toISOString(),
      });
    } catch {
      // ignore unreadable entry
    }
  }

  entries.sort((a, b) => b.modifiedAt.localeCompare(a.modifiedAt));
  return entries;
}

export interface ExportBackupOptions {
  backupDir: string;
  filename?: string;
  parentWindow?: BrowserWindow | null;
  showSaveDialogFn?: (options: SaveDialogOptions) => Promise<SaveDialogReturnValue>;
}

export async function exportBackupToDisk(
  options: ExportBackupOptions
): Promise<{ ok: boolean; savedTo?: string; error?: string }> {
  const backups = listLocalBackups(options.backupDir);

  let selectedName: string | undefined;
  if (options.filename && options.filename.trim()) {
    const safeName = path.basename(options.filename.trim());
    if (safeName !== options.filename.trim()) {
      return { ok: false, error: 'Invalid backup filename' };
    }
    const match = backups.find((b) => b.name === safeName);
    if (!match) {
      return { ok: false, error: `Backup file not found: ${safeName}` };
    }
    selectedName = match.name;
  } else if (backups.length > 0) {
    selectedName = backups[0].name;
  }

  if (!selectedName) {
    return {
      ok: false,
      error: 'لا توجد نسخة احتياطية محلية للتصدير / No local backup file found to export',
    };
  }

  const sourcePath = path.join(options.backupDir, selectedName);
  const ext = path.extname(selectedName).replace(/^\./, '') || 'db';

  const dialogOptions: SaveDialogOptions = {
    title: 'تصدير نسخة احتياطية / Export PharmaCore Backup',
    defaultPath: selectedName,
    filters: [
      { name: 'PharmaCore Backup', extensions: [ext, 'db', 'sql', 'zip', 'gz'] },
      { name: 'All Files', extensions: ['*'] },
    ],
  };

  const showSaveDialog =
    options.showSaveDialogFn ??
    (async (opts: SaveDialogOptions) => {
      const { dialog } = require('electron') as typeof import('electron');
      if (options.parentWindow && !options.parentWindow.isDestroyed()) {
        return dialog.showSaveDialog(options.parentWindow, opts);
      }
      return dialog.showSaveDialog(opts);
    });

  try {
    const result = await showSaveDialog(dialogOptions);
    if (result.canceled || !result.filePath) {
      return { ok: false, error: 'Cancelled' };
    }
    fs.mkdirSync(path.dirname(result.filePath), { recursive: true });
    fs.copyFileSync(sourcePath, result.filePath);
    return { ok: true, savedTo: result.filePath };
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : String(err);
    return { ok: false, error: msg };
  }
}

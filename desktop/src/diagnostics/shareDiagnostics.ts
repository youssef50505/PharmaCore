import fs from 'node:fs';
import path from 'node:path';
import type { BrowserWindow, SaveDialogOptions, SaveDialogReturnValue } from 'electron';

/**
 * One-click "share diagnostics": the owner picks where to save the bundle, then the file
 * manager opens with the saved file selected so it can be dragged straight into WhatsApp,
 * email or a USB stick. No upload happens anywhere.
 */

const MAX_BUNDLE_BYTES = 5 * 1024 * 1024;

export interface SaveDiagnosticsOptions {
  json: string;
  suggestedName?: string;
  parentWindow?: BrowserWindow | null;
  showSaveDialogFn?: (options: SaveDialogOptions) => Promise<SaveDialogReturnValue>;
  revealFn?: (savedPath: string) => void;
}

export async function saveDiagnosticsToDisk(
  options: SaveDiagnosticsOptions
): Promise<{ ok: boolean; savedTo?: string; canceled?: boolean; error?: string }> {
  const json = options.json;
  if (typeof json !== 'string' || !json.trim().startsWith('{')) {
    return { ok: false, error: 'Invalid diagnostics bundle' };
  }
  if (Buffer.byteLength(json, 'utf-8') > MAX_BUNDLE_BYTES) {
    return { ok: false, error: 'Diagnostics bundle is unexpectedly large' };
  }

  let name = (options.suggestedName ?? '').trim() || 'pharmacore-diagnostics.json';
  name = path.basename(name);
  if (!name.toLowerCase().endsWith('.json')) {
    name = `${name}.json`;
  }

  const showSaveDialog =
    options.showSaveDialogFn ??
    (async (opts: SaveDialogOptions) => {
      const { dialog } = require('electron') as typeof import('electron');
      if (options.parentWindow && !options.parentWindow.isDestroyed()) {
        return dialog.showSaveDialog(options.parentWindow, opts);
      }
      return dialog.showSaveDialog(opts);
    });

  const result = await showSaveDialog({
    title: 'مشاركة ملف التشخيص / Share diagnostics bundle',
    defaultPath: name,
    filters: [
      { name: 'Diagnostics (JSON)', extensions: ['json'] },
      { name: 'All Files', extensions: ['*'] },
    ],
  });
  if (result.canceled || !result.filePath) {
    return { ok: false, canceled: true };
  }

  try {
    fs.writeFileSync(result.filePath, json, 'utf-8');
  } catch (err) {
    return { ok: false, error: err instanceof Error ? err.message : String(err) };
  }

  const reveal =
    options.revealFn ??
    ((savedPath: string) => {
      const { shell } = require('electron') as typeof import('electron');
      shell.showItemInFolder(savedPath);
    });
  try {
    reveal(result.filePath);
  } catch {
    // Revealing is a courtesy; the file is saved either way.
  }
  return { ok: true, savedTo: result.filePath };
}

import type { DesktopConfig } from '../shared/types';

export type RestartReason = 'none' | 'local' | 'lan';

/**
 * Which engine restart a settings save needs.
 *
 * A backup-folder change belongs in here on purpose. The engine reads PHARMACORE_BACKUP_DIR once, when
 * the process starts (`backend/app/core/database.py`), and its scheduled backup, its restore list and
 * the first-run upload all read that value. Saving a new folder without a restart would leave the
 * engine writing automatic backups into the old folder, where the panel's list of the new folder never
 * shows them: two backup folders, one of them invisible to the operator.
 *
 * The panel says when this happened, so a save that pauses the till for a few seconds is never a
 * surprise on the counter.
 */
export function restartForConfigChange(prev: DesktopConfig, next: DesktopConfig): RestartReason {
  if (
    next.mode === 'local' &&
    (prev.mode !== 'local' ||
      prev.localPort !== next.localPort ||
      prev.databaseUrl !== next.databaseUrl ||
      prev.backupDir !== next.backupDir)
  ) {
    return 'local';
  }
  if (next.mode === 'lan' && (prev.mode !== 'lan' || prev.lanServerUrl !== next.lanServerUrl)) {
    return 'lan';
  }
  return 'none';
}

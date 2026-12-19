import { describe, it, expect } from 'vitest';
import { backupFailureText } from './backupFailureText';

const apiError = (code: string, message: string) => Object.assign(new Error(message), { code });

describe('backupFailureText', () => {
  it('a damaged backup says it is damaged, that nothing changed, and keeps SQLite out of the headline', () => {
    const raw = 'Backup file failed its integrity check: *** in database main ***\nFragmentation of 186 bytes reported as 0 on page 377';
    const text = backupFailureText(apiError('backup_invalid', raw), 'en', 'restore');
    const [headline, detail] = text.split('\n');
    expect(headline).toBe('This backup file is damaged and cannot be restored. Try another copy or take a fresh backup. Your database was not changed.');
    expect(headline).not.toContain('Fragmentation');
    expect(headline).not.toContain('page 377');
    // the engine's own words survive for support, on the second line
    expect(detail).toContain('Fragmentation of 186 bytes');
  });

  it('a missing backup is not reported as a damaged one', () => {
    const text = backupFailureText(apiError('backup_not_found', 'Backup file not found.'), 'ar', 'restore');
    expect(text.split('\n')[0]).toContain('مش موجودة');
    expect(text.split('\n')[0]).toContain('ماتغيرتش');
  });

  it('a restore that stopped half way never promises the database was untouched', () => {
    const text = backupFailureText(apiError('backup_failed', 'could not replace the file'), 'en', 'restore');
    expect(text).not.toContain('Your database was not changed');
    expect(text).toContain('safety copy is kept');
  });

  it('the dry run says the file will not open, not that a restore was refused', () => {
    const text = backupFailureText(apiError('backup_invalid', 'Backup file failed its integrity check: database disk image is malformed'), 'en', 'check');
    expect(text.split('\n')[0]).toContain('will not open');
    expect(text).not.toContain('cannot be restored');
  });

  it('an unknown failure still gets a sentence, with the raw line underneath', () => {
    const text = backupFailureText(new Error('EACCES: permission denied, open /backups/x.db'), 'en', 'restore');
    const [headline, detail] = text.split('\n');
    expect(headline).toBe('The action could not be completed. Try again, and if it repeats send these details to support.');
    expect(detail).toBe('EACCES: permission denied, open /backups/x.db');
  });

  it('never prints a multi-line engine dump as the headline', () => {
    const text = backupFailureText(apiError('backup_invalid', 'a\nb\nc'), 'ar', 'check');
    expect(text.split('\n').length).toBe(2);
    expect(text.split('\n')[0]).not.toBe('a');
  });
});

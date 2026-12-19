import { describe, expect, it } from 'vitest';
import { backupAgeText, backupTone } from '@/modules/platform/components/SystemHealthPanel';

describe('System Health helpers', () => {
  it('colors backup age', () => {
    const mk = (h: number | null) => ({ filename: 'x', created_at: null, age_hours: h, count: 1 });
    expect(backupTone(mk(2))).toBe('ok');
    expect(backupTone(mk(60))).toBe('warn');
    expect(backupTone(mk(24 * 9))).toBe('bad');
    expect(backupTone(mk(null))).toBe('bad');
  });
  it('words the age in both languages', () => {
    expect(backupAgeText(null, true)).toBe('لا توجد نسخة احتياطية لحد دلوقتي');
    expect(backupAgeText(0.3, false)).toBe('less than an hour ago');
    expect(backupAgeText(5, true)).toBe('من ٥ ساعات');
    expect(backupAgeText(2, true)).toBe('من ساعتين');
    expect(backupAgeText(72, false)).toBe('3 days ago');
  });
});

import { describe, expect, it } from 'vitest';
import { isRefusal, refusalCode } from '@/shared/api/refusal';

describe('the refusal code a screen branches on', () => {
  it('reads the code the error envelope carries, whatever the sentence says', () => {
    const refused = Object.assign(new Error('Nope, that is not your password.'), { code: 'invalid_credentials' });
    expect(refusalCode(refused)).toBe('invalid_credentials');
    expect(isRefusal(Object.assign(new Error('هذا الصنف غير موجود.'), { code: 'medicine_not_found' }), 'medicine_not_found')).toBe(true);
  });

  it('falls back to the code prefix the server writes in front of its detail', () => {
    expect(refusalCode(new Error("close_reason_required: you are closing someone else's drawer."))).toBe('close_reason_required');
    expect(refusalCode(new Error('Overlaps another slot: Monday 09:00-13:00.'))).toBe('');
    expect(refusalCode(undefined)).toBe('');
  });
});

import { describe, expect, it } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';

describe('useSubmitGuard', () => {
  it('ignores a second call while the first is still running, then allows a new one', async () => {
    const { result } = renderHook(() => useSubmitGuard());
    let release!: () => void;
    let runs = 0;
    const slow = () => new Promise<void>((r) => { runs++; release = r; });
    let p1: Promise<unknown>, p2: Promise<unknown>;
    act(() => { p1 = result.current(slow); p2 = result.current(slow); });
    expect(runs).toBe(1);
    expect(await p2!).toBeUndefined();
    release(); await p1!;
    act(() => { result.current(slow); });
    expect(runs).toBe(2);
  });

  it('releases the lock when the action throws', async () => {
    const { result } = renderHook(() => useSubmitGuard());
    await expect(result.current(async () => { throw new Error('x'); })).rejects.toThrow('x');
    let ran = false;
    await result.current(async () => { ran = true; });
    expect(ran).toBe(true);
  });
});

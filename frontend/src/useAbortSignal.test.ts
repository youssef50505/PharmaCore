import { describe, expect, it } from 'vitest';
import { renderHook } from '@testing-library/react';
import { useAbortSignal, useMountSignal } from './useAbortSignal';

describe('useAbortSignal', () => {
  it('a new load cancels the previous one, and unmount cancels the last', () => {
    const { result, unmount } = renderHook(() => useAbortSignal());
    const a = result.current();
    const b = result.current();
    expect(a.aborted).toBe(true);
    expect(b.aborted).toBe(false);
    unmount();
    expect(b.aborted).toBe(true);
  });
  it('mount signal is cancelled on unmount only', () => {
    const { result, unmount } = renderHook(() => useMountSignal());
    const s = result.current;
    expect(s.aborted).toBe(false);
    unmount();
    expect(s.aborted).toBe(true);
  });
});

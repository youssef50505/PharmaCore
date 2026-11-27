import React from 'react';
import { describe, expect, it } from 'vitest';
import { renderHook } from '@testing-library/react';
import { useAbortSignal, useMountSignal } from '@/shared/hooks/useAbortSignal';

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
    const s = result.current();
    expect(result.current()).toBe(s);
    expect(s.aborted).toBe(false);
    unmount();
    expect(s.aborted).toBe(true);
  });
  it('gives a live signal after a StrictMode style mount, cleanup, mount', () => {
    const seen: AbortSignal[] = [];
    const { result, unmount } = renderHook(() => {
      const getSignal = useMountSignal();
      React.useEffect(() => { seen.push(getSignal()); }, [getSignal]);
      return getSignal;
    }, { wrapper: React.StrictMode });
    expect(seen.length).toBeGreaterThanOrEqual(2);
    expect(seen[0].aborted).toBe(true);
    expect(seen[seen.length - 1].aborted).toBe(false);
    expect(result.current().aborted).toBe(false);
    unmount();
    expect(seen[seen.length - 1].aborted).toBe(true);
  });
});

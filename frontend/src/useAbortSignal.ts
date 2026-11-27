import { useCallback, useEffect, useRef } from 'react';

/** For a screen's load function: each call to `next()` cancels the previous request set and returns a fresh signal,
 *  and leaving the screen cancels the last one. A slow older answer then cannot overwrite a newer one.
 *  Pass the signal to apiRequest and ignore AbortError (`signal.aborted` tells you the answer is stale). */
export function useAbortSignal() {
  const ctl = useRef<AbortController | null>(null);
  useEffect(() => () => ctl.current?.abort(), []);
  return useCallback(() => {
    ctl.current?.abort();
    ctl.current = new AbortController();
    return ctl.current.signal;
  }, []);
}

/** One signal that is cancelled when the screen is left (for one-time lookups such as the staff list). */
export function useMountSignal() {
  const ref = useRef<AbortController | null>(null);
  if (!ref.current) ref.current = new AbortController();
  useEffect(() => {
    // React StrictMode runs effects twice in development: start a fresh controller on every mount
    if (ref.current!.signal.aborted) ref.current = new AbortController();
    return () => ref.current?.abort();
  }, []);
  return ref.current.signal;
}

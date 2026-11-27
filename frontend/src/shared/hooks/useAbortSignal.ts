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

/** For one-time lookups (staff list, settings): returns a getter for the screen's live signal, cancelled when the screen is left.
 *  Call `getSignal()` where the request is made, not at render: under React StrictMode the first effect run is cleaned up
 *  right away, so the getter starts a fresh controller whenever the current one is already aborted. */
export function useMountSignal() {
  const ref = useRef<AbortController | null>(null);
  useEffect(() => () => ref.current?.abort(), []);
  return useCallback(() => {
    if (!ref.current || ref.current.signal.aborted) ref.current = new AbortController();
    return ref.current.signal;
  }, []);
}

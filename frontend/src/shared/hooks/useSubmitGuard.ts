import { useCallback, useRef } from 'react';

/** Stops a double click or a double Enter from sending the same write twice.
 *  While the first action is running, further calls do nothing; the lock is released when it settles. */
export function useSubmitGuard() {
  const busy = useRef(false);
  return useCallback(async <T,>(action: () => Promise<T>): Promise<T | undefined> => {
    if (busy.current) return undefined;
    busy.current = true;
    try {
      return await action();
    } finally {
      busy.current = false;
    }
  }, []);
}

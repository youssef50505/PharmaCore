import { useEffect, useState } from 'react';

/** True while the browser reports a network connection. Starts from navigator.onLine and follows the online/offline events. */
export function useOnline(): boolean {
  const [online, setOnline] = useState<boolean>(() => (typeof navigator === 'undefined' ? true : navigator.onLine !== false));
  useEffect(() => {
    const on = () => setOnline(true);
    const off = () => setOnline(false);
    window.addEventListener('online', on);
    window.addEventListener('offline', off);
    // the state may have changed between the first render and this effect
    setOnline(navigator.onLine !== false);
    return () => {
      window.removeEventListener('online', on);
      window.removeEventListener('offline', off);
    };
  }, []);
  return online;
}

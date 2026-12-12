import { useEffect, useState } from 'react';

/**
 * The desktop shell's own view of the LAN server, as it serves it at `/_pharmacore/server-state`.
 *
 * Why the page needs it: `navigator.onLine` answers a different question. It says whether this PC has *internet*, and
 * a pharmacy terminal usually does - while the server PC next to it is off. It also says "offline" on a terminal with
 * no internet whose server is perfectly reachable, which is the ordinary LAN setup with no uplink at all. Either way
 * the cashier is told the wrong thing about the machine the sale has to reach.
 *
 * `null` means "no shell answered": a browser, the web demo, or a page whose fetch failed. The caller then has only
 * the browser's own signal and must say so in its own words.
 */
export interface ServerStateSnapshot {
  state: string;
  detail: string;
  /** The shell's cashier-facing sentence for the current state, Arabic and English. Empty when it has none to give. */
  noteAr: string;
  noteEn: string;
  serverVersion: string | null;
  clientVersion: string;
}

export const SERVER_STATE_PATH = '/_pharmacore/server-state';
const POLL_MS = 30_000;

export function useServerState(): ServerStateSnapshot | null {
  const [snap, setSnap] = useState<ServerStateSnapshot | null>(null);

  useEffect(() => {
    let alive = true;
    const read = async () => {
      try {
        const res = await fetch(SERVER_STATE_PATH, { headers: { Accept: 'application/json' } });
        if (!res.ok) return;
        const body: unknown = await res.json();
        // anything that is not the shell's snapshot (an SPA fallback page, a list, a proxy error) is not an answer
        if (!body || typeof body !== 'object' || Array.isArray(body)) return;
        const b = body as Record<string, unknown>;
        if (typeof b.state !== 'string') return;
        if (!alive) return;
        setSnap({
          state: b.state,
          detail: typeof b.detail === 'string' ? b.detail.trim() : '',
          noteAr: typeof b.noteAr === 'string' ? b.noteAr.trim() : '',
          noteEn: typeof b.noteEn === 'string' ? b.noteEn.trim() : '',
          serverVersion: typeof b.serverVersion === 'string' ? b.serverVersion : null,
          clientVersion: typeof b.clientVersion === 'string' ? b.clientVersion : '',
        });
      } catch {
        // no shell (a browser), or the page is unloading: nothing to say
      }
    };
    void read();
    const timer = window.setInterval(read, POLL_MS);
    // the browser telling us the link came back is the moment worth re-reading at, not 30 seconds later
    const onOnline = () => void read();
    window.addEventListener('online', onOnline);
    return () => {
      alive = false;
      window.clearInterval(timer);
      window.removeEventListener('online', onOnline);
    };
  }, []);

  return snap;
}

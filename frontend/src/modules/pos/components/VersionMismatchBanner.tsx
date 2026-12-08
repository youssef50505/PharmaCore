import { useEffect, useState } from 'react';

/**
 * The line a terminal shows while its build and the server's are on different `major.minor` versions.
 *
 * The shell already refuses the till's writes at the loopback proxy (desktop/src/server/loopback.ts). This banner
 * is the other half of that decision: the cashier learns before serving ten customers, not at the first save.
 *
 * The sentence is the shell's own, read from the snapshot it serves at `/_pharmacore/server-state` - never written
 * again here. Two copies of a message drift, and the one on the screen would be the wrong one.
 *
 * In a browser (no desktop shell) the endpoint answers nothing, the fetch fails, and this renders nothing at all.
 */
const STATE_PATH = '/_pharmacore/server-state';
const POLL_MS = 30_000;

export function VersionMismatchBanner() {
  const [detail, setDetail] = useState('');

  useEffect(() => {
    let alive = true;
    const read = async () => {
      try {
        const res = await fetch(STATE_PATH, { headers: { Accept: 'application/json' } });
        if (!res.ok) return;
        const snap = (await res.json()) as { state?: string; detail?: string };
        if (!alive) return;
        const message = snap?.state === 'version_mismatch' && typeof snap.detail === 'string' ? snap.detail.trim() : '';
        setDetail(message);
      } catch {
        // not a desktop terminal: nothing to say
      }
    };
    void read();
    const timer = window.setInterval(read, POLL_MS);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, []);

  if (!detail) return null;
  return (
    <div
      role="alert"
      data-testid="pos-version-banner"
      className="rounded-xl border border-amber-300 bg-amber-50 px-4 py-2 text-xs font-bold text-amber-900"
    >
      {detail}
    </div>
  );
}

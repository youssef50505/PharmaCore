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
  const [state, setState] = useState('');
  const [detail, setDetail] = useState('');
  const [noteAr, setNoteAr] = useState('');
  const [noteEn, setNoteEn] = useState('');

  useEffect(() => {
    let alive = true;
    const read = async () => {
      try {
        const res = await fetch(STATE_PATH, { headers: { Accept: 'application/json' } });
        if (!res.ok) return;
        const snap = (await res.json()) as { state?: string; detail?: string; noteAr?: string; noteEn?: string };
        if (!alive) return;
        const next = typeof snap?.state === 'string' ? snap.state : '';
        setState(next);
        setDetail(next === 'version_mismatch' && typeof snap.detail === 'string' ? snap.detail.trim() : '');
        // the quiet line: selling is allowed, and the pair of numbers still goes on the screen
        setNoteAr(next === 'version_note' && typeof snap.noteAr === 'string' ? snap.noteAr.trim() : '');
        setNoteEn(next === 'version_note' && typeof snap.noteEn === 'string' ? snap.noteEn.trim() : '');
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

  // A patch gap, or a server that declares no version: nothing is blocked, so this is a line and not a block. It
  // sits in the page's own column above the tabs, never floating over the scan field - the refusal block already
  // taught that lesson, sitting on top of the only box it asked the cashier to use.
  if (noteAr) {
    return (
      <div
        role="status"
        data-testid="pos-version-banner"
        data-kind="version_note"
        className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5"
      >
        <div className="text-xs font-bold text-slate-700">{noteAr}</div>
        {noteEn && <div className="text-[10px] text-slate-500" dir="ltr">{noteEn}</div>}
      </div>
    );
  }
  if (!detail) return null;
  return (
    <div
      role="alert"
      data-testid="pos-version-banner"
      data-kind="version_mismatch"
      className="rounded-xl border border-amber-300 bg-amber-50 px-4 py-2 text-xs font-bold text-amber-900"
    >
      {detail}
    </div>
  );
}

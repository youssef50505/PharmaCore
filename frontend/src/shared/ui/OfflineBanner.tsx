import React from 'react';
import { WifiOff } from 'lucide-react';
import { useApp } from '@/shared/state/AppContext';
import { useOnline } from '@/shared/hooks/useOnline';
import { useServerState } from '@/shared/hooks/useServerState';

/** What a terminal shows when the shell did not send its own sentence (an older shell, or a state it has no text for). */
const FALLBACK = {
  offline: {
    ar: 'السيرفر مش متاح دلوقتي. مفيش بيع ولا مرتجع لحد ما يرجع — السلة اللي على الشاشة محفوظة.',
    en: 'The server is unreachable. No sale or return can be recorded until it is back; the cart on this screen is kept.',
  },
  degraded: {
    ar: 'السيرفر شغال بس قاعدة بياناته مش متاحة. مفيش بيع ولا مرتجع لحد ما ترجع.',
    en: 'The server is up but its database is not answering. No sale or return can be recorded until it is back.',
  },
};

/**
 * Shown while the server cannot record what the cashier is doing.
 *
 * Which signal decides:
 *  - On a LAN terminal the desktop shell answers at `/_pharmacore/server-state`, and it knows the truth about the
 *    machine the sale has to reach: the server is down, or up with its database gone. `navigator.onLine` cannot answer
 *    that question - a terminal with internet and a dead server reports "online", and a terminal with no internet and
 *    a healthy server reports "offline" - so when the shell answers, the shell decides and its own sentence is shown.
 *  - In a browser (the web demo) there is no shell, so the browser's own network flag is all there is, and the
 *    sentence says only what that flag can support.
 *
 * The old behaviour had one signal for both: the banner appeared and disappeared with the PC's internet, so a
 * pharmacy whose server had died saw nothing at all, and a pharmacy with no uplink was told its sale might not be
 * saved while everything worked. Both teach a cashier to ignore the banner that is supposed to stop them.
 */
export const OfflineBanner: React.FC = () => {
  const { lang } = useApp();
  const online = useOnline();
  const shell = useServerState();
  const ar = lang === 'ar';

  if (shell) {
    const down = shell.state === 'offline' || shell.state === 'degraded';
    if (!down) return null;
    const key = shell.state === 'offline' ? 'offline' : 'degraded';
    const text = (ar ? shell.noteAr : shell.noteEn) || (ar ? FALLBACK[key].ar : FALLBACK[key].en);
    return (
      <div
        role="alert"
        aria-live="polite"
        data-testid="offline-banner"
        data-source="shell"
        data-server-state={shell.state}
        className="mb-4 flex items-center gap-2 rounded-xl border border-amber-300 bg-amber-50 px-3 py-2 text-xs font-bold text-amber-900"
      >
        <WifiOff className="h-4 w-4 shrink-0" aria-hidden="true" />
        <span>{text}</span>
      </div>
    );
  }

  if (online) return null;
  return (
    <div role="status" aria-live="polite" data-testid="offline-banner" data-source="browser" className="mb-4 flex items-center gap-2 rounded-xl border border-amber-300 bg-amber-50 px-3 py-2 text-xs font-bold text-amber-900">
      <WifiOff className="h-4 w-4 shrink-0" aria-hidden="true" />
      <span>
        {ar
          ? 'لا يوجد اتصال بالشبكة. اللي هتعمله دلوقتي ممكن ما يتسجلش، اتأكد قبل ما تكمل.'
          : 'No network connection. What you do now may not be saved, check before you continue.'}
      </span>
    </div>
  );
};

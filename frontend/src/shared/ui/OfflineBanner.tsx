import React from 'react';
import { WifiOff } from 'lucide-react';
import { useApp } from '@/shared/state/AppContext';
import { useOnline } from '@/shared/hooks/useOnline';

/**
 * Shown while there is no network. On a pharmacy PC the engine runs on this machine, so the app often still works;
 * on a LAN terminal or the web demo the server is out of reach. Either way the cashier should know that a sale
 * saved now may not go through, instead of discovering it from a failed request.
 */
export const OfflineBanner: React.FC = () => {
  const { lang } = useApp();
  const online = useOnline();
  if (online) return null;
  const ar = lang === 'ar';
  return (
    <div role="status" aria-live="polite" data-testid="offline-banner" className="mb-4 flex items-center gap-2 rounded-xl border border-amber-300 bg-amber-50 px-3 py-2 text-xs font-bold text-amber-900">
      <WifiOff className="h-4 w-4 shrink-0" aria-hidden="true" />
      <span>
        {ar
          ? 'لا يوجد اتصال بالشبكة. اللي هتعمله دلوقتي ممكن ما يتسجلش، اتأكد قبل ما تكمل.'
          : 'No network connection. What you do now may not be saved, check before you continue.'}
      </span>
    </div>
  );
};

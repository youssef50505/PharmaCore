import React, { useCallback, useEffect, useState } from 'react';
import { checkServerVersion, markGateChecking, settleGate, versionBlockText, VersionVerdict } from '@/shared/api/serverVersion';

/**
 * Nothing in the app renders until the server's build has been checked against this one.
 *
 * A terminal that starts working and only then meets a 422 on the first sale leaves the shop standing still with no
 * explanation. The check is one open GET, so it costs nothing to do first, and a failure replaces the app with the
 * reason instead of a broken till.
 */
export const ServerVersionGate: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [verdict, setVerdict] = useState<VersionVerdict | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let alive = true;
    markGateChecking();
    setVerdict(null);
    checkServerVersion().then((v) => {
      if (!alive) return;
      settleGate(v);
      setVerdict(v);
    });
    return () => {
      alive = false;
    };
  }, [attempt]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);

  if (!verdict) {
    return (
      <div className="min-h-screen flex flex-col items-center justify-center gap-4 bg-slate-50" data-testid="version-check">
        <div className="w-8 h-8 border-4 border-teal-700 border-t-transparent rounded-full animate-spin" />
        <p className="text-sm text-slate-600">بنتأكد من إصدار السيرفر قبل ما نبدأ…</p>
      </div>
    );
  }

  if (verdict.state !== 'ok') {
    const text = versionBlockText(verdict);
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50 p-4" dir="rtl">
        <div className="max-w-lg w-full bg-white border border-rose-300 rounded-2xl p-6 space-y-4" role="alert" data-testid="version-blocked">
          <h1 className="text-lg font-bold text-rose-800">
            {verdict.state === 'unreachable' ? 'مش قادر أوصل للسيرفر' : 'إصدار السيرفر مختلف عن البرنامج'}
          </h1>
          <p className="text-sm text-slate-700 leading-6">{text.ar}</p>
          <p className="text-xs text-slate-500 leading-5" dir="ltr">{text.en}</p>
          <div className="text-xs text-slate-600 space-y-1" data-testid="version-numbers">
            <div>إصدار البرنامج على الجهاز: <span className="font-mono font-bold" data-testid="client-version">{verdict.client}</span></div>
            <div>إصدار السيرفر: <span className="font-mono font-bold" data-testid="server-version">{verdict.server ?? 'مش بيقول إصداره'}</span></div>
          </div>
          <button type="button" onClick={retry} className="px-4 py-2 rounded-xl bg-teal-700 text-white text-sm font-bold">
            جرّب تاني
          </button>
        </div>
      </div>
    );
  }

  return <>{children}</>;
};

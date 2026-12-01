import React from 'react';
import { AlertTriangle, ArrowUpCircle, CheckCircle2, Download, RefreshCw, RotateCcw } from 'lucide-react';
import type { DesktopUpdateState, UpdateErrorCode } from '@/shared/lib/desktop';

export interface DesktopUpdateCardProps {
  state: DesktopUpdateState;
  lang: 'ar' | 'en';
  /** A check is in flight (the header button spins too). */
  busy: boolean;
  /** False on a desktop build that only reports the release page (no in-app download). */
  canInstall: boolean;
  releaseUrl?: string;
  onCheck: () => void;
  onDownload: () => void;
  onInstall: () => void;
}

/** Friendly localized line for a failed update check; the raw error stays visible as small detail. */
export function updateErrorText(code: UpdateErrorCode | undefined, lang: 'ar' | 'en'): string {
  const ar = lang === 'ar';
  switch (code) {
    case 'dev-mode':
      return ar ? 'التحديثات متاحة من التطبيق المثبَّت فقط.' : 'Updates are available from the installed app only.';
    case 'offline':
      return ar
        ? 'لا يوجد اتصال بالإنترنت. تأكد من الاتصال ثم أعد المحاولة.'
        : 'No internet connection. Check the connection and try again.';
    case 'feed':
      return ar
        ? 'تعذر الوصول إلى خادم التحديثات. حاول مرة أخرى بعد قليل.'
        : 'The update server could not be reached. Try again in a while.';
    default:
      return ar ? 'تعذر التحقق من التحديثات.' : 'The update check failed.';
  }
}

/**
 * The update card in the desktop panel: current version, a check, download with progress, and a
 * restart the user starts themselves. A till must never restart mid-sale, so nothing here runs by
 * itself. Release notes are shown as plain text in whatever language the release was written in.
 */
export const DesktopUpdateCard: React.FC<DesktopUpdateCardProps> = ({
  state,
  lang,
  busy,
  canInstall,
  releaseUrl,
  onCheck,
  onDownload,
  onInstall,
}) => {
  const ar = lang === 'ar';
  const L = (a: string, e: string) => (ar ? a : e);
  const percent = Math.max(0, Math.min(100, state.percent ?? 0));

  const shell =
    state.state === 'error'
      ? 'bg-rose-50 border-rose-200 text-rose-700'
      : state.state === 'available' || state.state === 'downloading' || state.state === 'downloaded'
        ? 'bg-teal-50 border-teal-200 text-teal-800'
        : 'bg-emerald-50 border-emerald-200 text-emerald-700';

  const button =
    'inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border font-bold cursor-pointer disabled:opacity-60 disabled:cursor-default';

  return (
    <div data-testid="desktop-update-result" role="status" className={`p-3 rounded-xl border text-xs space-y-2 ${shell}`}>
      {state.state === 'error' && (
        <div className="flex items-start gap-1.5 font-bold">
          <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
          <span className="flex-1">
            {updateErrorText(state.errorCode, lang)}
            {state.error && (
              <span dir="ltr" className="block mt-1 text-[11px] font-mono font-normal opacity-80 break-all">
                {state.error}
              </span>
            )}
          </span>
          <button type="button" onClick={onCheck} className={`${button} border-rose-300 bg-white/70 hover:bg-white`}>
            <RefreshCw className="w-3.5 h-3.5" />
            {L('إعادة المحاولة', 'Try again')}
          </button>
        </div>
      )}

      {(state.state === 'idle' || state.state === 'checking') && (
        <div className="flex items-center gap-1.5 font-bold">
          <ArrowUpCircle className={`w-4 h-4 shrink-0 ${state.state === 'checking' || busy ? 'animate-spin' : ''}`} />
          <span>
            {state.state === 'checking' || busy
              ? L('جاري التحقق من التحديثات...', 'Checking for updates...')
              : L(`الإصدار الحالي v${state.currentVersion}`, `Current version v${state.currentVersion}`)}
          </span>
        </div>
      )}

      {state.state === 'none' && (
        <div className="flex items-center gap-1.5 font-bold">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span className="flex-1">
            {L(`أنت تعمل على أحدث إصدار (v${state.currentVersion})`, `You are on the latest version (v${state.currentVersion})`)}
          </span>
          <button type="button" onClick={onCheck} className={`${button} border-emerald-300 bg-white/70 hover:bg-white`}>
            <RefreshCw className="w-3.5 h-3.5" />
            {L('فحص مرة أخرى', 'Check again')}
          </button>
        </div>
      )}

      {state.state === 'available' && (
        <>
          <div className="font-bold">
            {L(
              `يتوفر تحديث جديد v${state.version} (الحالي v${state.currentVersion})`,
              `Update v${state.version} available (current v${state.currentVersion})`,
            )}
          </div>
          {state.notes && (
            <div dir="auto" className="whitespace-pre-line text-[11px] leading-relaxed opacity-90 max-h-40 overflow-y-auto">
              {state.notes}
            </div>
          )}
          {canInstall ? (
            <button type="button" onClick={onDownload} className={`${button} border-teal-300 bg-white hover:bg-teal-100 text-teal-900`}>
              <Download className="w-3.5 h-3.5" />
              {L('تنزيل التحديث', 'Download update')}
            </button>
          ) : (
            releaseUrl && (
              <a href={releaseUrl} target="_blank" rel="noreferrer" className="inline-block underline font-bold">
                {L('فتح صفحة التحديث', 'Open Release Page')}
              </a>
            )
          )}
        </>
      )}

      {state.state === 'downloading' && (
        <>
          <div className="flex items-center justify-between gap-2 font-bold">
            <span>{L(`جاري تنزيل v${state.version}...`, `Downloading v${state.version}...`)}</span>
            <span dir="ltr">{percent}%</span>
          </div>
          <div
            className="h-2 rounded-full bg-white/70 overflow-hidden"
            role="progressbar"
            aria-valuenow={percent}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label={L('تقدم التنزيل', 'Download progress')}
          >
            <div className="h-full bg-teal-600 transition-all" style={{ width: `${percent}%` }} />
          </div>
          <div className="text-[11px] opacity-90">
            {L('التطبيق شغال عادي. مش هيتقفل غير لما تختار إعادة التشغيل.', 'The app keeps working. Nothing restarts until you choose to.')}
          </div>
        </>
      )}

      {state.state === 'downloaded' && (
        <>
          <div className="font-bold">
            {L(
              `التحديث v${state.version} جاهز للتثبيت`,
              `Update v${state.version} is ready to install`,
            )}
          </div>
          <div className="text-[11px] opacity-90">
            {L(
              'التطبيق هيتقفل، التحديث هيتثبت، وبعدها يفتح تاني. خد نسخة احتياطية قبل ما تكمل لو في فواتير مفتوحة.',
              'The app will close, install the update, then reopen. Finish or hold any open invoice first.',
            )}
          </div>
          <button type="button" onClick={onInstall} className={`${button} border-teal-700 bg-teal-700 hover:bg-teal-800 text-white`}>
            <RotateCcw className="w-3.5 h-3.5" />
            {L('إعادة التشغيل والتحديث', 'Restart and update')}
          </button>
        </>
      )}
    </div>
  );
};

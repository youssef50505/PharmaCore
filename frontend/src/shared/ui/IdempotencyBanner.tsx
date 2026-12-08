import React from 'react';
import { AlertTriangle, FileSearch } from 'lucide-react';
import { useApp } from '@/shared/state/AppContext';

/**
 * The banner for an idempotent money request whose outcome is not settled. It is not a toast: the state stays on
 * screen until it is resolved, right beside the submit button, because the next thing the person does is press that
 * button - and in two of these three states pressing it is the wrong move.
 *
 *   'in-progress'  the first request is still running: the submit button stays disabled for the few seconds it takes;
 *   'recorded'     the key belongs to a request that already went through: sending again needs a deliberate yes;
 *   'unknown'      nobody knows whether it ran: the move is to open the document, and sending again needs a yes.
 *
 * The sentence is the server's own `detail_ar`, shown verbatim: one text per state, owned by the server.
 */
export type IdempotencyRefusalKind = 'in-progress' | 'recorded' | 'unknown';

export interface IdempotencyBannerProps {
  kind: IdempotencyRefusalKind;
  /** The server's own Arabic sentence. */
  message: string;
  /** Where "review" goes: the retry_path the server sent, or the day's sales list on the till. */
  reviewLabel?: string;
  onReview?: () => void;
  /** 409 only: the first call is running, so the button waits. */
  disableSubmit?: boolean;
}

const TONE: Record<IdempotencyRefusalKind, string> = {
  'in-progress': 'border-sky-300 bg-sky-50 text-sky-900',
  recorded: 'border-amber-300 bg-amber-50 text-amber-900',
  unknown: 'border-rose-300 bg-rose-50 text-rose-900',
};

export const IdempotencyBanner: React.FC<IdempotencyBannerProps> = ({ kind, message, reviewLabel, onReview, disableSubmit }) => {
  const { lang } = useApp();
  const ar = lang === 'ar';
  return (
    <div
      role="alert"
      aria-live="assertive"
      data-testid="idempotency-banner"
      data-kind={kind}
      data-disable-submit={disableSubmit ? 'true' : 'false'}
      className={`mb-3 flex flex-wrap items-center gap-2 rounded-xl border px-3 py-2 text-xs font-bold ${TONE[kind]}`}
    >
      <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
      <span className="flex-1 min-w-[12rem]">{message}</span>
      {onReview && (
        <button type="button" onClick={onReview} className="inline-flex items-center gap-1 rounded-lg border border-current px-2 py-1">
          <FileSearch className="h-3.5 w-3.5" aria-hidden="true" />
          {reviewLabel || (ar ? 'راجع المستند' : 'Review the document')}
        </button>
      )}
    </div>
  );
};

/** The one sentence before a deliberate resend, in both languages. */
export function resendConfirmation(ar: boolean): string {
  return ar
    ? 'المحاولة الأولى ممكن تكون اتسجلت. متأكد إنك عايز تبعت تاني؟'
    : 'The first attempt may already be recorded. Are you sure you want to send it again?';
}

/**
 * The state an apiRequest error carries, or null when the refusal is an ordinary one.
 *
 * No review path is taken from the error: the server's `retry_path` (sent only with the 499 answer) is an API path,
 * not a screen, so pressing a button that opened it would land the pharmacist nowhere. A screen that has a real place
 * to send them passes `onReview` itself - the till sends them to the day's list, which is a page that exists.
 */
export function refusalOf(err: unknown): { kind: IdempotencyRefusalKind; message: string } | null {
  const e = err as { code?: string; message?: string; retry?: string; recorded?: boolean; retryPath?: string } | null;
  if (!e?.code) return null;
  if (e.code === 'idempotency_request_in_progress') return { kind: 'in-progress', message: String(e.message || '') };
  if (e.code === 'idempotency_key_reused') return { kind: 'recorded', message: String(e.message || '') };
  if (e.code === 'idempotency_outcome_unknown') return { kind: 'unknown', message: String(e.message || '') };
  return null;
}

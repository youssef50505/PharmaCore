import type { ReactNode } from 'react';
import { useApp } from '@/shared/state/AppContext';

/**
 * The three ways a screen can have nothing to show, said differently on purpose.
 *
 * They used to be one blob: a bare centred sentence, sometimes "مفيش …" and sometimes "لا توجد …", the same grey for a
 * shop with no orders today and for a page the person may not open. A cashier reading "مفيش" cannot tell "all clear"
 * from "something is wrong", so the kind decides the words, the colour and the role:
 *
 *  - `no-data`       nothing exists yet. Calm, with the one action that would create something.
 *  - `no-permission` this role may not see it. Says who to ask, never suggests the data is missing.
 *  - `load-failed`   the read failed. Red, and always carries the retry.
 */
export type EmptyStateKind = 'no-data' | 'no-permission' | 'load-failed';

export type EmptyStateProps = {
  kind?: EmptyStateKind;
  /** What there is none of, in the screen's own words ("لا توجد طلبات توصيل مفتوحة"). */
  title: string;
  /** One line under the title: why it is empty, or what to do. */
  hint?: string;
  /** The action that would fill the screen (a button or a link). */
  action?: ReactNode;
  icon?: ReactNode;
  className?: string;
  'data-testid'?: string;
};

const TONE: Record<EmptyStateKind, { wrap: string; chip: string; title: string; hint: string }> = {
  'no-data': {
    wrap: 'bg-white border-slate-200',
    chip: 'bg-slate-50 text-slate-400',
    title: 'text-slate-700',
    hint: 'text-slate-500',
  },
  'no-permission': {
    wrap: 'bg-amber-50 border-amber-200',
    chip: 'bg-amber-100 text-amber-700',
    title: 'text-amber-900',
    hint: 'text-amber-800',
  },
  'load-failed': {
    wrap: 'bg-rose-50 border-rose-200',
    chip: 'bg-rose-100 text-rose-700',
    title: 'text-rose-900',
    hint: 'text-rose-800',
  },
};

const FALLBACK_ICON: Record<EmptyStateKind, string> = {
  'no-data': 'M4 7h16M4 12h16M4 17h10',
  'no-permission': 'M12 3l8 4v6c0 5-3.5 7.5-8 8-4.5-.5-8-3-8-8V7z',
  'load-failed': 'M12 8v5m0 3h.01M10.3 4.3L2.6 18a1.6 1.6 0 001.4 2.4h16a1.6 1.6 0 001.4-2.4L13.7 4.3a1.6 1.6 0 00-2.8 0z',
};

export function EmptyState({ kind = 'no-data', title, hint, action, icon, className = '', ...rest }: EmptyStateProps) {
  const { lang } = useApp();
  const tone = TONE[kind];
  return (
    <div
      role={kind === 'load-failed' ? 'alert' : 'status'}
      data-testid={rest['data-testid']}
      className={`rounded-2xl border p-6 text-center flex flex-col items-center gap-2 ${tone.wrap} ${className}`}
    >
      <span className={`inline-flex items-center justify-center w-11 h-11 rounded-2xl ${tone.chip}`} aria-hidden="true">
        {icon ?? (
          <svg viewBox="0 0 24 24" className="w-5 h-5" fill="none" stroke="currentColor" strokeWidth="1.8">
            <path d={FALLBACK_ICON[kind]} strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        )}
      </span>
      <div className={`font-bold text-sm ${tone.title}`}>{title}</div>
      {hint && <div className={`text-xs max-w-md ${tone.hint}`}>{hint}</div>}
      {kind === 'no-permission' && !hint && (
        <div className={`text-xs max-w-md ${tone.hint}`}>
          {lang === 'ar' ? 'لو محتاج الصفحة دي، كلّم المدير.' : 'If you need this page, ask the owner.'}
        </div>
      )}
      {action && <div className="mt-1">{action}</div>}
    </div>
  );
}

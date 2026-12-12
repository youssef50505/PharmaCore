import React from 'react';
import { AlertTriangle } from 'lucide-react';
import { useApp } from '@/shared/state/AppContext';
import { formatEGP, formatNum } from '@/shared/i18n/i18n';

/**
 * One question, and only one: did the sale that just failed go through?
 *
 * When a sale's answer never arrives the till cannot know whether the server recorded it - the request may have been
 * saved before the link dropped. The one move that turns that into two invoices is editing the cart and sending
 * again: a changed basket is a new Idempotency-Key, so the server sees a second sale. That is why the register is
 * frozen while this is up, and why the cashier is asked the only thing they can actually answer, with the figures
 * they need to answer it - the total, the line count and the time, to find the invoice in the day's list.
 *
 * "It went through" opens a fresh invoice. "It did not" re-sends the exact same request with the exact same key, so
 * the server either records it (it never landed) or replays the invoice it already has (it did). One sale either way.
 */
export function UnconfirmedSaleBanner({ total, lines, at, busy, onLanded, onNotRecorded }: {
  total: number;
  lines: number;
  at: number;
  busy?: boolean;
  onLanded: () => void;
  onNotRecorded: () => void;
}) {
  const { lang } = useApp();
  const ar = lang === 'ar';
  const when = new Date(at);
  const time = `${String(when.getHours()).padStart(2, '0')}:${String(when.getMinutes()).padStart(2, '0')}`;
  const figures = ar
    ? `فاتورة بإجمالي ${formatEGP(total, lang)} الساعة ${time} (${formatNum(lines, lang)} صنف)`
    : `An invoice of ${formatEGP(total, lang)} at ${time} (${formatNum(lines, lang)} lines)`;

  return (
    <div
      role="alert"
      aria-live="assertive"
      data-testid="pos-unconfirmed-sale"
      className="rounded-xl border border-rose-300 bg-rose-50 px-4 py-2.5 text-xs text-rose-900"
    >
      <div className="flex items-start gap-2 font-bold">
        <AlertTriangle className="w-4 h-4 text-rose-600 shrink-0 mt-0.5" aria-hidden="true" />
        <span>
          {ar
            ? 'البيعة دي ممكن تكون اتسجلت. السلة مقفولة لحد ما نعرف — كده مش ممكن تتسجل مرتين.'
            : 'This sale may already be recorded. The cart is frozen until we know, so it cannot be recorded twice.'}
        </span>
      </div>
      <div className="mt-1 ms-6 opacity-90" data-testid="pos-unconfirmed-figures">{figures}</div>
      <div className="mt-1 ms-6 opacity-90">
        {ar
          ? 'بص في سجل الفواتير: لو الفاتورة موجودة دوس «اتسجلت»، ولو مش موجودة دوس «ما اتسجلتش» وهنبعت نفس الطلب تاني بنفس المفتاح.'
          : 'Check the sales history: if the invoice is there press "It went through", if it is not press "It did not" and the same request goes again under the same key.'}
      </div>
      <div className="mt-2 ms-6 flex flex-wrap items-center gap-2">
        <button
          type="button"
          data-testid="unconfirmed-landed"
          onClick={onLanded}
          className="px-3 py-1.5 rounded-lg bg-slate-700 hover:bg-slate-800 text-white font-bold cursor-pointer"
        >
          {ar ? 'اتسجلت — افتح فاتورة جديدة' : 'It went through — open a new invoice'}
        </button>
        <button
          type="button"
          data-testid="unconfirmed-not-recorded"
          onClick={onNotRecorded}
          disabled={busy}
          className="px-3 py-1.5 rounded-lg bg-teal-700 hover:bg-teal-800 text-white font-bold cursor-pointer disabled:opacity-60"
        >
          {busy
            ? (ar ? 'بتبعت…' : 'Sending…')
            : (ar ? 'ما اتسجلتش — ابعت تاني' : 'It did not — send it again')}
        </button>
      </div>
    </div>
  );
}

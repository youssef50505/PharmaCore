import { useEffect, useRef, useState } from 'react';
import { useApp } from '@/shared/state/AppContext';

/**
 * The one date field for the whole app.
 *
 * A native `<input type="date">` prints the date the way the *browser* is configured, not the way the product is:
 * in Arabic the register showed "12/12/2026" next to screens printing "١٢/١٢/٢٠٢٦", and the filter rows offered
 * "mm/dd/yyyy" in English. Someone reading two screens in a row can take the month for the day, so this is a text
 * box that speaks one format everywhere: يوم/شهر/سنة, Arabic-Indic digits in Arabic.
 *
 * The cashier types faster than they click, so the keyboard path is the field itself; the calendar button beside it
 * opens the browser's own picker, which is the only part that still looks native.
 *
 * What leaves this component is always an ISO `YYYY-MM-DD` (or `''`), so nothing downstream changes. Typed text that
 * is not a real calendar day is refused with a message and never silently turned into another date.
 */
const ARABIC_DIGITS = '٠١٢٣٤٥٦٧٨٩';
const PERSIAN_DIGITS = '۰۱۲۳۴۵۶۷۸۹';

/** Latin, Arabic-Indic and Persian digits all, because a keyboard set to any of them is what the shop has. */
const toLatinDigits = (s: string) =>
  s.replace(/[٠-٩]/g, (d) => String(ARABIC_DIGITS.indexOf(d))).replace(/[۰-۹]/g, (d) => String(PERSIAN_DIGITS.indexOf(d)));

const pad2 = (n: number) => String(n).padStart(2, '0');

/** True once the typed text can only mean one day: day/month/four-digit-year, or an ISO day pasted in. */
const isWholeDay = (raw: string) => {
  const t = toLatinDigits((raw || '').trim());
  return /^\d{1,2}[/.-]\d{1,2}[/.-]\d{4}$/.test(t) || /^\d{4}-\d{2}-\d{2}$/.test(t);
};

/** ISO day -> the text the field holds ("2026-11-12" -> "١٢/١١/٢٠٢٦"). Empty stays empty. */
export function isoToFieldText(iso: string | null | undefined, lang: 'ar' | 'en'): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || '');
  if (!m) return '';
  const text = `${pad2(Number(m[3]))}/${pad2(Number(m[2]))}/${Number(m[1])}`;
  return lang === 'ar' ? text.replace(/\d/g, (d) => ARABIC_DIGITS[Number(d)]) : text;
}

/** Typed text -> ISO day, or null when it is not a real calendar day. An empty box is "". */
export function fieldTextToIso(raw: string): string | null {
  const typed = toLatinDigits((raw || '').trim());
  // A value copied in as an ISO day (an import, a test, a paste from a report) is that day, not a misread one.
  const iso = /^(\d{4})-(\d{2})-(\d{2})$/.exec(typed);
  if (iso) {
    const y = Number(iso[1]), mo = Number(iso[2]), d = Number(iso[3]);
    const probe = new Date(y, mo - 1, d);
    return probe.getFullYear() === y && probe.getMonth() === mo - 1 && probe.getDate() === d ? typed : null;
  }
  const t = typed.replace(/[\s.]/g, '/').replace(/-/g, '/');
  if (!t) return '';
  const m = /^(\d{1,2})\/(\d{1,2})\/(\d{2}|\d{4})$/.exec(t);
  if (!m) return null;
  const day = Number(m[1]);
  const month = Number(m[2]);
  const year = m[3].length === 2 ? 2000 + Number(m[3]) : Number(m[3]);
  if (year < 1900 || year > 2199 || month < 1 || month > 12 || day < 1 || day > 31) return null;
  const probe = new Date(year, month - 1, day);
  // 31/02 and 30/02 roll over into March on their own; a day the calendar does not have is refused, not moved.
  if (probe.getFullYear() !== year || probe.getMonth() !== month - 1 || probe.getDate() !== day) return null;
  return `${year}-${pad2(month)}-${pad2(day)}`;
}

export type DateFieldProps = {
  value: string;
  onChange: (iso: string) => void;
  id?: string;
  /** Accessible name; pass the same words as the visible label. */
  ariaLabel?: string;
  /** The date the picker starts from / may not go before (ISO). */
  min?: string;
  max?: string;
  required?: boolean;
  /** The Arabic sentence the browser shows when a required date is empty (keeps the old onInvalid wording). */
  requiredMessage?: string;
  disabled?: boolean;
  className?: string;
  /** For a grid or flex parent: the span/size belongs to the wrapper, not the box inside it. */
  wrapperClassName?: string;
  'data-testid'?: string;
};

export function DateField({
  value, onChange, id, ariaLabel, min, max, required, requiredMessage, disabled, className = '', wrapperClassName = '', ...rest
}: DateFieldProps) {
  const { lang } = useApp();
  const [text, setText] = useState(() => isoToFieldText(value, lang));
  const [invalid, setInvalid] = useState(false);
  const pickerRef = useRef<HTMLInputElement>(null);
  const testId = rest['data-testid'];
  const fullWidth = /(^|\s)w-full(\s|$)/.test(className);

  // The parent is the source of truth: when it hands down another day (a quick range, a reset, a saved record),
  // the box follows it.
  useEffect(() => {
    setText(isoToFieldText(value, lang));
    setInvalid(false);
  }, [value, lang]);

  const commit = (raw: string) => {
    const iso = fieldTextToIso(raw);
    if (iso === null) {
      setInvalid(true);
      return; // the typed text stays visible so it can be corrected; nothing is sent
    }
    setInvalid(false);
    setText(isoToFieldText(iso, lang));
    onChange(iso);
  };

  const placeholder = lang === 'ar' ? 'يوم/شهر/سنة' : 'dd/mm/yyyy';
  const message = lang === 'ar'
    ? 'تاريخ غير صحيح: اكتب يوم/شهر/سنة، مثال ١٢/١١/٢٠٢٦'
    : 'Not a date: type dd/mm/yyyy, e.g. 12/11/2026';

  return (
    <div className={`relative ${fullWidth ? 'flex w-full min-w-0' : 'inline-flex min-w-0'} items-stretch ${wrapperClassName}`}>
      <input
        id={id}
        type="text"
        inputMode="numeric"
        dir="ltr"
        autoComplete="off"
        value={text}
        placeholder={placeholder}
        aria-label={ariaLabel}
        aria-invalid={invalid || undefined}
        required={required}
        disabled={disabled}
        data-testid={testId}
        onInvalid={(e) => e.currentTarget.setCustomValidity(requiredMessage || '')}
        onInput={(e) => e.currentTarget.setCustomValidity('')}
        onChange={(e) => {
          const typed = e.target.value;
          setText(typed);
          if (!typed.trim()) { setInvalid(false); onChange(''); return; }
          // Once the box holds a whole day there is nothing left to wait for: the parent gets it without a blur.
          if (isWholeDay(typed)) {
            const iso = fieldTextToIso(typed);
            if (iso) { setInvalid(false); onChange(iso); }
          }
        }}
        onBlur={(e) => commit(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            commit((e.target as HTMLInputElement).value);
          }
          if (e.key === 'Escape') {
            setText(isoToFieldText(value, lang));
            setInvalid(false);
          }
        }}
        className={`${className} ${fullWidth ? 'min-w-0 flex-1' : ''} pe-8 text-end ${
          invalid ? 'border-rose-400 ring-1 ring-rose-300' : ''
        }`}
      />
      <button
        type="button"
        disabled={disabled}
        aria-label={lang === 'ar' ? 'افتح التقويم' : 'Open the calendar'}
        title={lang === 'ar' ? 'افتح التقويم' : 'Open the calendar'}
        onClick={() => {
          const el = pickerRef.current;
          if (!el) return;
          // Chromium opens the picker in place; anywhere else the native input still takes the click.
          if (typeof el.showPicker === 'function') {
            try { el.showPicker(); return; } catch { /* falls through to focus+click */ }
          }
          el.focus();
          el.click();
        }}
        className="absolute end-1 top-1/2 -translate-y-1/2 inline-flex items-center justify-center w-6 h-6 rounded-md text-slate-500 hover:bg-slate-100 hover:text-slate-700 cursor-pointer disabled:cursor-not-allowed disabled:opacity-50"
        data-testid={testId ? `${testId}-picker-button` : undefined}
      >
        <svg viewBox="0 0 24 24" className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
          <rect x="3" y="5" width="18" height="16" rx="2" />
          <path d="M8 3v4M16 3v4M3 11h18" />
        </svg>
      </button>
      {/* The native picker itself: never seen, only opened by the button above. */}
      <input
        ref={pickerRef}
        type="date"
        tabIndex={-1}
        aria-hidden="true"
        value={/^\d{4}-\d{2}-\d{2}$/.test(value) ? value : ''}
        min={min}
        max={max}
        onChange={(e) => commit(isoToFieldText(e.target.value, 'en'))}
        className="absolute bottom-0 start-0 w-px h-px opacity-0 pointer-events-none"
        data-testid={testId ? `${testId}-native` : undefined}
      />
      {invalid && (
        <div
          role="alert"
          data-testid={testId ? `${testId}-error` : undefined}
          className="absolute z-30 top-full mt-1 start-0 whitespace-nowrap rounded-lg bg-rose-50 border border-rose-200 px-2 py-1 text-[11px] font-bold text-rose-700 shadow-sm"
        >
          {message}
        </div>
      )}
    </div>
  );
}

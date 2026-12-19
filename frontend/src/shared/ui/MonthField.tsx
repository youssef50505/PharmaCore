import { useEffect, useRef, useState } from 'react';
import { useApp } from '@/shared/state/AppContext';

/**
 * The month field, the same idea as DateField: the product's own format, not the browser's.
 *
 * `<input type="month">` printed "December 2026" inside otherwise Arabic screens (Hours, Payroll, Profit & Loss, the
 * VAT return, Reports), and the neighbouring numbers were Arabic-Indic. This is a text box holding شهر/سنة
 * (١٢/٢٠٢٦) with the browser's picker behind a button, and it hands the page an ISO `YYYY-MM` exactly as the native
 * input did, so no request changes.
 */
const ARABIC_DIGITS = '٠١٢٣٤٥٦٧٨٩';
const PERSIAN_DIGITS = '۰۱۲۳۴۵۶۷۸۹';

const toLatinDigits = (s: string) =>
  s.replace(/[٠-٩]/g, (d) => String(ARABIC_DIGITS.indexOf(d))).replace(/[۰-۹]/g, (d) => String(PERSIAN_DIGITS.indexOf(d)));

const pad2 = (n: number) => String(n).padStart(2, '0');

/** ISO month -> what the box shows ("2026-12" -> "١٢/٢٠٢٦"). */
export function isoToMonthText(iso: string | null | undefined, lang: 'ar' | 'en'): string {
  const m = /^(\d{4})-(\d{2})$/.exec(iso || '');
  if (!m) return '';
  const text = `${pad2(Number(m[2]))}/${Number(m[1])}`;
  return lang === 'ar' ? text.replace(/\d/g, (d) => ARABIC_DIGITS[Number(d)]) : text;
}

/** Typed text -> ISO month, or null when it is not a month. An empty box is "". */
export function monthTextToIso(raw: string): string | null {
  const typed = toLatinDigits((raw || '').trim());
  const iso = /^(\d{4})-(\d{2})$/.exec(typed);
  if (iso) {
    const mo = Number(iso[2]);
    return mo >= 1 && mo <= 12 ? typed : null;
  }
  const t = typed.replace(/[\s.-]/g, '/');
  if (!t) return '';
  const m = /^(\d{1,2})\/(\d{2}|\d{4})$/.exec(t);
  if (!m) return null;
  const month = Number(m[1]);
  const year = m[2].length === 2 ? 2000 + Number(m[2]) : Number(m[2]);
  if (month < 1 || month > 12 || year < 1900 || year > 2199) return null;
  return `${year}-${pad2(month)}`;
}

const isWholeMonth = (raw: string) => /^\d{1,2}\/\d{4}$/.test(toLatinDigits((raw || '').trim())) || /^\d{4}-\d{2}$/.test(raw.trim());

export type MonthFieldProps = {
  value: string;
  onChange: (iso: string) => void;
  id?: string;
  ariaLabel?: string;
  min?: string;
  max?: string;
  disabled?: boolean;
  className?: string;
  'data-testid'?: string;
};

export function MonthField({ value, onChange, id, ariaLabel, min, max, disabled, className = '', ...rest }: MonthFieldProps) {
  const { lang } = useApp();
  const [text, setText] = useState(() => isoToMonthText(value, lang));
  const [invalid, setInvalid] = useState(false);
  const pickerRef = useRef<HTMLInputElement>(null);
  const testId = rest['data-testid'];

  useEffect(() => {
    setText(isoToMonthText(value, lang));
    setInvalid(false);
  }, [value, lang]);

  const commit = (raw: string) => {
    const iso = monthTextToIso(raw);
    if (iso === null) {
      setInvalid(true);
      return;
    }
    setInvalid(false);
    setText(isoToMonthText(iso, lang));
    onChange(iso);
  };

  const placeholder = lang === 'ar' ? 'شهر/سنة' : 'mm/yyyy';
  const message = lang === 'ar' ? 'شهر غير صحيح: اكتب شهر/سنة، مثال ١٢/٢٠٢٦' : 'Not a month: type mm/yyyy, e.g. 12/2026';

  return (
    <div className="relative inline-flex min-w-0 items-stretch">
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
        disabled={disabled}
        data-testid={testId}
        onChange={(e) => {
          const typed = e.target.value;
          setText(typed);
          if (!typed.trim()) { setInvalid(false); onChange(''); return; }
          if (isWholeMonth(typed)) {
            const iso = monthTextToIso(typed);
            if (iso) { setInvalid(false); onChange(iso); }
          }
        }}
        onBlur={(e) => commit(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') { e.preventDefault(); commit((e.target as HTMLInputElement).value); }
          if (e.key === 'Escape') { setText(isoToMonthText(value, lang)); setInvalid(false); }
        }}
        className={`${className} pe-8 text-end ${invalid ? 'border-rose-400 ring-1 ring-rose-300' : ''}`}
      />
      <button
        type="button"
        disabled={disabled}
        aria-label={lang === 'ar' ? 'افتح اختيار الشهر' : 'Open the month picker'}
        title={lang === 'ar' ? 'افتح اختيار الشهر' : 'Open the month picker'}
        onClick={() => {
          const el = pickerRef.current;
          if (!el) return;
          if (typeof el.showPicker === 'function') {
            try { el.showPicker(); return; } catch { /* falls through */ }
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
      <input
        ref={pickerRef}
        type="month"
        tabIndex={-1}
        aria-hidden="true"
        value={/^\d{4}-\d{2}$/.test(value) ? value : ''}
        min={min}
        max={max}
        onChange={(e) => commit(isoToMonthText(e.target.value, 'en'))}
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

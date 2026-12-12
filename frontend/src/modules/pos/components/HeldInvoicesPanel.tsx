import React, { useEffect, useRef, useState } from 'react';
import { AlertTriangle, PackageOpen, PlayCircle, Trash2, X } from 'lucide-react';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatEGP, formatNum, pickLang } from '@/shared/i18n/i18n';

/** One cart parked at the till, as `GET /api/held-invoices` returns it. */
export interface HeldInvoiceRow {
  id: number;
  item_count: number;
  estimated_total: number;
  /** The parked figure no longer matches the same cart at today's tax rate: the cashier must not quote it (#1722). */
  estimate_stale?: boolean;
  customer_name?: string;
  note?: string;
  created_at?: string | null;
  created_by?: { id: number | null; en: string; ar: string };
  items?: { medicine_id: number; quantity: number; unit?: string }[];
}

export interface HeldInvoicesPanelProps {
  rows: HeldInvoiceRow[];
  loading?: boolean;
  /** Why the list could not be read: shown instead of an empty list, so a failure never reads as "none waiting". */
  error?: string;
  /** The name of a medicine on a held line: the list rows carry ids only. */
  nameOf: (medicineId: number) => string;
  selectedIndex: number;
  onSelectedIndex: (index: number) => void;
  onResume: (row: HeldInvoiceRow) => void;
  onDiscard: (row: HeldInvoiceRow, reason: string) => void;
  onClose: () => void;
}

/**
 * The carts waiting at the tills. Keyboard first, like the rest of the till: arrows move between
 * rows, Enter resumes the highlighted one, Delete asks why it is thrown away, Escape closes the panel.
 * Discarding needs a reason because the reason is the audit line the owner reads later.
 */
export const HeldInvoicesPanel: React.FC<HeldInvoicesPanelProps> = ({
  rows,
  loading = false,
  error = '',
  nameOf,
  selectedIndex,
  onSelectedIndex,
  onResume,
  onDiscard,
  onClose,
}) => {
  const { lang } = useApp();
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);
  const N = (n: number) => formatNum(n, lang);
  const panelRef = useRef<HTMLDivElement>(null);
  // the row whose discard is being explained, and what was typed so far
  const [discardFor, setDiscardFor] = useState<number | null>(null);
  const [reason, setReason] = useState('');
  const reasonRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (discardFor !== null) reasonRef.current?.focus();
  }, [discardFor]);

  const startDiscard = (row: HeldInvoiceRow) => {
    setDiscardFor(row.id);
    setReason('');
  };

  const confirmDiscard = (row: HeldInvoiceRow) => {
    const text = reason.trim();
    if (!text) return; // the reason is the audit line: never send an empty one
    setDiscardFor(null);
    setReason('');
    onDiscard(row, text);
  };

  const namesOf = (row: HeldInvoiceRow) =>
    (row.items || [])
      .slice(0, 3)
      .map((i) => nameOf(i.medicine_id))
      .filter(Boolean)
      .join(L('، ', ', '));

  const onKeyDown = (e: React.KeyboardEvent) => {
    // keep the window-level till keys (Del removes a cart line, arrows move cells) out of the panel
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      if (discardFor !== null) {
        setDiscardFor(null);
        setReason('');
        return;
      }
      onClose();
    } else if (discardFor !== null) {
      e.stopPropagation();
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      e.stopPropagation();
      if (rows.length === 0) return;
      const next = Math.max(0, Math.min(selectedIndex + (e.key === 'ArrowDown' ? 1 : -1), rows.length - 1));
      onSelectedIndex(next);
      panelRef.current?.querySelectorAll<HTMLButtonElement>('[data-held-resume]')[next]?.focus();
    } else if (e.key === 'Delete') {
      e.preventDefault();
      e.stopPropagation();
      const target = rows[selectedIndex];
      if (target) startDiscard(target);
    }
  };

  return (
    <div
      ref={panelRef}
      role="group"
      aria-label={L('الفواتير المعلّقة', 'Held invoices')}
      data-testid="held-panel"
      tabIndex={-1}
      className="rounded-2xl bg-white border border-amber-200 p-3 space-y-2"
      onKeyDown={onKeyDown}
    >
      {loading && <div className="text-xs text-slate-400">{L('بتحميل الفواتير المعلّقة…', 'Loading held invoices…')}</div>}

      {!loading && error ? (
        <div className="flex items-center gap-1.5 text-xs text-rose-700" data-testid="held-error">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span className="min-w-0">{error}</span>
        </div>
      ) : null}

      {!loading && !error && rows.length === 0 && (
        <div className="flex items-center gap-1.5 text-xs text-slate-400">
          <PackageOpen className="w-4 h-4" />
          {L('لا توجد فواتير معلّقة', 'No held invoices')}
        </div>
      )}

      {rows.map((row, idx) => (
        <div key={row.id} className="text-xs p-2 rounded-xl bg-amber-50 space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <span className="min-w-0">
              <b>{formatEGP(row.estimated_total, lang)}</b> • {N(row.item_count)} {L('عبوة', 'items')}
              {row.estimate_stale ? (
                <span className="text-amber-700" data-held-stale={row.id} title={L('الإجمالي اتغير بعد الحجز، راجعه قبل ما تقوله للعميل', 'The total changed since it was parked, check it before quoting the customer')}>
                  {' '}• <AlertTriangle className="w-3 h-3 inline" /> {L('الإجمالي اتغير', 'total moved')}
                </span>
              ) : null}
              {row.created_at ? ` • ${formatDate(row.created_at, lang, true)}` : ''}
              {row.customer_name ? ` • ${row.customer_name}` : ''}
              {row.created_by && (row.created_by.en || row.created_by.ar)
                ? ` • ${L('علّقها', 'parked by')} ${pickLang(lang, row.created_by.en, row.created_by.ar)}`
                : ''}
            </span>
            <span className="flex gap-1.5 shrink-0">
              <button
                type="button"
                data-held-resume={row.id}
                onFocus={() => onSelectedIndex(idx)}
                onClick={() => onResume(row)}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-teal-700 text-white font-bold cursor-pointer"
              >
                <PlayCircle className="w-3.5 h-3.5" />
                {L('استكمال', 'Resume')}
              </button>
              <button
                type="button"
                aria-label={L('حذف المعلّقة', 'Delete held invoice')}
                onClick={() => startDiscard(row)}
                className="px-2 py-1 rounded-lg bg-white border border-slate-200 text-rose-600 cursor-pointer"
              >
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </span>
          </div>
          <div className="text-[11px] text-amber-900/80">{namesOf(row)}</div>
          {row.note ? <div className="text-[11px] text-amber-900/70">{row.note}</div> : null}

          {discardFor === row.id && (
            <div className="flex items-center gap-1.5" data-testid="held-discard-reason">
              <AlertTriangle className="w-3.5 h-3.5 text-amber-700 shrink-0" />
              <input
                ref={reasonRef}
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') { e.preventDefault(); confirmDiscard(row); }
                }}
                placeholder={L('سبب الحذف', 'Why discard it')}
                aria-label={L('سبب الحذف', 'Why discard it')}
                maxLength={255}
                className="flex-1 min-w-0 px-2 py-1 rounded-lg border border-amber-300 bg-white"
              />
              <button
                type="button"
                onClick={() => confirmDiscard(row)}
                disabled={!reason.trim()}
                className="px-2 py-1 rounded-lg bg-rose-600 text-white font-bold disabled:opacity-50 disabled:cursor-default cursor-pointer"
              >
                {L('حذف', 'Discard')}
              </button>
              <button
                type="button"
                aria-label={L('إلغاء', 'Cancel')}
                onClick={() => { setDiscardFor(null); setReason(''); }}
                className="px-1.5 py-1 rounded-lg bg-white border border-slate-200 cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          )}
        </div>
      ))}
    </div>
  );
};

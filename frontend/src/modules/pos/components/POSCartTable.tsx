import React, { Fragment, useMemo, useRef } from 'react';
import { parseMoney } from '@/shared/lib/countInput';
import { ArrowLeftRight, Trash2 } from 'lucide-react';
import { useApp } from '@/shared/state/AppContext';
import { formatNum } from '@/shared/i18n/i18n';
import { MedicineItem } from '@/shared/types';
import { MedImage } from '@/shared/ui/MedImage';
import { expiryHint, expiryText, DEFAULT_NEAR_EXPIRY_DAYS } from '@/modules/pos/lib/expiryHint';
import { lineGross, lineTabs, poolTablets, stripsOk, tabletsOk, tabsPerBox, unitPrice } from '@/modules/pos/lib/posMath';
import type { LineQuote } from '@/modules/pos/lib/lineQuote';
import { quoteFor } from '@/modules/pos/lib/lineQuote';
export interface CartLine {
  lid: string;
  medicine: MedicineItem;
  boxes: number;
  strips: number;
  tabs: number;
  discount: number; // EGP on the whole line
  short?: { available: number; needed: number }; // tablets: the branch stock the server had when this cart was resumed
  /** the last quantity the cashier typed in a part, before the stock clamp: a catalogue refresh runs it through the
   *  clamp again against the shelf it now has, so a line is never held at zero while the row shows stock (#2577) */
  asked?: { part: 'boxes' | 'strips' | 'tabs'; value: number };
}

interface Props {
  cart: CartLine[];
  /** the server's answer for each line, keyed by lid. Pass it and a line without one shows no price at all;
   *  leave it out (a bare table in a test) and the row falls back to the catalogue figure. */
  quotes?: Record<string, LineQuote>;
  searchOpen: boolean;
  insertAt: number | null;
  selRow: number;
  setSelRow: (i: number) => void;
  setPart: (lid: string, part: 'boxes' | 'strips' | 'tabs', raw: number) => void;
  setLineDiscount: (lid: string, raw: number) => void;
  setLineDiscountPct: (lid: string, pct: number) => void;
  navCell: (e: React.KeyboardEvent<HTMLInputElement>, idx: number) => void;
  removeLine: (lid: string) => void;
  onAlternatives: (lid: string, medicineId: number) => void;
  nearExpiryDays?: number;
  /** the pool the till clamps against (it subtracts what the other open invoices reserved); the column reads the
   *  same one, or it shows stock the till will refuse (#2024) */
  poolFor?: (m: MedicineItem) => number;
  /** one card per line instead of the wide grid: the name and its quantity on one line, the prices under them (#2696) */
  compact?: boolean;
}

// Typed digits may be Arabic-Indic; '' means zero (same as the old number inputs).
const numOr = (raw: string): number | null => (raw.trim() === '' ? 0 : parseMoney(raw));

interface RowHandlers {
  setSelRow: (i: number) => void;
  setPart: (lid: string, part: 'boxes' | 'strips' | 'tabs', raw: number) => void;
  setLineDiscount: (lid: string, raw: number) => void;
  setLineDiscountPct: (lid: string, pct: number) => void;
  navCell: (e: React.KeyboardEvent<HTMLInputElement>, idx: number) => void;
  removeLine: (lid: string) => void;
  onAlternatives: (lid: string, medicineId: number) => void;
  /** the stock this line may still take: the pool the till clamps against, which subtracts what the OTHER open
   *  invoices have already reserved. Without it (a bare table in a test) the column reads the branch pool. */
  poolFor?: (m: MedicineItem) => number;
}

interface RowProps extends RowHandlers {
  line: CartLine;
  quoted?: LineQuote;
  /** the server has not answered for this line yet: show no number rather than a shelf label */
  awaitingPrice?: boolean;
  idx: number;
  isLast: boolean;
  isSel: boolean;
  showInsertAfter: boolean;
  nearExpiryDays: number;
}

/** One invoice line. Memoized: a keystroke in one line re-renders only that line, not the whole cart
 *  (measured 427ms per keystroke at 500 lines before memoization, ~1 line after). */
const CartRow = React.memo(function CartRow({
  line, idx, isLast, isSel, showInsertAfter, nearExpiryDays, quoted, awaitingPrice,
  setSelRow, setPart, setLineDiscount, setLineDiscountPct, navCell, removeLine, onAlternatives, poolFor,
}: RowProps) {
  // one pool for the column and for the clamp: a column that reads a different one shows stock the till will
  // refuse, which is how a cashier reads 40 boxes and gets 0 (#2024)
  const pool = poolFor ?? poolTablets;
  const { lang, pick, money } = useApp();
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);
  return (
    <Fragment>
    <tr
      onClick={() => setSelRow(idx)}
      onFocus={() => setSelRow(idx)}
      className={`${isSel ? 'bg-teal-50' : line.short ? 'bg-rose-50' : 'hover:bg-slate-50'} cursor-pointer`}
    >
      <td className="px-2 py-1.5 text-center text-slate-400">{idx + 1}</td>
      <td className="px-2 py-1.5 font-mono text-[11px] text-slate-500">{line.medicine.barcode}</td>
      <td className="px-2 py-1.5">
        <div className="flex items-center gap-2">
          <MedImage src={line.medicine.image_url} name={line.medicine.name_en} size={32} />
          <div className="min-w-0">
            <div className="font-bold text-slate-900 truncate">{pick(line.medicine.name_en, line.medicine.name_ar)}</div>
            <div className="text-[10px] text-slate-400 truncate">{line.medicine.strength} {line.medicine.requires_prescription ? '• Rx' : ''}</div>
          </div>
        </div>
      </td>
      <td className="px-2 py-1.5 text-center">
        <input
          type="text"
          inputMode="numeric"
          aria-label={`${pick(line.medicine.name_en, line.medicine.name_ar)} - ${L('العلب', 'boxes')}`}
          value={line.boxes}
          onFocus={(e) => e.target.select()}
          onChange={(e) => { const v = numOr(e.target.value); if (v !== null) setPart(line.lid, 'boxes', v); }}
          {...(isLast && !stripsOk(line.medicine) ? { 'data-first-qty': '1' } : {})}
          data-r={idx} data-c={0} onKeyDown={(e) => navCell(e, idx)}
          className="w-16 text-center py-1 rounded-lg border border-slate-300 font-bold disabled:bg-slate-100 disabled:text-slate-300"
        />
      </td>
      <td className="px-2 py-1.5 text-center">
        <input
          type="text"
          inputMode="numeric"
          max={Math.max(1, line.medicine.strips_per_box || 1)}
          disabled={!stripsOk(line.medicine)}
          aria-label={`${pick(line.medicine.name_en, line.medicine.name_ar)} - ${L('الشرائط', 'strips')}`}
          value={line.strips}
          onFocus={(e) => e.target.select()}
          onChange={(e) => { const v = numOr(e.target.value); if (v !== null) setPart(line.lid, 'strips', v); }}
          {...(isLast && stripsOk(line.medicine) ? { 'data-first-qty': '1' } : {})}
          data-r={idx} data-c={1} onKeyDown={(e) => navCell(e, idx)}
          title={stripsOk(line.medicine) ? undefined : L('الدواء ده مش متعبّأ شرائط (عدد الشرائط في العلبة ١) - عدّل مقاس العلبة من شاشة الأدوية لو المفروض يتباع بالشريط', 'This medicine is not packed in strips (1 strip per box). Set its pack on the Medicines screen to sell by strip.')}
          className="w-16 text-center py-1 rounded-lg border border-slate-300 font-bold disabled:bg-slate-100 disabled:text-slate-300"
        />
        {!stripsOk(line.medicine) && (
          <span className="block text-[9px] leading-tight text-slate-400">{L('مفيش شرائط', 'no strips')}</span>
        )}
      </td>
      <td className="px-2 py-1.5 text-center">
        <input
          type="text"
          inputMode="numeric"
          disabled={!tabletsOk(line.medicine)}
          aria-label={`${pick(line.medicine.name_en, line.medicine.name_ar)} - ${L('الأقراص', 'tabs')}`}
          value={line.tabs}
          onFocus={(e) => e.target.select()}
          onChange={(e) => { const v = numOr(e.target.value); if (v !== null) setPart(line.lid, 'tabs', v); }}
          data-r={idx} data-c={2} onKeyDown={(e) => navCell(e, idx)}
          title={tabletsOk(line.medicine) ? undefined : L('الشريط فيه قرص واحد بس - عدّل عدد الأقراص في الشريط من شاشة الأدوية لو المفروض يتباع بالقرص', 'This strip holds a single tablet. Set tablets per strip on the Medicines screen to sell by tablet.')}
          className="w-16 text-center py-1 rounded-lg border border-slate-300 font-bold disabled:bg-slate-100 disabled:text-slate-300"
        />
        {!tabletsOk(line.medicine) && (
          <span className="block text-[9px] leading-tight text-slate-400">{L('قرص واحد', 'one tablet')}</span>
        )}
      </td>
      <td className="px-2 py-1.5 text-end">
        {quoted ? (
          quoted.parts.map((part) => (
            <div key={part.unit} className={part.unit === 'box' ? '' : 'text-[10px] text-slate-400'}>
              {part.unit === 'box' ? '' : `${part.unit === 'strip' ? L('شريط', 'Strip') : L('قرص', 'Tab')} `}
              {money(part.unit_price)}
            </div>
          ))
        ) : awaitingPrice ? (
          // the price is the server's to give: until it answers, the till shows no number rather than a shelf label
          <span className="text-slate-400" title={L('السعر لسه بيتأكد من السيرفر', 'Price still being confirmed by the server')}>…</span>
        ) : (
          <>{money(unitPrice(line.medicine, 'box'))}{stripsOk(line.medicine) && <div className="text-[10px] text-slate-400">{L('شريط', 'Strip')} {money(unitPrice(line.medicine, 'strip'))}</div>}</>
        )}
      </td>
      <td className="hidden xl:table-cell px-2 py-1.5 text-center">
        <div className="flex items-center justify-center gap-1">
          <input
            type="text"
            inputMode="decimal"
            title={L('خصم بالقيمة', 'Discount (EGP)')}
            value={line.discount}
            onFocus={(e) => e.target.select()}
            onChange={(e) => { const v = numOr(e.target.value); if (v !== null) setLineDiscount(line.lid, v); }}
            data-r={idx} data-c={3} onKeyDown={(e) => navCell(e, idx)}
            className="w-16 text-center py-1 rounded-lg border border-slate-300"
          />
          <input
            type="text"
            inputMode="decimal"
            title={L('خصم %', 'Discount %')}
            value={lineGross(line) > 0 ? Number(((line.discount / lineGross(line)) * 100).toFixed(1)) : 0}
            onFocus={(e) => e.target.select()}
            onChange={(e) => { const v = numOr(e.target.value); if (v !== null) setLineDiscountPct(line.lid, v); }}
            data-r={idx} data-c={4} onKeyDown={(e) => navCell(e, idx)}
            className="w-14 text-center py-1 rounded-lg border border-slate-300"
          />
          <span className="text-slate-400">%</span>
        </div>
      </td>
      <td className="px-2 py-1.5 text-end font-extrabold text-teal-700">
        {quoted || !awaitingPrice ? money(Math.max(0, lineGross(line) - line.discount)) : <span className="text-slate-400">…</span>}
      </td>
      <td className="hidden xl:table-cell px-2 py-1.5 text-center text-[11px] text-slate-500">
        {line.medicine.nearest_batch_number} • {expiryText(line.medicine.nearest_expiry, lang)}
        {expiryHint(line.medicine.nearest_expiry, nearExpiryDays) !== 'ok' && (
          <span className="ms-1 px-1.5 py-0.5 rounded-md bg-amber-100 text-amber-800 font-bold">{L('قريب الانتهاء', 'Near expiry')}</span>
        )}
      </td>
      <td className="hidden xl:table-cell px-2 py-1.5 text-center text-slate-600">
        {line.short ? (
          // the server re-checked this cart's stock when it was resumed: the line cannot be sold as it stands, so it
          // says so on the line instead of leaving a negative remainder the cashier reads as stock on hand
          <span data-held-short className="inline-block px-1.5 py-0.5 rounded-md bg-rose-100 text-rose-700 font-bold text-[10px] leading-tight">
            {L(`المخزون لا يكفي: متاح ${formatNum(line.short.available, lang)} من ${formatNum(line.short.needed, lang)}`,
              `Not enough stock: ${formatNum(line.short.available, lang)} of ${formatNum(line.short.needed, lang)}`)}
          </span>
        ) : (
          <>
            {formatNum(Math.floor((pool(line.medicine) - lineTabs(line)) / tabsPerBox(line.medicine)), lang)} {L('علبة', 'Box')}
            {tabsPerBox(line.medicine) > 1 && (pool(line.medicine) - lineTabs(line)) % tabsPerBox(line.medicine) > 0 ? ` +${formatNum((pool(line.medicine) - lineTabs(line)) % tabsPerBox(line.medicine), lang)} ${L('قرص', 'tab')}` : ''}
          </>
        )}
      </td>
      <td className="px-2 py-1.5 text-center">
        <div className="inline-flex items-center gap-1">
          <button
            type="button"
            title={L('البدائل بالمادة الفعالة', 'Alternatives')}
            onClick={(e) => { e.stopPropagation(); onAlternatives(line.lid, line.medicine.id); }}
            className="p-1 text-slate-400 hover:text-teal-700 cursor-pointer"
          >
            <ArrowLeftRight className="w-4 h-4" />
          </button>
          <button type="button" onClick={(e) => { e.stopPropagation(); removeLine(line.lid); }} className="p-1 text-slate-400 hover:text-rose-600 cursor-pointer">
            <Trash2 className="w-4 h-4" />
          </button>
        </div>
      </td>
    </tr>
    {showInsertAfter && (<tr className="bg-amber-50"><td colSpan={12} className="px-3 py-2 text-xs text-amber-700">{L('اختار الصنف الجديد...', 'Pick the new item...')}</td></tr>)}
    </Fragment>
  );
});

/** One invoice line as a card: name and quantity on the first line, prices and stock on the second (#2696).
 *  The wide grid needs ~820px before it starts scrolling sideways, which a 1024-wide till does not have, and its
 *  batch/stock columns wrap the row onto three lines at 100%. This is the same line, the same inputs and the same
 *  labels, laid out in two lines that fit any width. */
const CompactRow = React.memo(function CompactRow({
  line, idx, isLast, isSel, showInsertAfter, nearExpiryDays, quoted, awaitingPrice,
  setSelRow, setPart, setLineDiscount, setLineDiscountPct, navCell, removeLine, onAlternatives, poolFor,
}: RowProps) {
  const pool = poolFor ?? poolTablets;
  const { lang, pick, money } = useApp();
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);
  const name = pick(line.medicine.name_en, line.medicine.name_ar);
  const left = pool(line.medicine) - lineTabs(line);
  const field = 'w-14 text-center py-0.5 rounded-lg border border-slate-300 font-bold text-xs';
  return (
    <div
      data-testid="pos-cart-card"
      onClick={() => setSelRow(idx)}
      onFocus={() => setSelRow(idx)}
      className={`min-h-[54px] overflow-hidden px-2 pb-2 pt-0.5 ${isSel ? 'bg-teal-50' : line.short ? 'bg-rose-50' : 'hover:bg-slate-50'} cursor-pointer`}
    >
      <div className="flex items-center gap-2">
        <span className="w-4 shrink-0 text-center text-[11px] text-slate-400">{idx + 1}</span>
        {/* the strength, the barcode and the Rx flag ride in the tooltip: on one line they are what made the row three
            lines tall in the grid, and the cashier reads the name and the quantity, not the barcode */}
        <div
          className="min-w-0 flex-1 truncate font-bold text-slate-900 text-[13px]"
          title={`${line.medicine.strength || ''}${line.medicine.requires_prescription ? ' • Rx' : ''} · ${line.medicine.barcode}`}
        >
          {name}
        </div>
        <input
          type="text"
          inputMode="numeric"
          aria-label={`${name} - ${L('العلب', 'boxes')}`}
          value={line.boxes}
          onFocus={(e) => e.target.select()}
          onChange={(e) => { const v = numOr(e.target.value); if (v !== null) setPart(line.lid, 'boxes', v); }}
          {...(isLast && !stripsOk(line.medicine) ? { 'data-first-qty': '1' } : {})}
          data-r={idx} data-c={0} onKeyDown={(e) => navCell(e, idx)}
          className={field}
        />
        <input
          type="text"
          inputMode="numeric"
          aria-label={`${name} - ${L('الشرائط', 'strips')}`}
          value={line.strips}
          onFocus={(e) => e.target.select()}
          onChange={(e) => { const v = numOr(e.target.value); if (v !== null) setPart(line.lid, 'strips', v); }}
          data-r={idx} data-c={1} onKeyDown={(e) => navCell(e, idx)}
          className={field}
        />
        <input
          type="text"
          inputMode="numeric"
          aria-label={`${name} - ${L('الأقراص', 'tablets')}`}
          value={line.tabs}
          onFocus={(e) => e.target.select()}
          onChange={(e) => { const v = numOr(e.target.value); if (v !== null) setPart(line.lid, 'tabs', v); }}
          data-r={idx} data-c={2} onKeyDown={(e) => navCell(e, idx)}
          className={field}
        />
        <div className="inline-flex items-center gap-0.5 shrink-0">
          <button
            type="button"
            title={L('البدائل بالمادة الفعالة', 'Alternatives')}
            onClick={(e) => { e.stopPropagation(); onAlternatives(line.lid, line.medicine.id); }}
            className="p-1 text-slate-400 hover:text-teal-700 cursor-pointer"
          >
            <ArrowLeftRight className="w-3.5 h-3.5" />
          </button>
          <button type="button" onClick={(e) => { e.stopPropagation(); removeLine(line.lid); }} className="p-1 text-slate-400 hover:text-rose-600 cursor-pointer">
            <Trash2 className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>
      <div className="flex min-h-[18px] flex-wrap items-center gap-x-2.5 gap-y-0 ps-6 text-[11px] leading-tight text-slate-500">
        <span className="tabular-nums">
          {money(unitPrice(line.medicine, 'box'))}
          {stripsOk(line.medicine) && <span className="text-slate-400"> / {money(unitPrice(line.medicine, 'strip'))}</span>}
        </span>
        <span className="flex items-center gap-1">
          <input
            type="text"
            inputMode="decimal"
            aria-label={`${name} - ${L('الخصم', 'discount')}`}
            title={L('خصم بالقيمة', 'Discount (EGP)')}
            value={line.discount}
            onFocus={(e) => e.target.select()}
            onChange={(e) => { const v = numOr(e.target.value); if (v !== null) setLineDiscount(line.lid, v); }}
            data-r={idx} data-c={3} onKeyDown={(e) => navCell(e, idx)}
            className="w-12 text-center py-0.5 rounded-md border border-slate-300 text-[11px]"
          />
          <input
            type="text"
            inputMode="decimal"
            aria-label={`${name} - ${L('الخصم %', 'discount %')}`}
            title={L('خصم %', 'Discount %')}
            value={lineGross(line) > 0 ? Number(((line.discount / lineGross(line)) * 100).toFixed(1)) : 0}
            onFocus={(e) => e.target.select()}
            onChange={(e) => { const v = numOr(e.target.value); if (v !== null) setLineDiscountPct(line.lid, v); }}
            data-r={idx} data-c={4} onKeyDown={(e) => navCell(e, idx)}
            className="w-10 text-center py-0.5 rounded-md border border-slate-300 text-[11px]"
          />
          <span className="text-slate-400">%</span>
        </span>
        <span className="truncate text-slate-400">
          {line.medicine.nearest_batch_number} • {expiryText(line.medicine.nearest_expiry, lang)}
          {expiryHint(line.medicine.nearest_expiry, nearExpiryDays) !== 'ok' && (
            <span className="ms-1 px-1 py-0.5 rounded bg-amber-100 text-amber-800 font-bold">{L('قريب الانتهاء', 'Near expiry')}</span>
          )}
        </span>
        <span className="shrink-0">
          {line.short ? (
            <span data-held-short className="px-1 py-0.5 rounded bg-rose-100 text-rose-700 font-bold text-[10px]">
              {L(`المخزون لا يكفي: متاح ${formatNum(line.short.available, lang)} من ${formatNum(line.short.needed, lang)}`,
                `Not enough stock: ${formatNum(line.short.available, lang)} of ${formatNum(line.short.needed, lang)}`)}
            </span>
          ) : (
            <>{L('المتبقي', 'Left')} {formatNum(Math.floor(left / tabsPerBox(line.medicine)), lang)} {L('علبة', 'box')}</>
          )}
        </span>
        <span className="ms-auto shrink-0 font-extrabold text-teal-700 tabular-nums text-[13px]">
          {quoted || !awaitingPrice ? money(Math.max(0, lineGross(line) - line.discount)) : <span className="text-slate-400">…</span>}
        </span>
      </div>
      {showInsertAfter && <div className="bg-amber-50 px-3 py-1 text-[11px] text-amber-700">{L('اختار الصنف الجديد...', 'Pick the new item...')}</div>}
    </div>
  );
});

/** The invoice lines grid: quantity (box/strip/tablet), discount, batch and stock per line. Pure view: cart state lives in POSPage. */
export const POSCartTable: React.FC<Props> = ({
  cart, quotes, searchOpen, insertAt, selRow, setSelRow, setPart, setLineDiscount, setLineDiscountPct, navCell, removeLine, onAlternatives, nearExpiryDays = DEFAULT_NEAR_EXPIRY_DAYS, poolFor, compact = false,
}) => {
  const { lang, t } = useApp();
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);
  // POSPage passes fresh handler closures every render; keep the latest in a ref so the
  // memoized rows can use stable wrappers and skip re-rendering (see CartRow).
  const handlers = useRef<RowHandlers>({ setSelRow, setPart, setLineDiscount, setLineDiscountPct, navCell, removeLine, onAlternatives, poolFor });
  handlers.current = { setSelRow, setPart, setLineDiscount, setLineDiscountPct, navCell, removeLine, onAlternatives, poolFor };
  const stable = useMemo<RowHandlers>(() => ({
    setSelRow: (i) => handlers.current.setSelRow(i),
    setPart: (lid, part, raw) => handlers.current.setPart(lid, part, raw),
    setLineDiscount: (lid, raw) => handlers.current.setLineDiscount(lid, raw),
    setLineDiscountPct: (lid, pct) => handlers.current.setLineDiscountPct(lid, pct),
    navCell: (e, idx) => handlers.current.navCell(e, idx),
    removeLine: (lid) => handlers.current.removeLine(lid),
    onAlternatives: (lid, mid) => handlers.current.onAlternatives(lid, mid),
    // a table rendered without a pool (a bare test) must still read the branch pool, not undefined: `poolFor ??
    // poolTablets` would keep the wrapper and lose the default, and NaN prints as 0 Box
    poolFor: (m) => (handlers.current.poolFor ? handlers.current.poolFor(m) : poolTablets(m)),
  }), []);

  // Header plus one line, and the empty area below gives way: the table used to reserve 180px of blank space on a
  // 900px-tall window for a single line of items, which pushed the cards under it - and with them the net row - past
  // the bottom of the register's scroll area (#1503).
  if (compact) {
    return (
      <div data-testid="pos-cart-scroller" className="min-h-0 flex-1 overflow-auto rounded-b-2xl">
        {/* 4px between the cards and a darker rule: the two lines of a card have to read as one line, not as a line
            and a stray row above the next name */}
        <div className="space-y-1 divide-y divide-slate-200">
          {cart.length === 0 && <div className="py-8 text-center text-slate-400">{t('emptyCart')}</div>}
          {insertAt === 0 && searchOpen && (
            <div className="bg-amber-50 px-3 py-1 text-[11px] text-amber-700">{L('اختار الصنف الجديد...', 'Pick the new item...')}</div>
          )}
          {cart.map((line, idx) => (
            <CompactRow
              key={line.lid}
              line={line}
              quoted={quotes ? quoteFor(quotes, line) : undefined}
              awaitingPrice={!!quotes}
              idx={idx}
              isLast={idx === cart.length - 1}
              isSel={selRow === idx}
              showInsertAfter={insertAt === idx + 1 && searchOpen}
              nearExpiryDays={nearExpiryDays}
              {...stable}
            />
          ))}
        </div>
      </div>
    );
  }
  return (
    <div data-testid="pos-cart-scroller" className="min-h-0 flex-1 overflow-auto rounded-b-2xl">
      <table className="w-full text-xs min-w-0 xl:min-w-[820px]">
        <thead className="bg-slate-100 text-slate-600 sticky top-0 z-10">
          <tr>
            <th className="px-2 py-2 w-8 text-center">#</th>
            <th className="px-2 py-2 text-start">{L('الكود', 'Code')}</th>
            <th className="px-2 py-2 text-start">{L('الصنف', 'Item')}</th>
            <th className="px-2 py-2 text-center w-16">{L('علبة', 'Box')}</th>
            <th className="px-2 py-2 text-center w-16">{L('شريط', 'Strip')}</th>
            <th className="px-2 py-2 text-center w-16">{L('قرص', 'Tablet')}</th>
            <th className="px-2 py-2 text-end">{L('السعر', 'Price')}</th>
            <th className="hidden xl:table-cell px-2 py-2 text-center w-32">{L('خصم (قيمة / %)', 'Disc. (EGP / %)')}</th>
            <th className="px-2 py-2 text-end">{L('الإجمالي', 'Total')}</th>
            <th className="hidden xl:table-cell px-2 py-2 text-center">{L('تشغيلة / صلاحية', 'Batch / Exp')}</th>
            <th className="hidden xl:table-cell px-2 py-2 text-center">{L('الرصيد', 'Stock')}</th>
            <th className="px-2 py-2 w-8"></th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {cart.length === 0 && (
            <tr>
              <td colSpan={12} className="py-10 text-center text-slate-400">{t('emptyCart')}</td>
            </tr>
          )}
          {insertAt === 0 && searchOpen && (<tr className="bg-amber-50"><td colSpan={12} className="px-3 py-2 text-xs text-amber-700">{L('اختار الصنف الجديد...', 'Pick the new item...')}</td></tr>)}
          {cart.map((line, idx) => (
            <CartRow
              key={line.lid}
              line={line}
              quoted={quotes ? quoteFor(quotes, line) : undefined}
              awaitingPrice={!!quotes}
              idx={idx}
              isLast={idx === cart.length - 1}
              isSel={selRow === idx}
              showInsertAfter={insertAt === idx + 1 && searchOpen}
              nearExpiryDays={nearExpiryDays}
              {...stable}
            />
          ))}
        </tbody>
      </table>
    </div>
  );
};

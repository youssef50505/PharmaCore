import React from 'react';
import { parseMoney } from '@/shared/lib/countInput';
import { CheckCircle2, Loader2 } from 'lucide-react';
import { useApp } from '@/shared/state/AppContext';
import { formatNum, formatPct } from '@/shared/i18n/i18n';
import { POSSplitPayments, type PayLeg } from '@/modules/pos/components/POSSplitPayments';

export type Pay = 'cash' | 'card' | 'instapay' | 'wallet' | 'credit';
export const PAY_LABELS: Record<Pay, { ar: string; en: string }> = {
  cash: { ar: 'نقدي', en: 'Cash' },
  card: { ar: 'فيزا', en: 'Visa' },
  instapay: { ar: 'إنستاباي', en: 'InstaPay' },
  wallet: { ar: 'فودافون / أورانج كاش', en: 'Vodafone / Orange Cash' },
  credit: { ar: 'آجل', en: 'Credit' },
};
/** Methods a split tender may use. Credit is a whole-sale method, never a leg: the server refuses a credit leg
 * (payment_method_invalid), because the debt is booked once on the unpaid part of a credit sale. */
export const SPLIT_METHODS: Pay[] = ['cash', 'card', 'instapay', 'wallet'];

interface Props {
  cap: number;
  /** the cap as an amount, floored to the piastre: the largest discount the server will take on this invoice */
  maxDiscount: number;
  invoiceDiscount: number;
  setInvoiceDiscount: (v: number) => void;
  overCap: boolean;
  overSubtotal: boolean;
  discountPct: number;
  selectedCustomer: { loyalty_points: number; debt_balance?: number | null; credit_limit?: number | null } | null | undefined;
  redeemPoints: number;
  setRedeemPoints: (v: number) => void;
  paymentMethod: Pay;
  setPaymentMethod: (p: Pay) => void;
  amountPaid: string;
  setAmountPaid: (v: string) => void;
  paidRef: React.RefObject<HTMLInputElement | null>;
  hasCart: boolean;
  amountDue: number;
  /** shop tax on the discounted net (setting tax_rate); 0 hides the row */
  taxAmount?: number;
  taxRatePct?: number;
  /** wallet fee % from settings (wallet_fee_pct) for the fee row label */
  walletFeePct?: number;
  /** the insurance cover on this cart, when a policy is picked: the row that explains why the net is below the shelf
   * price. Same figures the receipt shows, so the till and the slip cannot disagree about the cover. */
  insurance?: { label: string; pct: number; share: number } | null;
  changeDue: number;
  underpaid: boolean;
  diff: number;
  grossSubtotal: number;
  lineDiscounts: number;
  loyaltyDiscount: number;
  walletFee: number;
  blocked: boolean;
  submitting: boolean;
  onComplete: () => void;
  legs?: PayLeg[];
  setLegs?: (l: PayLeg[]) => void;
  collectAtDoor?: boolean;
  /** short register: one compact band per card at small window heights (#2535) */
  compact?: boolean;
}

/** Under 1100px of window width the compact band has far less room per line, so a figure that is zero
 *  (tax 0, paid 0, discount 0) is noise there instead of information: it is dropped rather than wrapped.
 *  Above that width nothing is dropped, so the band looks the same as it does on a wide till. */
const useNarrowBand = (): boolean => {
  const query = '(max-width: 1099px)';
  const [narrow, setNarrow] = React.useState(
    () => typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia(query).matches
  );
  React.useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia(query);
    const on = () => setNarrow(mq.matches);
    on();
    if (typeof mq.addEventListener === 'function') mq.addEventListener('change', on);
    else mq.addListener(on);
    return () => {
      if (typeof mq.removeEventListener === 'function') mq.removeEventListener('change', on);
      else mq.removeListener(on);
    };
  }, []);
  return narrow;
};

/** Discount, payment method and totals panels plus the Complete Sale button (F9). Pure view: all state lives in POSPage. */
export const POSTotalsCards: React.FC<Props> = ({
  cap, maxDiscount, invoiceDiscount, setInvoiceDiscount, overCap, overSubtotal, discountPct, selectedCustomer, redeemPoints, setRedeemPoints, paymentMethod, setPaymentMethod, amountPaid, setAmountPaid, paidRef, hasCart, amountDue, changeDue, underpaid, diff, grossSubtotal, lineDiscounts, loyaltyDiscount, walletFee, taxAmount = 0, taxRatePct = 0, walletFeePct = 1, insurance = null, blocked, submitting, onComplete, legs = [], setLegs, collectAtDoor = false, compact = false,
}) => {
  const numOr = (raw: string): number | null => (raw.trim() === '' ? 0 : parseMoney(raw));

  const { lang, t, money } = useApp();
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);
  const coverText = insurance ? `${L('تغطية', 'Covered by')} ${insurance.label} (${formatPct(insurance.pct, lang)})` : '';
  const hideZeroFigures = useNarrowBand();
  const asBand = compact && legs.length < 2 && !collectAtDoor;
  if (asBand) {
    return (
      <div
        data-testid="pos-totals-band"
        className="bg-white rounded-xl border border-slate-200 px-2.5 py-1 flex flex-wrap items-center gap-x-3 gap-y-1"
      >
        <div className="flex items-center gap-1.5">
          <label htmlFor="pos-discount" className="text-[13px] font-semibold text-slate-500 whitespace-nowrap">
            {t('discount')}
            <span className="text-slate-400"> — {L('الحد الأقصى', 'max')} {money(maxDiscount)}</span>
          </label>
          <input
            id="pos-discount"
            type="text"
            inputMode="decimal"
            value={invoiceDiscount}
            onFocus={(e) => e.target.select()}
            onChange={(e) => { const v = numOr(e.target.value); if (v !== null) setInvoiceDiscount(Math.max(0, v)); }}
            className={`w-20 px-2 py-1 rounded-lg border bg-white text-xs tabular-nums ${overCap || overSubtotal ? 'border-rose-400' : 'border-slate-200'}`}
          />
        </div>
        <div data-testid="pos-net-row" className="flex items-baseline gap-2">
          <span className="text-[13px] font-semibold text-slate-600">
            {insurance || walletFee > 0 ? L('المطلوب من العميل', 'Customer pays') : L('الصافي', 'Net')}
            {insurance && (
              <span
                data-testid="pos-insurance-note"
                title={coverText}
                aria-label={coverText}
                className="ms-1 text-[11px] font-semibold text-sky-800"
              >
                · {L('تغطية', 'Covered by')} {insurance.label} (<bdi dir="ltr">{formatPct(insurance.pct, lang)}</bdi>)
              </span>
            )}
          </span>
          <span className="text-lg font-black text-teal-700 tabular-nums whitespace-nowrap">{money(amountDue)}</span>
        </div>
        {setLegs && hasCart && (
          <button
            type="button"
            onClick={() => setLegs([{ method: paymentMethod, amount: '' }, { method: paymentMethod === 'cash' ? 'card' : 'cash', amount: '' }])}
            className="text-[13px] font-bold text-teal-700 cursor-pointer whitespace-nowrap"
            title={L('تقسيم الدفع على أكتر من وسيلة', 'Split payment across more than one method')}
          >
            {L('تقسيم الدفع', 'Split payment')}
          </button>
        )}
        {paymentMethod === 'credit' && hasCart && !selectedCustomer && (
          <p data-testid="credit-needs-customer" className="w-full text-[13px] font-bold text-rose-700">
            {L('البيع الآجل محتاج عميل مسجل: اختار العميل الأول.', 'A credit sale needs a registered customer: pick the customer first.')}
          </p>
        )}
        {paymentMethod === 'credit' && hasCart && selectedCustomer && (
          <p data-testid="credit-note" className="w-full text-[13px] font-bold text-amber-900">
            {L('المدفوع دلوقتي هو المقدم. الباقي يتحسب دين على العميل لحد ما يسدده.', 'What is paid now is the down payment. The rest goes on the customer account as debt.')}
          </p>
        )}
        <div className="ms-auto flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-[13px] text-slate-600">
          <span>{L('الإجمالي', 'Gross')} <bdi dir="ltr" className="tabular-nums font-semibold text-slate-800">{money(grossSubtotal)}</bdi></span>
          {(!hideZeroFigures || taxAmount !== 0) && (
            <span data-testid="pos-tax-row">{L('الضريبة', 'Tax')} ({formatPct(taxAmount > 0 ? taxRatePct : 0, lang)}) <bdi dir="ltr" className="tabular-nums font-semibold text-slate-800">{taxAmount > 0 ? '+' : ''}{money(taxAmount)}</bdi></span>
          )}
          {walletFee > 0 && (
            <span className="text-amber-700">{L('رسوم المحفظة', 'Wallet fee')} <bdi dir="ltr" className="tabular-nums font-semibold">+{money(walletFee)}</bdi></span>
          )}
          {(!hideZeroFigures || lineDiscounts + invoiceDiscount + loyaltyDiscount !== 0) && (
            <span className="text-emerald-700">{t('discount')} <bdi dir="ltr" className="tabular-nums font-semibold">-{money(lineDiscounts + invoiceDiscount + loyaltyDiscount)}</bdi></span>
          )}
        </div>
        {(overCap || overSubtotal) && (
          <div className="w-full text-[13px] font-semibold text-rose-600">
            {overSubtotal
              ? L('الخصم أكبر من قيمة الفاتورة', 'Discount is bigger than the invoice')
              : L(`الخصم ${formatPct(discountPct, lang)} أعلى من المسموح (${formatPct(cap, lang)}). محتاج موافقة صيدلي/مدير.`, `Discount ${formatPct(discountPct, lang)} is above your limit (${formatPct(cap, lang)}). A pharmacist/manager must approve.`)}
          </div>
        )}
        {selectedCustomer && selectedCustomer.loyalty_points > 0 && (
          <div className="w-full flex items-center gap-2 text-[13px] font-semibold text-teal-800">
            <span>{L(`نقاط الولاء: ${formatNum(selectedCustomer.loyalty_points, lang)}`, `Loyalty: ${selectedCustomer.loyalty_points} pts`)}</span>
            <input
              type="text"
              inputMode="numeric"
              value={redeemPoints}
              onChange={(e) => { const v = numOr(e.target.value); if (v !== null) setRedeemPoints(Math.min(selectedCustomer.loyalty_points, Math.max(0, Math.floor(v)))); }}
              className="w-16 px-2 py-0.5 rounded-lg border border-teal-300 bg-white text-xs"
            />
          </div>
        )}
      </div>
    );
  }
  return (
  <div className={`grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 ${compact ? 'gap-2' : 'gap-3'}`}>
    <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
      <div className={`bg-slate-100 text-xs font-bold text-slate-700 ${compact ? 'px-3 py-0' : 'px-4 py-2'}`}>{L('الخصم', 'Discount')}</div>
      <div className={`text-xs ${compact ? 'p-1.5 space-y-1' : 'p-3 space-y-2.5'}`}>
        <div>
          <label htmlFor="pos-discount" className="text-[11px] font-semibold text-slate-500">{t('discount')} ({L('ج.م', 'EGP')}) — {L('الحد الأقصى', 'max')} {money(maxDiscount)} ({formatPct(cap, lang)})</label>
          <input
            id="pos-discount"
            type="text"
            inputMode="decimal"
            value={invoiceDiscount}
            onFocus={(e) => e.target.select()}
            onChange={(e) => { const v = numOr(e.target.value); if (v !== null) setInvoiceDiscount(Math.max(0, v)); }}
            className={`w-full ${compact ? 'mt-1 px-2 py-1' : 'mt-1 px-2.5 py-2'} rounded-xl border bg-white text-xs ${overCap || overSubtotal ? 'border-rose-400' : 'border-slate-200'}`}
          />
          {(overCap || overSubtotal) && (
            <div className="mt-1 text-[11px] font-semibold text-rose-600">
              {overSubtotal
                ? L('الخصم أكبر من قيمة الفاتورة', 'Discount is bigger than the invoice')
                : L(`الخصم ${formatPct(discountPct, lang)} أعلى من المسموح (${formatPct(cap, lang)}). محتاج موافقة صيدلي/مدير.`, `Discount ${formatPct(discountPct, lang)} is above your limit (${formatPct(cap, lang)}). A pharmacist/manager must approve.`)}
            </div>
          )}
        </div>
        {selectedCustomer && selectedCustomer.loyalty_points > 0 && (
          <div className="flex items-center justify-between px-3 py-2 rounded-xl bg-teal-50 border border-teal-200">
            <span className="text-teal-800 font-semibold">{L(`نقاط الولاء: ${formatNum(selectedCustomer.loyalty_points, lang)}`, `Loyalty: ${selectedCustomer.loyalty_points} pts`)}</span>
            <input
              type="text"
              inputMode="numeric"
              value={redeemPoints}
              onChange={(e) => { const v = numOr(e.target.value); if (v !== null) setRedeemPoints(Math.min(selectedCustomer.loyalty_points, Math.max(0, Math.floor(v)))); }}
              className="w-20 px-2 py-1 rounded-lg border border-teal-300 bg-white text-xs"
            />
          </div>
        )}
      </div>
    </div>
  
    <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
      <div className={`bg-slate-100 text-xs font-bold text-slate-700 ${compact ? 'px-3 py-1' : 'px-4 py-2'}`}>{L('تفاصيل الدفع', 'Payment')}</div>
      <div className={compact ? 'p-1.5 space-y-1' : 'p-3 space-y-2.5'}>
        {collectAtDoor && (
          <p data-testid="door-note" className="rounded-xl bg-amber-50 border border-amber-200 p-3 text-xs font-bold text-amber-900">
            {L('الدفع عند التسليم: السائق هيحصّل ', 'Pay on delivery: the driver collects ')}<bdi dir="ltr" className="tabular-nums">{money(amountDue)}</bdi>{L(' كاش من العميل. مفيش دفع على الكاشير دلوقتي.', ' in cash at the door. Nothing is paid at the till now.')}
          </p>
        )}
        <div className={collectAtDoor ? 'hidden' : 'space-y-2.5'}>
        {legs.length < 2 && (
          <p className="text-[11px] text-slate-600" data-testid="pos-method-summary">
            {L('طريقة الدفع', 'Payment method')}: <b className="text-slate-800">{L(PAY_LABELS[paymentMethod].ar, PAY_LABELS[paymentMethod].en)}</b>
            <span className="text-slate-400"> — {L('تتغير من شريط الدفع تحت', 'change it in the tender bar below')}</span>
          </p>
        )}
        {paymentMethod === 'credit' && hasCart && !selectedCustomer && (
          <p data-testid="credit-needs-customer" className="rounded-xl bg-rose-50 border border-rose-200 p-2 text-[11px] font-bold text-rose-700">
            {L('البيع الآجل محتاج عميل مسجل: اختار العميل الأول.', 'A credit sale needs a registered customer: pick the customer first.')}
          </p>
        )}
        {paymentMethod === 'credit' && hasCart && selectedCustomer && (
          <p data-testid="credit-note" className="rounded-xl bg-amber-50 border border-amber-200 p-2 text-[11px] font-bold text-amber-900">
            {L('المدفوع دلوقتي هو المقدم. الباقي يتحسب دين على العميل لحد ما يسدده.', 'What is paid now is the down payment. The rest goes on the customer account as debt.')}
          </p>
        )}
        {setLegs && legs.length >= 2 && <POSSplitPayments legs={legs} setLegs={setLegs} amountDue={amountDue} />}
        {setLegs && legs.length < 2 && hasCart && (
          <button type="button" onClick={() => setLegs([{ method: paymentMethod, amount: '' }, { method: paymentMethod === 'cash' ? 'card' : 'cash', amount: '' }])}
            className="text-[11px] font-bold text-teal-700 cursor-pointer">{L('تقسيم الدفع على أكتر من وسيلة', 'Split payment')}</button>
        )}
        {legs.length < 2 && !compact && <div>
          {paymentMethod === 'cash' && hasCart && (
            <div className="flex flex-wrap gap-1 mt-1.5">
              <button
                type="button"
                onClick={() => setAmountPaid(String(amountDue))}
                className="px-2 py-0.5 rounded-md bg-teal-50 hover:bg-teal-100 border border-teal-200 text-teal-800 text-[10px] font-bold cursor-pointer"
              >
                {L('بالضبط', 'Exact')}
              </button>
              {[50, 100, 200, 500].map((note) => (
                <button
                  key={note}
                  type="button"
                  onClick={() => setAmountPaid(String(note))}
                  className="px-2 py-0.5 rounded-md bg-slate-100 hover:bg-slate-200 text-slate-700 text-[10px] font-bold tabular-nums cursor-pointer"
                >
                  {note}
                </button>
              ))}
            </div>
          )}
        </div>}
        {/* change and remaining are in the tender bar, beside the amount the cashier types: one number, one place */}
        </div>
      </div>
    </div>
  
    <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden flex flex-col md:col-span-2 xl:col-span-1">
      <div className={`bg-slate-100 text-xs font-bold text-slate-700 ${compact ? 'px-3 py-1' : 'px-4 py-2'}`}>{L('الإجماليات', 'Totals')}</div>
      <div className={`text-xs flex-1 ${compact ? 'p-1.5 space-y-1' : 'p-3 space-y-1.5'}`}>
        {compact ? (
          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-[11px] text-slate-600">
            <span>{L('الإجمالي', 'Gross total')} <bdi dir="ltr" className="tabular-nums font-semibold text-slate-800">{money(grossSubtotal)}</bdi></span>
            <span data-testid="pos-tax-row">{L('الضريبة', 'Tax')} ({formatPct(taxAmount > 0 ? taxRatePct : 0, lang)}) <bdi dir="ltr" className="tabular-nums font-semibold text-slate-800">{taxAmount > 0 ? '+' : ''}{money(taxAmount)}</bdi></span>
            {walletFee > 0 && (
              <span className="text-amber-700">{L('رسوم المحفظة', 'Wallet fee')} <bdi dir="ltr" className="tabular-nums font-semibold">+{money(walletFee)}</bdi></span>
            )}
            <span className="text-emerald-700">{t('discount')} <bdi dir="ltr" className="tabular-nums font-semibold">-{money(lineDiscounts + invoiceDiscount + loyaltyDiscount)}</bdi></span>
          </div>
        ) : (
          <>
        <div className="flex justify-between text-slate-600"><span>{L('الإجمالي', 'Gross total')}</span><span>{money(grossSubtotal)}</span></div>
        {!(taxAmount > 0) && <div className="flex justify-between text-slate-600"><span>{L('الضريبة', 'Tax')} ({formatPct(0, lang)})</span><span>{money(0)}</span></div>}
        <div className="flex justify-between text-emerald-700 font-semibold"><span>{t('discount')}</span><span>-{money(lineDiscounts + invoiceDiscount + loyaltyDiscount)}</span></div>
        {taxAmount > 0 && (
          <div data-testid="pos-tax-row" className="flex justify-between text-slate-600 font-semibold"><span>{L(`الضريبة (${formatPct(taxRatePct, lang)})`, `Tax (${formatPct(taxRatePct, lang)})`)}</span><span>+{money(taxAmount)}</span></div>
        )}
        {walletFee > 0 && (
          <div className="flex justify-between text-amber-700 font-semibold"><span>{L(`رسوم المحفظة (${formatPct(walletFeePct, lang)})`, `Wallet fee (${formatPct(walletFeePct, lang)})`)}</span><span>+{money(walletFee)}</span></div>
        )}
          </>
        )}
        {/* One figure, one label: the cover rides on the net row's own label instead of taking a row of its own, so
            the card still ends on the number the cashier quotes and nothing is pushed below the fold (#1503). */}
        <div data-testid="pos-net-row" className={`flex items-baseline justify-between gap-2 text-base font-extrabold text-slate-900 border-t border-slate-200 ${compact ? 'pt-1' : 'pt-1.5'}`}>
          <span className="min-w-0 flex flex-wrap items-baseline gap-x-1">
            <span>{insurance ? L('الإجمالي المستحق', 'Customer pays') : walletFee > 0 ? L('المطلوب من العميل', 'Customer pays') : L('الصافي', 'Net')}</span>
            {insurance && (
              // the note is an echo: the picker line above carries the full insurer name, so on the short register
              // it clamps to two lines and the whole text stays reachable in title and aria-label (#2535)
              <span
                data-testid="pos-insurance-note"
                title={compact ? coverText : undefined}
                aria-label={compact ? coverText : undefined}
                style={compact ? { display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' } : undefined}
                className="min-w-0 text-[10px] font-semibold text-sky-800"
              >
                · {L('تغطية', 'Covered by')} {insurance.label} (<bdi dir="ltr">{formatPct(insurance.pct, lang)}</bdi>)
              </span>
            )}
          </span>
          <span className="text-teal-700 whitespace-nowrap">{money(amountDue)}</span>
        </div>
      </div>
    </div>
  </div>
  );
};

/**
 * The tender bar: what is due, the field the cashier types into, the change and the pay action, in one row.
 * It sits outside the scrolling part of the register, so the money controls are on screen at every window size
 * while the discount, the methods and the breakdown scroll above it.
 */
export const POSTenderBar: React.FC<Props> = ({
  selectedCustomer, paymentMethod, setPaymentMethod, amountPaid, setAmountPaid, paidRef, hasCart, amountDue, changeDue, underpaid, diff, walletFee, blocked, submitting, onComplete, legs = [], collectAtDoor = false,
}) => {
  const { lang, t, money } = useApp();
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);
  // The bar publishes how far its top edge is from the screen bottom so the toast stack can sit above it instead of on it (#1851): the change due is
  // read here, at the moment money changes hands, and a refusal toast is exactly when it must stay visible.
  const barRef = React.useRef<HTMLDivElement | null>(null);
  React.useEffect(() => {
    const el = barRef.current;
    if (!el) return undefined;
    // the distance from the bottom of the screen to the bar's top edge, not the bar's own height: the bar is sticky
    // inside a padded column, so the two differ and a stack lifted by the height alone would still sit on it
    const apply = () => document.documentElement.style.setProperty('--tender-bar-h', `${Math.max(0, Math.ceil(window.innerHeight - el.getBoundingClientRect().top))}px`);
    apply();
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(apply) : null;
    ro?.observe(el);
    window.addEventListener('resize', apply);
    window.addEventListener('scroll', apply, true);
    return () => {
      ro?.disconnect();
      window.removeEventListener('resize', apply);
      window.removeEventListener('scroll', apply, true);
      document.documentElement.style.removeProperty('--tender-bar-h');
    };
  }, []);
  return (
<div ref={barRef} className="sticky bottom-0 z-20 mt-3 shrink-0 rounded-2xl border border-slate-300 bg-white shadow-lg px-3 py-2 flex flex-wrap items-center gap-x-3 gap-y-1.5">
      <div className="min-w-[86px]">
        <div className="text-[10px] font-semibold text-slate-500">{walletFee > 0 ? L('المطلوب من العميل', 'Customer pays') : L('الصافي', 'Net')}</div>
        <div className="text-lg font-black text-teal-700 tabular-nums leading-tight">{money(amountDue)}</div>
      </div>
      {!collectAtDoor && legs.length < 2 && (
        <div className="flex flex-col gap-1">
          <div className="flex flex-wrap items-center gap-1" data-testid="pos-pay-methods">
            {(Object.keys(PAY_LABELS) as Pay[]).map((pm) => (
              <button
                key={pm}
                type="button"
                onClick={() => setPaymentMethod(pm)}
                className={`inline-flex items-center justify-center min-h-[44px] px-3 py-2 rounded-lg text-sm font-bold border transition cursor-pointer whitespace-nowrap ${paymentMethod === pm ? 'bg-teal-700 text-white border-teal-700' : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-50'}`}
              >
                {L(PAY_LABELS[pm].ar, PAY_LABELS[pm].en)}
              </button>
            ))}
          </div>
          {/* What the account already stands at, before this sale is rung: a cashier can otherwise extend credit all
              day without ever seeing the balance he is adding to (#1473). It sits directly under the آجل button, in
              the tender bar, because that is where the credit decision is made and the bar is pinned to the bottom of
              the screen - so the number is on screen at 1366x768 without scrolling. */}
          {paymentMethod === 'credit' && selectedCustomer && selectedCustomer.debt_balance != null && (
            <div className="flex items-center gap-2 rounded-lg bg-rose-50 border border-rose-200 px-2 py-1 text-[11px] font-bold text-rose-700" data-testid="customer-debt">
              <span>{L('عليه دلوقتي', 'Owes now')}</span>
              <span className="tabular-nums">
                {money(Number(selectedCustomer.debt_balance))}
                {selectedCustomer.credit_limit != null
                  ? ` · ${L('حد الائتمان', 'Credit limit')} ${money(Number(selectedCustomer.credit_limit))}`
                  : ''}
              </span>
            </div>
          )}
        </div>
      )}
      {legs.length < 2 && (
        <div className="flex-1 min-w-[110px]">
          <label htmlFor="pos-amount-paid" className="text-[10px] font-semibold text-slate-500">{t('amountPaid')} (F4)</label>
          <input
            id="pos-amount-paid"
            ref={paidRef}
            type="text"
            inputMode="decimal"
            value={amountPaid}
            placeholder={hasCart ? (paymentMethod === 'credit' ? '0' : String(amountDue)) : ''}
            onChange={(e) => setAmountPaid(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') onComplete(); }}
            className="w-full px-2.5 py-1 rounded-xl border border-slate-300 bg-white text-base font-extrabold text-emerald-700"
          />
        </div>
      )}
      <div className="min-w-[64px] text-end">
        <div className="text-[10px] font-semibold text-slate-500">{t('changeDue')}</div>
        <div className="text-sm font-extrabold text-emerald-700 tabular-nums">{hasCart ? money(changeDue) : '—'}</div>
      </div>
      {hasCart && underpaid && (
        <div className="min-w-[64px] text-end">
          <div className="text-[10px] font-semibold text-slate-500">{paymentMethod === 'credit' ? L('هيترحّل على حساب العميل', 'On the customer account') : L('المتبقي', 'Remaining')}</div>
          <div className="text-sm font-extrabold text-rose-700 tabular-nums">{money(-diff)}</div>
        </div>
      )}
      <button
        disabled={blocked}
        onClick={onComplete}
        className="py-2.5 px-4 rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white font-bold text-sm flex items-center justify-center gap-2 shadow-md transition cursor-pointer"
      >
        {submitting ? <Loader2 className="w-4 h-4 animate-spin" /> : <CheckCircle2 className="w-4 h-4" />}
        {submitting ? L('جاري الحفظ...', 'Saving...') : `${t('completeSale')} (F9)`}
      </button>
    </div>
  );
};

/** Both halves, for a caller that wants the panel whole. The register renders them apart so the bar can stay put. */
export const POSTotalsPanel: React.FC<Props> = (props) => (
  <>
    <POSTotalsCards {...props} />
    <POSTenderBar {...props} />
  </>
);

import React, { useEffect, useState } from 'react';
import { Printer } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatMonth } from '@/shared/i18n/dateFormat';
import { localIsoMonth } from '@/shared/i18n/localDate';
import { formatNum } from '@/shared/i18n/i18n';
import { printPage } from '@/shared/lib/print';
import { isOwnerRole } from '@/shared/lib/roles';
import { LoadError } from '@/shared/ui/LoadError';
import { MonthField } from '@/shared/ui/MonthField';

/**
 * The monthly VAT return (#2077): the paper a pharmacy hands the tax authority.
 *
 * The figures are read from `/api/reports/vat`, the one endpoint that is already reconciled to the ledger to the
 * piastre (a closed month nets 0.00 against account 2100). This screen adds no arithmetic of its own - it prints
 * what the server computed, line by line, so the paper and the books cannot drift apart. The return is filed
 * every month in Egypt, so a month that cannot be read or printed is a legal problem, not a missing feature.
 *
 * Two things the return must never do quietly (#2076):
 *  - print taxable sales with no tax collected on them. That is a wrong tax rate in the settings, and a zero
 *    there is not "no tax due", it is an incomplete return;
 *  - print a zero input VAT on a month where the pharmacy bought stock. The net due would then be overstated by
 *    the suppliers' tax, and the owner would pay it.
 *
 * The sheet is one `.print-area`, so the browser prints the document and nothing of the app around it (see
 * index.css). The screen shows that same sheet, which is what makes the print button honest.
 */

type VatDay = {
  date: string;
  taxable_sales: number;
  gross_taxable_sales?: number | null;
  exempt_sales: number;
  zero_rated_sales: number;
  tax_collected: number;
  tax_refunded: number;
  net_tax: number;
};

type Vat = {
  month: string;
  date_from: string;
  date_to: string;
  taxable_sales: number;
  // the same base before the month's returns; `gross_taxable_sales - refunded_sales == taxable_sales` (#2267).
  // Optional because a backend that predates it does not send it, and the sheet must then say less, not lie.
  gross_taxable_sales?: number | null;
  exempt_sales: number;
  zero_rated_sales: number;
  refunded_sales: number;
  net_taxable_sales: number;
  tax_collected: number;
  tax_refunded: number;
  net_tax_due: number;
  input_vat_recorded: boolean;
  // `null` when no purchase was recorded for the month at all: an unentered figure, not a zero (#2281)
  input_vat: number | null;
  // why the input VAT is zero, named by the server: not_recorded / no_tax_entered / wiped_by_credit_notes (#2281)
  input_vat_zero_reason?: string | null;
  supplier_credit_notes?: number;
  // `null` when the input VAT is unrecorded: a payable netted against purchases nobody entered is not a figure
  net_vat_payable: number | null;
  // the shop rate the tax was charged at, and the refunds no treatment bucket holds. Absent on a server build that
  // predates them, and then the sheet says the check did not run rather than guessing a rate (#2210).
  tax_rate?: number | null;
  // why the rate is what it is: a month sold at one rate, at several, or with lines that carry no stored rate (#2160)
  tax_rate_reason?: string | null;
  tax_rates_seen?: number[];
  // taxable lines with no stored rate, and their net: the sheet prints both, because a count alone does not say how
  // much of the base is unexplained (#2160)
  lines_without_rate?: number;
  lines_without_rate_net?: number | null;
  refund_gap?: number;
  // what the close froze for this month beside what it computes to today; `null` (or absent on an older server) when
  // the month is not closed (#1889)
  closed?: VatClosed | null;
  days: VatDay[];
};

// One figure of a closed month, frozen beside today's (#1889). `comparable` is false for a figure the close never
// stored - `frozen` is then null, and the sheet prints that it cannot compare rather than a difference of 0.00.
type VatClosedFigure = {
  key: string;
  frozen: number | null;
  today: number | null;
  difference: number | null;
  comparable: boolean;
  reason: string | null;
};

type VatClosed = { month: string; closed_on: string | null; figures: VatClosedFigure[] };

type PeriodClose = { month: string; closed_at: string | null };

const th = 'px-3 py-2 text-start text-xs font-bold text-slate-500 whitespace-nowrap';
const td = 'px-3 py-1.5 text-xs tabular-nums whitespace-nowrap';

/**
 * A figure the server sent, or null when it did not send one. Absence is not zero (#2210): a missing field means the
 * check that would have used it never ran, and `Number(x) || 0` turns "not checked" into "nothing to report" on a
 * paper that goes to the tax authority.
 */
const sentNumber = (v: number | null | undefined): number | null =>
  v === null || v === undefined || !Number.isFinite(Number(v)) ? null : Number(v);

/** Monthly VAT return for the owner: pick a month, read the return, print it on A4. */
export const VatReturnPanel: React.FC = () => {
  const { user, lang, money, pick, branches, selectedBranchId } = useApp();
  const closedFigureLabel = (key: string) => (key === 'output_vat'
    ? pick('Output VAT', 'ضريبة المخرجات')
    : key === 'input_vat'
      ? pick('Input VAT', 'ضريبة المدخلات')
      : pick('Net VAT payable', 'صافي الضريبة المستحقة'));
  const ar = lang === 'ar';
  const owner = isOwnerRole(user?.role);
  const [month, setMonth] = useState(() => localIsoMonth());
  const [vat, setVat] = useState<Vat | null>(null);
  const [err, setErr] = useState('');
  const [tick, setTick] = useState(0);
  // the months the owner closed; null while unknown or when the read failed, so an unread list never claims "open"
  const [periods, setPeriods] = useState<PeriodClose[] | null>(null);
  // what was bought this month, on the supplier statement's basis; null = not known (the read failed)
  const [purchased, setPurchased] = useState<number | null>(null);

  useEffect(() => {
    if (!owner || !month) return;
    const qs = new URLSearchParams({ month });
    if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
    const ctl = new AbortController();
    setErr('');
    apiRequest<Vat>(`/api/reports/vat?${qs.toString()}`, { signal: ctl.signal })
      .then((d) => setVat(d))
      .catch((e: any) => {
        if (e?.name === 'AbortError') return;
        setVat(null);
        setErr(e?.message || pick('Could not load the VAT return.', 'تعذر تحميل الإقرار.'));
      });
    return () => ctl.abort();
  }, [owner, month, selectedBranchId, tick]);

  useEffect(() => {
    if (!owner) return;
    const ctl = new AbortController();
    apiRequest<PeriodClose[]>('/api/ledger/periods', { signal: ctl.signal })
      .then((rows) => setPeriods(Array.isArray(rows) ? rows : []))
      .catch((e: any) => { if (e?.name !== 'AbortError') setPeriods(null); });
    return () => ctl.abort();
  }, [owner, tick]);

  // Purchases of the same month, from the report that already exists for it: the return itself says only whether
  // any input VAT was entered, and "zero because nobody entered it" is a different message from "zero because
  // nothing was bought".
  useEffect(() => {
    if (!owner || !vat) return;
    const ctl = new AbortController();
    const qs = new URLSearchParams({ date_from: vat.date_from, date_to: vat.date_to });
    setPurchased(null);
    apiRequest<any>(`/api/reports/purchases-by-supplier?${qs.toString()}`, { signal: ctl.signal })
      .then((d) => setPurchased(sentNumber(d?.totals?.purchased)))
      .catch((e: any) => { if (e?.name !== 'AbortError') setPurchased(null); });
    return () => ctl.abort();
  }, [owner, vat?.date_from, vat?.date_to]);

  if (!owner) return null;

  const branch = selectedBranchId ? branches.find((b) => b.id === selectedBranchId) : null;
  const branchLabel = branch ? pick(branch.name_en, branch.name_ar) : pick('All branches', 'جميع الفروع');
  const closeRow = periods?.find((r) => r.month === month) || null;
  const periodsKnown = periods !== null;
  // A close row with no date is a close that did not finish: the books say the month was being closed, not that it
  // was. A VAT return may not print "closed" on that, so the date is the condition, not the row's existence (#2210).
  const closed = closeRow && closeRow.closed_at ? closeRow : null;
  const closeUndated = !!closeRow && !closeRow.closed_at;
  const shown = vat && vat.month === month ? vat : null;

  // A reference an accountant can quote on the phone: it names the month and the branch and never changes for the
  // same return, so a reprint and the filed copy carry the same number. Printed in Latin digits on purpose - it is an
  // identifier to be copied, not an amount, the way a supplier's document number prints.
  const reference = `VAT-${shown?.month || month}-${branch ? branch.code || `B${branch.id}` : 'ALL'}`;

  const taxRateBroken = !!shown && shown.taxable_sales > 0 && shown.tax_collected === 0;
  // Zero input VAT has three causes and the sheet may not pick one of them (#2281): no purchase recorded at all (a
  // gap), the month's orders recorded with no tax on them, or the supplier's credit notes taking the tax back. The
  // server names the cause; the sheet prints the cause it was given and never a guess from the value. A server that
  // sends no reason leaves the sheet saying only what it can see: the figure is zero and nothing explains it.
  const inputReason = shown?.input_vat_zero_reason ?? null;
  const noteCount = shown?.supplier_credit_notes ?? 0;
  const inputVatMissing = !!shown && (inputReason === 'not_recorded'
    || (inputReason === null && (shown.input_vat === null || (shown.input_vat === 0 && !shown.input_vat_recorded))));
  const inputVatNoTax = inputReason === 'no_tax_entered';
  const inputVatWiped = inputReason === 'wiped_by_credit_notes' && noteCount > 0;
  const boughtSomething = purchased !== null && purchased > 0;
  const showInputWarning = inputVatMissing && (purchased === null || boughtSomething);

  // The paper closes on its own three lines and on nothing else: the net output tax it prints is the tax collected
  // less the tax given back on returns. No rate, no base, no tolerance - a month sold at several rates, or at 99.95 a
  // line, still has to satisfy this, and a return that does not cannot be filed (#2266). The half piastre is float
  // hygiene on two server figures, not a tolerance on the arithmetic.
  const netTaxExpected = shown ? Math.round((shown.tax_collected - shown.tax_refunded) * 100) / 100 : null;
  // A gross that does not equal the net plus the returns is a figure to withhold, not to print: the paper would then
  // show three lines that do not add up, which is worse than showing two (#2267).
  const grossSent = shown ? sentNumber(shown.gross_taxable_sales) : null;
  const grossOk = grossSent !== null && shown !== null
    && Math.abs(grossSent - (shown.taxable_sales + shown.refunded_sales)) <= 0.005;
  const grossTaxable = grossOk ? grossSent : null;
  const closingBroken = !!shown && netTaxExpected !== null && Math.abs(shown.net_tax_due - netTaxExpected) > 0.005;
  // refunds the server could not place in any treatment: they are in none of the sales figures, so the paper says so
  const refundGap = shown ? sentNumber(shown.refund_gap) : null;
  const refundUnchecked = !!shown && refundGap === null;
  // A month that sold at more than one rate cannot be re-derived from one rate, so the paper names the rates it used
  // (#2160). The server sends the rates it saw and says why the single rate is null.
  const ratesSeen = shown && Array.isArray(shown.tax_rates_seen)
    ? shown.tax_rates_seen.filter((r) => Number.isFinite(Number(r))).map(Number)
    : [];
  // the base that carries no rate at all, whatever the server's reason for it: `rate_not_stored`, `multiple_rates` or
  // anything else. The reason explains the single rate; it does not decide whether this line prints (#2160).
  const withoutRate = shown?.lines_without_rate ?? 0;
  const withoutRateNet = shown ? sentNumber(shown.lines_without_rate_net) : null;
  const multiRate = !!shown && (shown.tax_rate_reason === 'multiple_rates' || ratesSeen.length > 1);

  const split = !!shown && (shown.exempt_sales !== 0 || shown.zero_rated_sales !== 0);
  const refundable = !!shown && shown.net_vat_payable !== null && shown.net_vat_payable < 0;
  // null stays null all the way to the paper: a payable netted against purchases nobody entered is not a figure
  const netFigure = shown && shown.net_vat_payable !== null
    ? (refundable ? Math.abs(shown.net_vat_payable) : shown.net_vat_payable)
    : null;

  const notRecorded = (
    <span className="text-xs font-bold text-amber-700" data-testid="vat-not-recorded">
      {pick('Not recorded', 'غير مسجل')}
    </span>
  );

  const line = (label: string, value: number | null, opts: { strong?: boolean; tone?: string; testId?: string } = {}) => (
    <tr data-testid={opts.testId} className={opts.strong ? 'bg-slate-50 font-bold' : ''}>
      <td className={`px-3 py-2 text-start ${opts.strong ? '' : 'text-slate-700'}`}>{label}</td>
      {/* a figure nobody entered prints as "not recorded", never as 0.00: a zero is a fact and this is not one (#2281) */}
      <td className={`px-3 py-2 text-end ${opts.tone || ''}`}>
        {value === null ? notRecorded : <span className="amount tabular-nums">{money(value)}</span>}
      </td>
    </tr>
  );

  return (
    <section
      className="bg-white rounded-2xl border border-slate-200 overflow-hidden"
      aria-label={pick('Monthly VAT return', 'إقرار ضريبة القيمة المضافة الشهري')}
      data-testid="vat-return-panel"
    >
      <div className="p-5 border-b border-slate-100 flex flex-wrap items-center justify-between gap-3 print:hidden">
        <div>
          <h3 className="font-bold text-slate-900">{pick('Monthly VAT return', 'إقرار ضريبة القيمة المضافة')}</h3>
          <p className="text-xs text-slate-500">
            {pick(
              'What the pharmacy files for the month: tax collected on sales, tax on purchases, and the net due or refundable.',
              'اللي الصيدلية بتقدمه للمصلحة عن الشهر: الضريبة المحصلة على المبيعات، وضريبة المشتريات، والصافي المستحق أو المسترد.',
            )}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {closed && (
            <span className="px-2.5 py-1 rounded-lg bg-slate-100 text-slate-700 text-xs font-bold" data-testid="vat-month-closed">
              {pick('Month closed', 'شهر مقفول')}
            </span>
          )}
          {closeUndated && (
            <span className="px-2.5 py-1 rounded-lg bg-amber-50 text-amber-800 text-xs font-bold" data-testid="vat-month-close-undated">
              {pick('Close with no date: not closed', 'إقفال من غير تاريخ: مش مقفول')}
            </span>
          )}
          {periodsKnown && !closeRow && (
            <span className="px-2.5 py-1 rounded-lg bg-emerald-50 text-emerald-800 text-xs font-bold" data-testid="vat-month-open">
              {pick('Month open', 'شهر مفتوح')}
            </span>
          )}
          <MonthField
            ariaLabel={pick('Month', 'الشهر')}
            value={month}
            onChange={(v) => v && setMonth(v)}
            className="px-3 py-2 rounded-xl border border-slate-200 text-xs"
            data-testid="vat-month"
          />
          <button
            type="button"
            onClick={() => printPage(lang)}
            disabled={!shown}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 min-h-10 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer disabled:opacity-50"
            data-testid="vat-print"
          >
            <Printer className="w-4 h-4" />
            {pick('Print A4', 'طباعة A4')}
          </button>
        </div>
      </div>

      {err && <div className="p-5"><LoadError onRetry={() => setTick((t) => t + 1)} label={err} /></div>}

      {shown && (
        <div
          className="print-area print-sheet a4-slip mx-auto w-full bg-white p-5 text-xs space-y-3 text-slate-800"
          dir={ar ? 'rtl' : 'ltr'}
          data-testid="vat-print-sheet"
        >
          <div className="text-center font-extrabold text-base">{pick('Value Added Tax return', 'إقرار ضريبة القيمة المضافة')}</div>
          <div className="text-center text-slate-700 font-bold">{branchLabel}</div>
          <div className="text-center text-slate-600" data-testid="vat-sheet-month">
            {pick('For the month of', 'عن شهر')} {formatMonth(shown.month, lang)}
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 border-y border-dashed border-slate-300 py-2 text-slate-600">
            <span data-testid="vat-sheet-reference">
              {pick('Reference', 'الرقم المرجعي')}: <b dir="ltr" className="font-mono">{reference}</b>
            </span>
            <span data-testid="vat-sheet-printed">
              {pick('Printed on', 'تاريخ الطباعة')}: {formatDate(new Date().toISOString(), lang, true)}
            </span>
          </div>

          {closed && (
            <div className="text-slate-600" data-testid="vat-sheet-closed">
              {pick('This accounting month is closed in the books', 'هذا الشهر مقفول في الدفاتر')}
              {` — ${formatDate(closed.closed_at as string, lang)}`}
            </div>
          )}

          {shown?.closed && (
            <div className="space-y-1 border-t border-dashed border-slate-300 pt-2" data-testid="vat-closed-compare">
              <div className="font-bold text-slate-700">
                {pick(
                  "Closed month: what it was closed with, against today's calculation",
                  'شهر مقفول: الأرقام اللي اتقفل بيها مقابل حساب النهارده',
                )}
                {shown.closed.closed_on ? ` — ${formatDate(shown.closed.closed_on, lang)}` : ''}
              </div>
              {shown.closed.figures.map((f) => (
                <div
                  key={f.key}
                  className={f.comparable && f.difference !== null && f.difference !== 0 ? 'text-rose-900 font-bold' : 'text-slate-700'}
                  data-testid={`vat-closed-${f.key}`}
                >
                  <b>{closedFigureLabel(f.key)}</b>
                  {f.comparable && f.frozen !== null && f.today !== null && f.difference !== null ? (
                    ` — ${pick('closed with', 'اتقفل بـ')} ${money(f.frozen)} · ${pick('today', 'النهارده')} ${money(f.today)} · ${pick('difference', 'الفرق')} ${money(f.difference)}`
                  ) : (
                    <>
                      {f.reason === 'branch_view'
                        ? ` — ${pick('the close is for the whole shop, so a branch view cannot be compared to it', 'الإقفال على مستوى الصيدلية كلها، فمينفعش نقارن بيه أرقام فرع')}`
                        : ` — ${pick('Not frozen at close, cannot be compared', 'مش مجمّد وقت الإقفال، مينفعش نقارنه')}`}
                      {f.today !== null ? ` (${pick('today it computes to', 'النهارده بيطلع')} ${money(f.today)})` : ''}
                    </>
                  )}
                </div>
              ))}
            </div>
          )}

          {closeUndated && (
            <div className="text-amber-900" data-testid="vat-sheet-close-undated">
              {pick(
                'A close is recorded for this month with no date on it, so the month is not closed: this return is not a closed month.',
                'يوجد إقفال مسجل لهذا الشهر دون تاريخ، ولا يُحسب الشهر مقفولًا إلا بتاريخ الإقفال.',
              )}
            </div>
          )}

          {withoutRate > 0 && shown && (
            <div className="text-slate-700" data-testid="vat-lines-without-rate">
              {pick(
                `${formatNum(withoutRate, lang)} taxable line${withoutRate === 1 ? '' : 's'} carry no tax rate at all${withoutRateNet === null ? ', and the server did not send their net' : `, and their net is ${money(withoutRateNet)}`}.`,
                `${formatNum(withoutRate, lang)} سطر خاضع بدون نسبة ضريبة مسجّلة${withoutRateNet === null ? '' : `، وصافيها ${money(withoutRateNet)}`}.`,
              )}
            </div>
          )}

          {multiRate && (
            <div className="text-slate-700" data-testid="vat-rates-seen">
              {pick(
                `This month sold at more than one tax rate (${ratesSeen.join('%, ')}%), so the figures below are the sum over all of them.`,
                `هذا الشهر جمع مبيعات بأكثر من نسبة ضريبة (${ratesSeen.join('٪، ')}٪)، فالأرقام أدناه مجموع كل النسب.`,
              )}
            </div>
          )}

          {taxRateBroken && shown && (
            <div className="vat-warning rounded-xl border border-rose-300 bg-rose-50 p-3 text-rose-900 space-y-1" data-testid="vat-warning-tax-rate">
              <div className="font-bold">
                {pick('The tax rate is not set: this return is incomplete', 'نسبة الضريبة غير مضبوطة: هذا الإقرار ناقص')}
              </div>
              <div>
                {pick(
                  `Taxable sales of ${money(shown.taxable_sales)} and no tax collected on them. A taxable sale that collected nothing means the tax rate in Settings is not set, so the return must not be filed as it is.`,
                  `مبيعات خاضعة للضريبة بمبلغ ${money(shown.taxable_sales)} ولم تُحصَّل عليها ضريبة. وهذا يعني أن نسبة الضريبة في الإعدادات غير مضبوطة، ولا يمكن تقديم هذا الإقرار بهذه الصورة.`,
                )}
              </div>
              <div className="text-rose-800">
                {pick('Set the tax rate in Settings, then sell the month again before filing.', 'اضبط نسبة الضريبة في الإعدادات، ثم راجع الشهر قبل التقديم.')}
              </div>
            </div>
          )}

          {showInputWarning && shown && (
            <div className="vat-warning-caution rounded-xl border border-amber-300 bg-amber-50 p-3 text-amber-900 space-y-1" data-testid="vat-warning-input">
              <div className="font-bold">
                {pick('No input VAT on this month’s purchases', 'لا توجد ضريبة مدخلات مسجلة على مشتريات الشهر')}
              </div>
              <div>
                {boughtSomething
                  ? pick(
                    `You received ${money(purchased)} of stock from suppliers this month and none of it carries input VAT, so the net due below is higher than it should be by the suppliers' tax.`,
                    `استُلمت مشتريات بقيمة ${money(purchased)} خلال الشهر ولم تُسجَّل عليها ضريبة مدخلات، لذا فإن الصافي المستحق أدناه أعلى من حقيقته بمقدار ضريبة الموردين.`,
                  )
                  : pick(
                    'No input VAT was entered for this month. If supplier invoices arrived, record their tax on the purchase orders, otherwise the net due below is higher than it should be.',
                    'لم تُسجَّل ضريبة مدخلات عن هذا الشهر. إذا وردت فواتير موردين، فسجِّل ضريبتها على أوامر الشراء، وإلا فإن الصافي المستحق أدناه أعلى من حقيقته.',
                  )}
              </div>
            </div>
          )}

          {closingBroken && shown && netTaxExpected !== null && (
            <div className="vat-warning rounded-xl border border-rose-300 bg-rose-50 p-3 text-rose-900 space-y-1" data-testid="vat-warning-not-closed">
              <div className="font-bold">
                {pick('This return does not close: do not file it', 'الإقرار غير مغلق: لا يُقدَّم')}
              </div>
              <div>
                {pick(
                  `Net output tax is ${money(shown.net_tax_due)}, but the tax collected of ${money(shown.tax_collected)} less the ${money(shown.tax_refunded)} given back on returns is ${money(netTaxExpected)}. The three lines do not add up, so the figures above cannot be filed as they are.`,
                  `صافي ضريبة المخرجات ${money(shown.net_tax_due)}، بينما ضريبة محصلة ${money(shown.tax_collected)} ناقص ${money(shown.tax_refunded)} مرتجعة تساوي ${money(netTaxExpected)}. السطور الثلاثة لا تتطابق، فلا يمكن تقديم الأرقام أعلاه بهذه الصورة.`,
                )}
              </div>
              <div className="text-rose-800">
                {pick('Read the month again; if the three lines still do not add up, the return and the ledger disagree.', 'أعد قراءة الشهر، وإن لم تتطابق السطور الثلاثة فبين الإقرار والدفاتر فرق.')}
              </div>
            </div>
          )}

          {refundGap !== null && refundGap !== 0 && shown && (
            <div className="vat-warning-caution rounded-xl border border-amber-300 bg-amber-50 p-3 text-amber-900 space-y-1" data-testid="vat-warning-refund-gap">
              <div className="font-bold">
                {pick('Some refunds are not in any of the figures below', 'توجد مرتجعات غير داخلة في أي رقم أدناه')}
              </div>
              <div>
                {pick(
                  `Refunds of ${money(refundGap)} came back with no treatment recorded, so they are in none of the sales figures on this paper. The taxable base may be higher than it should be by that much.`,
                  `مرتجعات بقيمة ${money(refundGap)} رُجِّعت دون تسجيل معالجتها، فهي غير داخلة في أي رقم من أرقام المبيعات في هذه الورقة. وقد يكون الأساس الخاضع أعلى من حقيقته بهذا المبلغ.`,
                )}
              </div>
            </div>
          )}

          {inputVatWiped && shown && (
            <div className="text-slate-600" data-testid="vat-input-wiped">
              {pick(
                `The input VAT of this month was taken back in full by ${formatNum(noteCount, lang)} supplier credit note${noteCount === 1 ? '' : 's'}, so it nets to zero.`,
                `خُصمت ضريبة المدخلات عن الشهر بالكامل بـ${formatNum(noteCount, lang)} إشعار خصم من الموردين، فصافيها صفر.`,
              )}
            </div>
          )}

          {inputVatNoTax && shown && (
            <div className="text-slate-600" data-testid="vat-input-no-tax">
              {pick(
                'The purchases of this month were recorded with no input VAT on them: their invoices carry no tax, so there is nothing to net off.',
                'سُجِّلت مشتريات الشهر بلا ضريبة مدخلات: فواتيرها لا تحمل ضريبة، فلا يوجد ما يُخصم.',
              )}
            </div>
          )}

          {refundUnchecked && (
            <div className="rounded-xl border border-slate-300 bg-slate-50 p-3 text-slate-800 space-y-1" data-testid="vat-checks-unrun">
              <div className="font-bold">
                {pick('Checks that did not run on this return', 'فحوص لم تُجرَ على هذا الإقرار')}
              </div>
              <div className="font-bold text-rose-800" data-testid="vat-checks-unrun-block">
                {pick('Do not file this return before the checks are run.', 'لا يُقدَّم قبل إجراء الفحوص.')}
              </div>
              <ul className="list-disc ps-5 space-y-1">
                {refundUnchecked && (
                  <li data-testid="vat-check-refund-missing">
                    {pick(
                      'The refunds are not checked for ones that landed in no figure: the server sent no refund gap.',
                      'لم تُفحص المرتجعات بحثًا عن مرتجعات غير داخلة في أي رقم: لم يُرسل الخادم فرق المرتجعات.',
                    )}
                  </li>
                )}
              </ul>
            </div>
          )}

          <table className="w-full max-w-2xl border-t border-dashed border-slate-300">
            <tbody className="divide-y divide-slate-100">
              <tr>
                <td colSpan={2} className="px-3 pt-2 pb-1 text-xs font-bold text-slate-500">
                  {pick('Sales (net of VAT)', 'المبيعات (بدون الضريبة)')}
                </td>
              </tr>
              {/* Gross, then the returns, then the net: `taxable_sales` alone is already net of the returns, and a
                  reader who has it beside a refund total subtracts the refund a second time and files a base smaller
                  than the month's. The gross figure on the paper is what makes the subtraction impossible (#2267). */}
              {grossTaxable !== null ? (
                <>
                  {line(pick('Taxable sales (gross)', 'مبيعات خاضعة (إجمالي)'), grossTaxable, { testId: 'vat-gross-taxable-sales' })}
                  {line(pick('Less: sales returned (net of VAT)', 'ناقص: مردودات مبيعات (بدون الضريبة)'), -shown.refunded_sales, { testId: 'vat-refunded-sales' })}
                  {line(pick('Net taxable sales', 'صافي المبيعات الخاضعة'), shown.taxable_sales, { strong: true, testId: 'vat-taxable-sales' })}
                </>
              ) : (
                <>
                  {line(pick('Taxable sales', 'مبيعات خاضعة للضريبة'), shown.taxable_sales, { testId: 'vat-taxable-sales' })}
                  {shown.refunded_sales > 0 && line(pick('Sales returned (net of VAT)', 'مردودات مبيعات (بدون الضريبة)'), shown.refunded_sales, { testId: 'vat-refunded-sales' })}
                </>
              )}
              {split && line(pick('VAT-exempt sales', 'مبيعات معفاة من الضريبة'), shown.exempt_sales, { testId: 'vat-exempt-sales' })}
              {split && line(pick('Zero-rated sales', 'مبيعات بمعدل صفر'), shown.zero_rated_sales, { testId: 'vat-zero-sales' })}

              <tr>
                <td colSpan={2} className="px-3 pt-3 pb-1 text-xs font-bold text-slate-500">
                  {pick('Output tax', 'ضريبة المخرجات')}
                </td>
              </tr>
              {line(pick('Tax collected on sales', 'ضريبة محصلة على المبيعات'), shown.tax_collected, { testId: 'vat-tax-collected' })}
              {shown.tax_refunded > 0 && line(pick('Tax given back on returns', 'ضريبة مردودات المبيعات'), shown.tax_refunded, { testId: 'vat-tax-refunded' })}
              {line(pick('Net output tax', 'صافي ضريبة المخرجات'), shown.net_tax_due, { strong: true, testId: 'vat-net-tax-due' })}

              <tr>
                <td colSpan={2} className="px-3 pt-3 pb-1 text-xs font-bold text-slate-500">
                  {pick('Input tax', 'ضريبة المدخلات')}
                </td>
              </tr>
              {line(pick('Input VAT on purchases', 'ضريبة المدخلات على المشتريات'), shown.input_vat, { testId: 'vat-input-vat' })}

              <tr className="bg-slate-50 font-bold" data-testid="vat-net-payable">
                <td className="px-3 py-2.5 text-start">
                  {refundable
                    ? pick('Net VAT refundable (a balance in the pharmacy’s favour)', 'صافي الضريبة المستردة (رصيد لصالح الصيدلية)')
                    : pick('Net VAT payable', 'صافي الضريبة المستحقة')}
                </td>
                <td className={`px-3 py-2.5 text-end ${refundable ? 'text-emerald-700' : (netFigure ?? 0) > 0 ? 'text-rose-700' : 'text-slate-700'}`}>
                  {/* The figure prints when there is one, and its state prints under it: an accountant reads the
                      number and what stands behind it in one place. When the input VAT is unrecorded there is no
                      figure to print, and the row says so instead of stating a final payable (#2281). */}
                  {netFigure === null ? notRecorded : <span className="amount tabular-nums">{money(netFigure)}</span>}
                  {closingBroken && (
                    <span className="block text-[10px] font-bold text-rose-700" data-testid="vat-net-state">
                      {pick('Not closed', 'غير مغلق')}
                    </span>
                  )}
                </td>
              </tr>
            </tbody>
          </table>

          <div className="text-slate-500 space-y-1">
            <div>
              {pick(
                'Amounts in Egyptian pounds, two decimals. Read from the month’s sales, returns and received purchase orders.',
                'المبالغ بالجنيه المصري بمنزلتين عشريتين، محسوبة من مبيعات الشهر ومردوداته وأوامر الشراء المستلمة فيه.',
              )}
            </div>
            {/* The base on this paper is already net of the returns, and the tax refunded is shown beside it for
                information only. Without saying so, an accountant subtracts the refund a second time and files a
                base that is smaller than the month's. */}
            <div className="font-bold text-slate-700" data-testid="vat-net-of-refunds">
              {pick(
                'Taxable sales on this return are net of the refunds, and the tax refunded is shown for information and is not deducted a second time.',
                'مبيعات خاضعة للضريبة في هذا الإقرار صافي بعد خصم المرتجعات، وضريبة المرتجعات معلومة ولا تُخصم مرة أخرى.',
              )}
            </div>
          </div>

          {shown.days.length > 0 && (
            <div className="pt-1">
              {/* The day table carries the output side only: input VAT comes from purchase orders, which have no daily
                  sales row, so its net column adds up to net output tax and never to the net payable. Saying so in the
                  heading is what stops an accountant adding the column and expecting the month's last line. */}
              <div className="font-bold text-slate-700 pb-1">{pick('Day by day (output tax)', 'تفصيل يومي (ضريبة المخرجات)')}</div>
              <table className="w-full">
                <thead>
                  <tr className="border-b border-slate-200">
                    <th scope="col" className={th}>{pick('Date', 'التاريخ')}</th>
                    <th scope="col" className={`${th} text-end`}>{pick('Taxable sales', 'مبيعات خاضعة')}</th>
                    {split && <th scope="col" className={`${th} text-end`}>{pick('Exempt', 'معفاة')}</th>}
                    {split && <th scope="col" className={`${th} text-end`}>{pick('Zero-rated', 'بمعدل صفر')}</th>}
                    <th scope="col" className={`${th} text-end`}>{pick('Tax collected', 'ضريبة محصلة')}</th>
                    <th scope="col" className={`${th} text-end`}>{pick('Tax refunded', 'ضريبة المردودات')}</th>
                    <th scope="col" className={`${th} text-end`}>{pick('Net tax', 'صافي الضريبة')}</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {shown.days.map((d) => (
                    <tr key={d.date} data-testid={`vat-day-${d.date}`}>
                      <td className={`${td} whitespace-nowrap`}>{formatDate(d.date, lang)}</td>
                      <td className={`${td} text-end`}><span className="amount">{money(d.taxable_sales)}</span></td>
                      {split && <td className={`${td} text-end`}><span className="amount">{money(d.exempt_sales)}</span></td>}
                      {split && <td className={`${td} text-end`}><span className="amount">{money(d.zero_rated_sales)}</span></td>}
                      <td className={`${td} text-end`}><span className="amount">{money(d.tax_collected)}</span></td>
                      <td className={`${td} text-end`}><span className="amount">{money(d.tax_refunded)}</span></td>
                      <td className={`${td} text-end font-bold`}><span className="amount">{money(d.net_tax)}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="border-t border-dashed border-slate-300 pt-6 flex flex-wrap justify-between gap-4 text-slate-500">
            <span>{pick('Accountant', 'المحاسب')}: ................</span>
            <span>{pick('Pharmacy stamp', 'ختم الصيدلية')}: ................</span>
          </div>
        </div>
      )}
    </section>
  );
};

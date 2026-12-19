import React, { useEffect, useRef, useState } from 'react';
import { parseMoney } from '@/shared/lib/countInput';
import { FileDown, Printer, X } from 'lucide-react';
import { printHtmlDocument, statementDocumentOrRefusal } from '@/shared/lib/print';
import { apiDownload, apiRequest } from '@/shared/api/api';
import { IdempotencyBanner, refusalOf, IdempotencyRefusalKind } from '@/shared/ui/IdempotencyBanner';
import { useApp } from '@/shared/state/AppContext';
import { customerRecordName } from '@/shared/lib/customerName';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { formatDate } from '@/shared/i18n/i18n';
import { hasAnyRole, isOwnerRole } from '@/shared/lib/roles';

interface Line { date: string | null; type: 'opening' | 'sale' | 'return' | 'refund' | 'payment' | 'delivery_shortfall'; reference: string; description: string; description_ar?: string; debit: number; credit: number; balance: number }
interface Statement { from?: string | null; to?: string | null; opening_balance: number; lines: Line[]; closing_balance: number; current_debt_balance: number; unreconciled: number }

const newKey = () => (typeof crypto !== 'undefined' && 'randomUUID' in crypto ? crypto.randomUUID() : `k-${Date.now()}-${Math.random().toString(36).slice(2)}`);

/** A customer's debt account: the statement, and taking a payment against the debt. */
export const CustomerAccountModal: React.FC<{ customer: { id: number; name_en?: string; name_ar?: string; credit_limit?: number | null }; onClose: () => void; onChanged?: () => void }> = ({ customer, onClose, onChanged }) => {
  const { user, pick, money, selectedBranchId, notify, lang } = useApp();
  const guard = useSubmitGuard();
  const [st, setSt] = useState<Statement | null>(null);
  const [failed, setFailed] = useState(false);
  const [tick, setTick] = useState(0);
  const [printing, setPrinting] = useState(false);
  const [amount, setAmount] = useState('');
  const [method, setMethod] = useState('cash');
  const [note, setNote] = useState('');
  const key = useRef(newKey());
  // An idempotency refusal on this payment: said beside the button, and the button waits instead of resending
  const [refusal, setRefusal] = useState<{ kind: IdempotencyRefusalKind; message: string } | null>(null);
  /** the sheet as it is drawn on screen: the document printed from it is built out of exactly these numbers */
  const statementRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let alive = true;
    setFailed(false);
    apiRequest<Statement>(`/api/customers/${customer.id}/statement`)
      .then((s) => { if (alive) setSt(s); })
      // the toast goes away; the panel has to keep saying it, or the pharmacist is left with an empty account
      // and no way to ask again
      .catch((e: any) => { if (alive) { setFailed(true); notify(e.message, 'error'); } });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [customer.id, tick]);

  const owed = st?.current_debt_balance ?? 0;
  // what the listed movements do not explain: the printed column has to carry it to reach the debt itself
  const printGap = st ? Math.round((st.current_debt_balance - st.closing_balance) * 100) / 100 : 0;
  const canPay = !!user && hasAnyRole(user.role, ['admin', 'pharmacist', 'assistant', 'cashier']);
  const isOwner = isOwnerRole(user?.role);
  const [limit, setLimit] = useState(customer.credit_limit != null ? String(customer.credit_limit) : '');
  const saveLimit = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      const raw = limit.trim();
      const v = raw === '' ? null : parseMoney(raw);
      if (raw !== '' && !(v != null && v >= 0)) { notify(pick('Type the credit limit in pounds, or leave it empty for unlimited.', 'اكتب حد الائتمان بالجنيه، أو سيبه فاضي لغير محدود.'), 'error'); return; }
      try {
        await apiRequest(`/api/customers/${customer.id}`, { method: 'PUT', body: JSON.stringify({ credit_limit: v }) });
        notify(pick('Credit limit saved', 'اتحفظ حد الائتمان'));
        onChanged?.();
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };
  const pay = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      const v = parseMoney(amount) ?? 0;
      if (!(v > 0)) { notify(pick('Type the amount received.', 'اكتب المبلغ المستلم.'), 'error'); return; }
      if (v > owed + 0.005) { notify(pick('That is more than the customer owes.', 'المبلغ أكبر من مديونية العميل.'), 'error'); return; }
      const branch = selectedBranchId ?? user?.branch_id;
      setRefusal(null); // a fresh attempt answers the last refusal
      try {
        await apiRequest(`/api/customers/${customer.id}/payments`, { method: 'POST', body: JSON.stringify({ amount: v, method, branch_id: branch, note: note.trim(), idempotency_key: key.current }) });
        notify(pick('Payment recorded', 'تم تسجيل الدفعة'));
        key.current = newKey(); setAmount(''); setNote(''); setTick((t) => t + 1); onChanged?.();
      } catch (e2: any) {
        notify(e2.message, 'error');
        const r = refusalOf(e2);
        if (r) setRefusal({ kind: r.kind, message: r.message });
      }
    });
  };

  const typeLabel = (t: Line['type']) => ({ opening: pick('Opening balance', 'رصيد افتتاحي'), sale: pick('Credit sale', 'بيع آجل'), return: pick('Return', 'مرتجع'), refund: pick('Refund', 'استرجاع'), payment: pick('Payment', 'دفعة'), delivery_shortfall: pick('Door shortfall', 'تحصيل ناقص') })[t];
  const inp = 'block w-full px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs';
  const th = 'px-2 py-2 text-start text-xs font-bold text-slate-500 whitespace-nowrap';
  // An opening line has no document number: name it in the reader's language instead of printing the "OPENING" token
  const refLabel = (r: string) => (r === 'OPENING' ? pick('Opening', 'افتتاحي') : r);
  const td = 'px-2 py-2 text-xs tabular-nums';
  /**
   * Prints the statement as its own A4 document. `printPage()` printed the app page and leaned on the print CSS to
   * hide everything but `.print-area`, which cannot work here: this sheet lives inside a fixed, height-capped modal,
   * so the page printed as the app shell with the statement clipped into it. Nothing is printed unless a document was
   * built, and the refusal is a named sentence, not a silent no-op.
   */
  const printStatement = () => {
    const title = `${pick('Customer statement of account', 'كشف حساب عميل')} - ${customerRecordName(customer, lang)}`;
    const built = statementDocumentOrRefusal(statementRef.current?.innerHTML || '', lang, title);
    if (!built.ok) { notify(built.message, 'error'); return; }
    if (!printHtmlDocument(built.html)) {
      notify(pick('The print window did not open, so nothing was printed. Download the PDF instead.',
                  'نافذة الطباعة مفتحتش، فمفيش حاجة اتطبع. نزّل الـPDF بدل كده.'), 'error');
    }
  };

  return (
    <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
      <div role="dialog" aria-label={pick('Customer account', 'حساب العميل')} className="bg-white rounded-3xl w-full max-w-3xl max-h-[85vh] overflow-y-auto p-6 shadow-2xl space-y-4">
        <div className="flex justify-between items-center">
          <h3 className="font-bold">{customerRecordName(customer, lang)} · {pick('Account', 'الحساب')}</h3>
          <div className="flex items-center gap-2">
            <button type="button" disabled={!st} onClick={() => setPrinting(true)} className="px-3 py-1.5 rounded-lg bg-teal-700 text-white text-xs font-bold cursor-pointer inline-flex items-center gap-1 disabled:opacity-50" data-testid="print-statement">
              <Printer className="w-3.5 h-3.5" />{pick('Print statement', 'طباعة كشف الحساب')}
            </button>
            <button type="button" onClick={onClose} aria-label={pick('Close', 'إغلاق')}><X className="w-5 h-5" /></button>
          </div>
        </div>
        {!st && failed && (
          <div data-testid="statement-failed" className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-800 space-y-2">
            <div>{pick('Could not load the account. Nothing was paid or changed.', 'مش قادرين نقرا حساب العميل. مفيش حاجة اتدفعت ولا اتغيرت.')}</div>
            <button type="button" onClick={() => setTick((t) => t + 1)} className="px-3 py-1.5 rounded-lg border border-rose-300 bg-white text-xs font-bold cursor-pointer">
              {pick('Try again', 'جرّب تاني')}
            </button>
          </div>
        )}
        {st && printing && (
          <div className="space-y-3" data-testid="statement-print-view">
            <div className="flex items-center justify-between">
              <div className="font-bold text-sm text-emerald-700">{pick('Statement ready to print', 'كشف الحساب جاهز للطباعة')}</div>
              <div className="flex gap-2">
                <button type="button" data-testid="print-document" onClick={printStatement} className="px-3 py-1.5 rounded-lg bg-teal-700 text-white text-xs font-bold cursor-pointer inline-flex items-center gap-1"><Printer className="w-3.5 h-3.5" />{pick('Print', 'طباعة')}</button>
                <button type="button" data-testid="download-statement-pdf" onClick={() => { apiDownload(`/api/customers/${customer.id}/statement.pdf?lang=${lang}`, `customer-${customer.id}-statement.pdf`).catch((e: any) => notify(e?.message || pick('The download failed. Try again.', 'التحميل فشل. حاول تاني.'), 'error')); }} className="px-3 py-1.5 rounded-lg border border-teal-700 text-teal-800 text-xs font-bold cursor-pointer inline-flex items-center gap-1"><FileDown className="w-3.5 h-3.5" />{pick('Download PDF', 'تحميل PDF')}</button>
                <button type="button" onClick={() => setPrinting(false)} className="px-3 py-1.5 rounded-lg border border-slate-200 text-xs font-bold cursor-pointer">{pick('Back', 'رجوع')}</button>
              </div>
            </div>
            <div ref={statementRef} className="print-area a4-slip mx-auto w-full max-w-3xl bg-white border border-dashed border-slate-300 rounded-lg p-5 text-xs space-y-3 text-slate-800" dir={lang === 'ar' ? 'rtl' : 'ltr'} data-testid="statement-print">
              <div className="text-center font-extrabold text-sm">{pick('Customer statement of account', 'كشف حساب عميل')}</div>
              <div className="text-center text-slate-600 font-bold">{customerRecordName(customer, lang)}</div>
              <div className="text-center text-slate-500">{pick(user?.branch_name_en || '', user?.branch_name_ar || '')}</div>
              <div className="text-center text-slate-400">{pick('Printed', 'طُبع')}: {formatDate(new Date().toISOString(), lang)}</div>
              {/* a statement with no period is not a document: say which movements this sheet covers */}
              <div className="text-center text-slate-500" data-testid="print-period">
                {pick('Period', 'الفترة')}: {st.from ? formatDate(st.from, lang) : pick('from the beginning', 'من البداية')} - {st.to ? formatDate(st.to, lang) : pick('to today', 'لحد النهارده')}
              </div>
              <div className="border-t border-dashed border-slate-300 pt-2 space-y-1">
                <div className="flex justify-between"><span>{pick('Opening balance', 'الرصيد الافتتاحي')}</span><span className="tabular-nums"><span className="amount">{money(st.opening_balance)}</span></span></div>
              </div>
              <table className="w-full border-t border-dashed border-slate-300 pt-1">
                <thead><tr><th className={th}>{pick('Date', 'التاريخ')}</th><th className={th}>{pick('Type', 'النوع')}</th><th className={th}>{pick('Reference', 'المرجع')}</th><th className={th}>{pick('Details', 'البيان')}</th><th className={th}>{pick('Owed', 'عليه')}</th><th className={th}>{pick('Paid', 'له')}</th><th className={th}>{pick('Balance', 'الرصيد')}</th></tr></thead>
                <tbody className="divide-y divide-slate-100">
                  {st.lines.map((l, i) => (
                    <tr key={i}>
                      <td className={`${td} whitespace-nowrap`}>{l.date ? formatDate(l.date, lang) : ''}</td>
                      <td className="px-2 py-2 text-xs">{typeLabel(l.type)}</td>
                      <td className={`${td} font-mono`}>{refLabel(l.reference)}</td>
                      <td className="px-2 py-2 text-xs">{lang === 'ar' ? l.description_ar || l.description : l.description}</td>
                      <td className={td}>{l.debit ? money(l.debit) : ''}</td>
                      <td className={td}>{l.credit ? money(l.credit) : ''}</td>
                      <td className={`${td} font-bold`}>{money(l.balance)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {/* The paper has to end on the number the pharmacist collects. When the listed movements do not
                  reach the customer's actual debt (an older balance, a manual edit), a bridge row carries the
                  difference, so the column still adds up to the closing row - the same rows the PDF prints. */}
              <div className="border-t border-dashed border-slate-300 pt-2 space-y-1">
                {printGap !== 0 && (
                  <div data-testid="print-bridge" className="flex justify-between text-amber-800">
                    <span>{pick('Balance not shown by the movements above', 'رصيد مش موضح في الحركات اللي فوق')}</span>
                    <span className="tabular-nums"><span className="amount">{money(printGap)}</span></span>
                  </div>
                )}
                <div data-testid="print-closing" className="flex justify-between font-extrabold text-sm"><span>{pick('Balance due', 'الرصيد المستحق')}</span><span className="tabular-nums"><span className="amount">{money(st.current_debt_balance)}</span></span></div>
                {st.unreconciled !== 0 && <div className="text-amber-800">{pick('Part of this debt is an older balance or a manual edit no movement explains.', 'جزء من المديونية رصيد قديم أو تعديل يدوي مش موضح بحركة.')}</div>}
              </div>
              <div className="border-t border-dashed border-slate-300 pt-6 flex justify-between text-slate-500">
                <span>{pick('Customer signature', 'توقيع العميل')}: ................</span>
                <span>{pick('Pharmacist', 'الصيدلي')}: ................</span>
              </div>
            </div>
          </div>
        )}
        {st && !printing && (
          <>
            <div className="grid grid-cols-3 gap-2 text-xs">
              <div className="rounded-xl bg-slate-50 p-3">{pick('Opening', 'الرصيد الافتتاحي')}<div className="font-extrabold tabular-nums text-sm"><span className="amount">{money(st.opening_balance)}</span></div></div>
              <div className="rounded-xl bg-slate-50 p-3">{pick('Closing', 'الرصيد الختامي')}<div className="font-extrabold tabular-nums text-sm"><span className="amount">{money(st.closing_balance)}</span></div></div>
              <div className="rounded-xl bg-amber-50 p-3">{pick('Owes now', 'المديونية الحالية')}<div className="font-extrabold tabular-nums text-sm text-amber-800"><span className="amount">{money(st.current_debt_balance)}</span></div></div>
            </div>
            {st.unreconciled !== 0 && (
              <p className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-xl p-3">
                {pick('Part of this debt is not explained by the movements below (an older balance or a manual edit):', 'جزء من المديونية مش موضح في الحركات اللي تحت (رصيد قديم أو تعديل يدوي):')} <b className="tabular-nums"><span className="amount">{money(st.unreconciled)}</span></b>
              </p>
            )}
            {st.lines.length === 0 ? <p className="text-xs text-slate-500 text-center py-3">{pick('No movements yet.', 'لا توجد حركات بعد.')}</p> : (
              <div className="overflow-x-auto"><table className="w-full">
                <thead><tr><th className={th}>{pick('Date', 'التاريخ')}</th><th className={th}>{pick('Type', 'النوع')}</th><th className={th}>{pick('Reference', 'المرجع')}</th><th className={th}>{pick('Owed', 'عليه')}</th><th className={th}>{pick('Paid', 'له')}</th><th className={th}>{pick('Balance', 'الرصيد')}</th></tr></thead>
                <tbody className="divide-y divide-slate-100">
                  {st.lines.map((l, i) => (
                    <tr key={i}>
                      <td className={`${td} whitespace-nowrap`}>{l.date ? formatDate(l.date, lang) : ''}</td>
                      <td className="px-2 py-2 text-xs">{typeLabel(l.type)}</td>
                      <td className={`${td} font-mono`}>{refLabel(l.reference)}</td>
                      <td className={td}>{l.debit ? money(l.debit) : ''}</td>
                      <td className={td}>{l.credit ? money(l.credit) : ''}</td>
                      <td className={`${td} font-bold`}>{money(l.balance)}</td>
                    </tr>
                  ))}
                </tbody>
              </table></div>
            )}
            {isOwner && (
              <form onSubmit={saveLimit} className="flex flex-wrap items-end gap-2 border-t border-slate-100 pt-3">
                <label className="text-xs text-slate-600">{pick('Credit limit (empty = unlimited)', 'حد الائتمان (فاضي = غير محدود)')}
                  <input type="text" inputMode="decimal" dir="ltr" value={limit} onChange={(e) => setLimit(e.target.value)} placeholder={pick('Unlimited', 'غير محدود')} className={inp} /></label>
                <button type="submit" className="px-4 py-2 rounded-xl bg-slate-700 text-white text-xs font-bold cursor-pointer">{pick('Save limit', 'حفظ الحد')}</button>
                <span className="text-[11px] text-slate-400 pb-2">{pick('Credit sales above this are refused.', 'البيع الآجل فوق الحد ده بيترفض.')}</span>
              </form>
            )}
            {canPay && owed > 0 && (
              <form onSubmit={pay} className="grid gap-2 grid-cols-2 md:grid-cols-4 items-end border-t border-slate-100 pt-3">
                {refusal && (
                  <div className="col-span-full">
                    <IdempotencyBanner kind={refusal.kind} message={refusal.message} disableSubmit={refusal.kind === 'in-progress'} />
                  </div>
                )}
                <label className="text-xs text-slate-600">{pick('Amount received', 'المبلغ المستلم')}<input type="text" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} className={inp} /></label>
                <label className="text-xs text-slate-600">{pick('Method', 'الطريقة')}
                  <select value={method} onChange={(e) => setMethod(e.target.value)} className={inp}>
                    <option value="cash">{pick('Cash', 'كاش')}</option><option value="card">{pick('Card', 'كارت')}</option><option value="instapay">{pick('InstaPay', 'إنستا باي')}</option><option value="wallet">{pick('Wallet', 'محفظة')}</option>
                  </select></label>
                <label className="text-xs text-slate-600">{pick('Note', 'ملاحظة')}<input value={note} onChange={(e) => setNote(e.target.value)} className={inp} /></label>
                <button type="submit" disabled={!!refusal} className="px-4 py-2 rounded-xl bg-emerald-700 text-white text-xs font-bold cursor-pointer disabled:opacity-50">{pick('Take payment', 'استلام دفعة')}</button>
              </form>
            )}
          </>
        )}
      </div>
    </div>
  );
};

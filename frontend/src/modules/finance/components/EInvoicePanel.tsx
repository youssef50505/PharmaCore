import React, { useCallback, useEffect, useState } from 'react';
import { Receipt, RefreshCw, AlertTriangle } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { isOwnerRole } from '@/shared/lib/roles';
import { arCountPhrase, AR_HOURS, AR_RECEIPTS_STUCK, AR_TRIES } from '@/shared/i18n/arabicCount';

const STATUS_LABEL: Record<string, [string, string]> = {
  blocked: ['Blocked', 'متوقف'], queued: ['Queued', 'في الانتظار'], submitted: ['Sent, waiting for ETA', 'اتبعت وبنستنى ردّ المصلحة'],
  valid: ['Accepted', 'مقبول'], invalid: ['Rejected', 'مرفوض'], superseded: ['Replaced', 'اتبدّل'],
};
const STATUS_CLS: Record<string, string> = {
  valid: 'bg-emerald-50 text-emerald-700', submitted: 'bg-sky-50 text-sky-700', queued: 'bg-amber-50 text-amber-700',
  blocked: 'bg-amber-50 text-amber-800', invalid: 'bg-rose-50 text-rose-700', superseded: 'bg-slate-100 text-slate-600',
};

/** ETA e-receipt status for the owner: setup state, queue counts, receipts at risk of missing the 24 h limit,
 *  the latest receipts with their error, "run now" and "re-issue" for a rejected one. */
export const EInvoicePanel: React.FC = () => {
  const { user, lang, notify, selectedBranchId } = useApp();
  const ar = lang === 'ar';
  const tr = (en: string, arText: string) => (ar ? arText : en);
  const [status, setStatus] = useState<any>(null);
  const [items, setItems] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const owner = isOwnerRole(user?.role);

  const load = useCallback(async (isStale: () => boolean = () => false) => {
    const qs = selectedBranchId ? `?branch_id=${selectedBranchId}` : '';
    try {
      const [s, q] = await Promise.all([
        apiRequest<any>(`/api/einvoice/status${qs}`),
        apiRequest<any>(`/api/einvoice/queue${qs}${qs ? '&' : '?'}limit=50`),
      ]);
      if (isStale()) return;
      setStatus(s);
      setItems(q.items || []);
    } catch (e: any) {
      if (!isStale()) notify(e.message, 'error');
    }
  }, [selectedBranchId, notify]);

  useEffect(() => {
    let stale = false;
    load(() => stale);
    return () => { stale = true; };
  }, [load]);

  // The sales waiting for the setup: the queue below lists receipts that already exist, so before the setup it is
  // empty while every sale waits. They are named here, read-only and a page at a time.
  const waitingTotal = status?.counts?.pending_config || 0;
  const [waiting, setWaiting] = useState<any>(null);
  const [waitingPage, setWaitingPage] = useState(1);
  useEffect(() => {
    if (!waitingTotal) { setWaiting(null); return; }
    let stale = false;
    const qs = selectedBranchId ? `&branch_id=${selectedBranchId}` : '';
    apiRequest<any>(`/api/einvoice/pending-config?page=${waitingPage}&page_size=25${qs}`)
      .then((w) => { if (!stale) setWaiting(w); })
      .catch(() => { if (!stale) setWaiting(null); });
    return () => { stale = true; };
  }, [waitingTotal, waitingPage, selectedBranchId]);

  const act = async (path: string, done: string) => {
    setBusy(true);
    try {
      await apiRequest(path, { method: 'POST' });
      notify(done, 'success');
      await load();
    } catch (e: any) {
      notify(e.message, 'error');
    } finally {
      setBusy(false);
    }
  };

  const q = status?.queue;
  const counts: Record<string, number> = q?.counts || {};
  return (
    <section className="bg-white rounded-2xl border border-slate-200 p-5 space-y-4" aria-label={tr('E-invoice status', 'حالة الفاتورة الإلكترونية')}>
      <div className="flex flex-wrap items-center gap-2">
        <Receipt className="w-5 h-5 text-teal-700" aria-hidden="true" />
        <h3 className="font-bold text-slate-900">{tr('ETA e-receipts', 'الإيصالات الإلكترونية (ETA)')}</h3>
        {owner && (
          <button type="button" disabled={busy} onClick={() => act('/api/einvoice/run-now', tr('Queue cycle done', 'تم تشغيل الدورة'))}
            className="ms-auto px-3 py-2 min-h-10 rounded-xl border border-slate-200 text-xs font-bold flex items-center gap-2 cursor-pointer hover:bg-slate-50 disabled:opacity-50">
            <RefreshCw className="w-4 h-4" aria-hidden="true" />{tr('Run now', 'شغّل الآن')}
          </button>
        )}
      </div>
      {status && !status.configured && (
        <div className="rounded-lg bg-amber-50 border border-amber-200 px-3 py-2 text-xs text-amber-900">
          {tr('Not ready to send. Missing: ', 'مش جاهز للإرسال. الناقص: ')}{(status.missing || []).join(', ')}
        </div>
      )}
      {status && (status.counts?.pending_config || 0) > 0 && (
        <div className="rounded-lg bg-amber-50 border border-amber-200 px-3 py-2 text-xs text-amber-900" role="status" data-testid="eta-pending-config">
          {status.configured
            ? tr(`${status.counts.pending_config} sale(s) are waiting for their e-receipt and are not in the list below: a receipt is created when sending runs, not at the till.`,
                 `${status.counts.pending_config} بيعة مستنية إيصالها الإلكتروني ومش في القايمة تحت: الإيصال بيتعمل لما الإرسال يشتغل، مش على الكاشير.`)
            : tr(`${status.counts.pending_config} sale(s) are waiting for the e-invoice setup and are not in the list below: a receipt is only created once the shop is configured. What is missing is named above.`,
                 `${status.counts.pending_config} بيعة مستنية إعداد الفاتورة الإلكترونية ومش في القايمة تحت: الإيصال بيتعمل بعد ما الصيدلية تتظبط. الناقص مكتوب فوق.`)}
        </div>
      )}
      {waitingTotal > 0 && waiting && (waiting.items || []).length > 0 && (
        <div className="rounded-lg border border-amber-200 bg-amber-50/40 p-2 space-y-1" data-testid="eta-pending-config-list">
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="bg-white/70 text-slate-500">
                <tr>
                  <th className="text-start p-1.5 font-semibold">{tr('Invoice', 'الإيصال')}</th>
                  <th className="text-start p-1.5 font-semibold">{tr('Date', 'التاريخ')}</th>
                  <th className="text-start p-1.5 font-semibold">{tr('Amount', 'المبلغ')}</th>
                </tr>
              </thead>
              <tbody>
                {(waiting.items || []).map((r: any) => (
                  <tr key={r.sale_id} className="border-t border-amber-100 text-slate-700">
                    <td className="p-1.5 font-mono" dir="ltr">{r.invoice_number}</td>
                    <td className="p-1.5" dir="ltr">{r.sale_date}</td>
                    <td className="p-1.5" dir="ltr">{Number(r.total_amount).toFixed(2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-[11px] text-amber-900">
            <button type="button" disabled={waitingPage <= 1} onClick={() => setWaitingPage((p) => Math.max(1, p - 1))}
              className="px-2 py-1 rounded-lg border border-amber-300 disabled:opacity-40">{tr('Previous', 'السابق')}</button>
            <span dir="ltr">
              {(waitingPage - 1) * (waiting.page_size || 25) + 1}-{Math.min(waitingPage * (waiting.page_size || 25), waiting.total)} / {waiting.total}
            </span>
            <button type="button" disabled={waitingPage * (waiting.page_size || 25) >= waiting.total} onClick={() => setWaitingPage((p) => p + 1)}
              className="px-2 py-1 rounded-lg border border-amber-300 disabled:opacity-40">{tr('Next', 'التالي')}</button>
          </div>
        </div>
      )}
      {status && status.configured && !status.enabled && (
        <div className="rounded-lg bg-slate-50 border border-slate-200 px-3 py-2 text-xs text-slate-700">{tr('Sending is switched off in settings.', 'الإرسال مقفول من الإعدادات.')}</div>
      )}
      {q?.stuck > 0 && (
        <div className="rounded-lg bg-rose-50 border border-rose-300 px-3 py-2 text-xs text-rose-900 space-y-1" role="alert" data-testid="eta-stuck">
          <div className="flex items-center gap-2 font-bold">
            <AlertTriangle className="w-4 h-4 shrink-0" aria-hidden="true" />
            {tr(`${q.stuck} receipt(s) are stuck: tried ${q.stuck_attempts}+ times or past the ${q.deadline_hours} h limit.`,
                `${arCountPhrase(q.stuck, AR_RECEIPTS_STUCK, String)}: اتحاول ${q.stuck_attempts}+ مرات أو عدّى حد ${q.deadline_hours} ساعة.`)}
          </div>
          {(q.stuck_rows || []).map((r: any) => (
            <div key={r.id} className="flex flex-wrap gap-x-3 text-[11px] text-rose-800">
              <span className="font-semibold" dir="ltr">{r.receipt_number || `#${r.id}`}</span>
              <span>{tr(`tried ${r.attempts}`, arCountPhrase(r.attempts, AR_TRIES, String))}</span>
              <span>{tr(`age ${r.age_hours} h`, `العمر ${arCountPhrase(r.age_hours, AR_HOURS, String)}`)}</span>
              <span className="truncate max-w-[22rem]" title={r.last_error || ''}>{r.last_error || ''}</span>
            </div>
          ))}
        </div>
      )}
      {q?.at_risk > 0 && (
        <div className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-800 flex items-center gap-2" role="alert">
          <AlertTriangle className="w-4 h-4 shrink-0" aria-hidden="true" />
          {tr(`${q.at_risk} receipt(s) are close to the ${q.deadline_hours} h limit and still not sent.`, `${q.at_risk} إيصال قريب من حد ${q.deadline_hours} ساعة ولسه ماتبعتش.`)}
        </div>
      )}
      <div className="flex flex-wrap gap-2 text-xs">
        {Object.keys(STATUS_LABEL).map((k) => (
          <span key={k} className={`px-3 py-1.5 rounded-full font-bold ${STATUS_CLS[k]}`}>{tr(STATUS_LABEL[k][0], STATUS_LABEL[k][1])}: {counts[k] || 0}</span>
        ))}
        {(status?.counts?.pending_config || 0) > 0 && (
          <span className="px-3 py-1.5 rounded-full font-bold bg-amber-50 text-amber-700" data-testid="eta-pending-config-chip">
            {tr('Waiting for setup', 'مستنية إعداد')}: {status.counts.pending_config}
          </span>
        )}
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead className="bg-slate-50 text-slate-500">
            <tr>
              <th scope="col" className="px-3 py-2 text-start">{tr('Receipt', 'الإيصال')}</th>
              <th scope="col" className="px-3 py-2 text-start">{tr('Status', 'الحالة')}</th>
              <th scope="col" className="px-3 py-2 text-end">{tr('Tries', 'المحاولات')}</th>
              <th scope="col" className="px-3 py-2 text-start">{tr('Error', 'الخطأ')}</th>
              <th scope="col" className="px-3 py-2" />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {items.map((r) => (
              <tr key={r.id}>
                <td className="px-3 py-2 font-semibold" dir="ltr">{r.receipt_number || `#${r.id}`}{r.kind === 'return' ? ` (${tr('return', 'مرتجع')})` : ''}</td>
                <td className="px-3 py-2"><span className={`px-2 py-0.5 rounded-full font-bold ${STATUS_CLS[r.status] || ''}`}>{STATUS_LABEL[r.status] ? tr(STATUS_LABEL[r.status][0], STATUS_LABEL[r.status][1]) : r.status}</span></td>
                <td className="px-3 py-2 text-end">{r.attempts}</td>
                <td className="px-3 py-2 text-rose-700 max-w-xs truncate" title={r.last_error || ''}>{r.last_error || ''}</td>
                <td className="px-3 py-2 text-end">
                  {owner && r.status === 'invalid' && r.kind === 'sale' && (
                    <button type="button" disabled={busy} onClick={() => act(`/api/einvoice/queue/${r.id}/reissue`, tr('Re-issued', 'اتعاد إصداره'))}
                      className="px-2 py-1 min-h-8 rounded-md border border-slate-200 font-bold cursor-pointer hover:bg-slate-50 disabled:opacity-50">{tr('Re-issue', 'أعد الإصدار')}</button>
                  )}
                </td>
              </tr>
            ))}
            {items.length === 0 && (
              <tr><td colSpan={5} className="px-3 py-6 text-center text-slate-500">{tr('No receipts yet.', 'لسه مفيش إيصالات.')}</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
};

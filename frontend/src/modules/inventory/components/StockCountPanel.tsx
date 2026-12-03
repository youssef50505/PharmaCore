import React, { useEffect, useRef, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { parseCount, countErrorText, digitsToAscii } from '@/shared/lib/countInput';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { isOwnerRole } from '@/shared/lib/roles';

interface Head { id: number; branch_id: number; status: 'open' | 'awaiting_approval' | 'applied' | 'cancelled'; note: string; created_at: string | null; applied_at: string | null; lines?: number; approval_reason?: string; variance_gross_value?: number | string | null; review_note?: string }
interface Row { batch_id: number; medicine_name_en: string; medicine_name_ar: string; barcode: string; batch_number: string; expiry_date: string | null; counted_quantity: number; system_quantity: number; system_at_scan: number; variance: number; variance_value?: number }
interface Detail extends Head { rows: Row[]; units_counted: number; lines_with_variance: number; variance_units: number; uncounted_batches: number; variance_value?: number }
interface Candidate { batch_id: number; batch_number: string; expiry_date: string | null; system_quantity: number }
interface Pending { barcode: string; medicine_name_en?: string; medicine_name_ar?: string; candidates: Candidate[]; quantity: number; mode: 'add' | 'set' }

const hasDetector = () => typeof window !== 'undefined' && 'BarcodeDetector' in window;

/** Count shelves by scanning barcodes (scanner, typing, or the phone camera). Stock changes only when the count is applied. */
export const StockCountPanel: React.FC = () => {
  const { user, pick, money, notify, refreshGlobal, selectedBranchId } = useApp();
  const isAdmin = isOwnerRole(user?.role);
  const guard = useSubmitGuard();
  const [list, setList] = useState<Head[]>([]);
  const [waiting, setWaiting] = useState<Head[]>([]);
  const [reviewNote, setReviewNote] = useState('');
  const [detail, setDetail] = useState<Detail | null>(null);
  const [note, setNote] = useState('');
  const [barcode, setBarcode] = useState('');
  const [qty, setQty] = useState('1');
  const [qtyError, setQtyError] = useState('');
  const [mode, setMode] = useState<'add' | 'set'>('add');
  const [pending, setPending] = useState<Pending | null>(null);
  const [cam, setCam] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);

  // The status filter on the list endpoint only knows open/applied/cancelled, so read the recent counts and split them here.
  const loadList = () => apiRequest<{ rows: Head[] }>('/api/inventory/counts?limit=100').then((r) => {
    setList(r.rows.filter((h) => h.status === 'open'));
    setWaiting(r.rows.filter((h) => h.status === 'awaiting_approval'));
  }).catch((e: any) => notify(e.message, 'error'));
  const open = (id: number) => apiRequest<Detail>(`/api/inventory/counts/${id}`).then(setDetail).catch((e: any) => notify(e.message, 'error'));
  useEffect(() => { loadList(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);

  const start = () => guard(async () => {
    try {
      const h = await apiRequest<Head>('/api/inventory/counts', { method: 'POST', body: JSON.stringify({ note: note.trim(), ...(selectedBranchId ? { branch_id: selectedBranchId } : {}) }) });
      setNote(''); await open(h.id); loadList();
    } catch (e: any) { notify(e.message, 'error'); }
  });

  const scan = (code: string, extra: { batch_number?: string; quantity?: number; mode?: 'add' | 'set' } = {}) => guard(async () => {
    if (!detail || !code.trim()) return;
    const m = extra.mode ?? mode;
    let quantity = extra.quantity;
    if (quantity === undefined) {
      const pq = parseCount(qty, 100000);
      if ('empty' in pq) { setQtyError(pick('Type the quantity.', 'اكتب الكمية.')); return; }
      if ('error' in pq) { setQtyError(countErrorText(pq.error, pick, 100000)); return; }
      if (pq.value < 1 && m === 'add') { setQtyError(pick('Add at least 1 unit. To record none on the shelf, use "Set the count to this" with 0.', 'ضيف وحدة على الأقل. لو الرف فاضي استخدم "تحديد العدد بالقيمة دي" واكتب 0.')); return; }
      quantity = pq.value;
    }
    setQtyError('');
    try {
      const r: any = await apiRequest(`/api/inventory/counts/${detail.id}/scan`, { method: 'POST', body: JSON.stringify({ barcode: code.trim(), quantity, mode: m, ...(extra.batch_number ? { batch_number: extra.batch_number } : {}) }) });
      if (r.status === 'batch_required') { setPending({ barcode: code.trim(), medicine_name_en: r.medicine_name_en, medicine_name_ar: r.medicine_name_ar, candidates: r.candidates || [], quantity, mode: m }); return; }
      setPending(null); setBarcode(''); setQty('1'); await open(detail.id); inputRef.current?.focus();
    } catch (e: any) { notify(e.message, 'error'); inputRef.current?.select(); }
  });

  const removeLine = (r: Row) => guard(async () => {
    if (!detail) return;
    try { await apiRequest(`/api/inventory/counts/${detail.id}/lines/${r.batch_id}`, { method: 'DELETE' }); await open(detail.id); } catch (e: any) { notify(e.message, 'error'); }
  });
  const apply = () => guard(async () => {
    if (!detail) return;
    const more = detail.uncounted_batches > 0 ? pick(` ${detail.uncounted_batches} batches with stock were not scanned and stay as they are.`, ` ${detail.uncounted_batches} تشغيلة فيها مخزون ما اتعدتش وهتفضل زي ما هي.`) : '';
    if (!window.confirm(pick('Apply this count? Stock is adjusted to what you counted.', 'تطبيق الجرد؟ المخزون هيتعدل للي اتعد.') + more)) return;
    try {
      const r = await apiRequest<{ adjusted_count?: number; needs_approval?: boolean; gross_value?: number | string }>(`/api/inventory/counts/${detail.id}/apply`, { method: 'POST' });
      if (r.needs_approval) {
        notify(pick('Over the owner\'s limit: sent for approval. Stock has not changed.', 'فوق حد المالك: اتبعت للموافقة. المخزون ما اتغيرش.'), 'info');
        setDetail(null); loadList(); return;
      }
      notify(pick(`Count applied, ${r.adjusted_count} batches adjusted`, `تم تطبيق الجرد، اتعدلت ${r.adjusted_count} تشغيلة`));
      setDetail(null); loadList(); refreshGlobal();
    } catch (e: any) { notify(e.message, 'error'); }
  });
  const review = (h: Head, action: 'approve' | 'reject') => guard(async () => {
    const msg = action === 'approve' ? pick('Approve this count? Stock is adjusted to what was counted.', 'الموافقة على الجرد؟ المخزون هيتعدل للي اتعد.') : pick('Send this count back for a recount? Stock does not change.', 'إرجاع الجرد لإعادة العد؟ المخزون مش هيتغير.');
    if (!window.confirm(msg)) return;
    try {
      await apiRequest(`/api/inventory/counts/${h.id}/${action}`, { method: 'POST', body: JSON.stringify({ note: reviewNote.trim() }) });
      notify(action === 'approve' ? pick('Count approved and applied', 'تمت الموافقة وتطبيق الجرد') : pick('Count sent back for a recount', 'الجرد رجع لإعادة العد'));
      setReviewNote(''); loadList(); if (action === 'approve') refreshGlobal();
    } catch (e: any) { notify(e.message, 'error'); loadList(); }
  });
  const cancel = () => guard(async () => {
    if (!detail) return;
    if (!window.confirm(pick('Cancel this count? Nothing changes in stock.', 'إلغاء الجرد؟ المخزون مش هيتغير.'))) return;
    try { await apiRequest(`/api/inventory/counts/${detail.id}/cancel`, { method: 'POST' }); setDetail(null); loadList(); } catch (e: any) { notify(e.message, 'error'); }
  });

  // phone camera, only where the browser can read barcodes
  useEffect(() => {
    if (!cam) return;
    let stream: MediaStream | null = null; let stop = false;
    (async () => {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
        if (videoRef.current) { videoRef.current.srcObject = stream; await videoRef.current.play().catch(() => {}); }
        const det = new (window as any).BarcodeDetector();
        let last = '';
        while (!stop) {
          await new Promise((r) => setTimeout(r, 400));
          if (!videoRef.current) break;
          const codes = await det.detect(videoRef.current).catch(() => []);
          const v = codes[0]?.rawValue;
          if (v && v !== last) { last = v; setBarcode(v); await scan(v); setTimeout(() => { last = ''; }, 1500); }
        }
      } catch (e: any) { notify(pick('Camera not available. Type or use a scanner.', 'الكاميرا مش متاحة. اكتب الباركود أو استخدم سكانر.'), 'error'); setCam(false); }
    })();
    return () => { stop = true; stream?.getTracks().forEach((t) => t.stop()); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cam, detail?.id]);

  const inp = 'px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs';
  const th = 'px-3 py-2.5 text-start text-xs font-bold text-slate-500 whitespace-nowrap';
  const td = 'px-3 py-2.5 text-xs tabular-nums';

  if (!detail) {
    return (
      <div className="space-y-3">
        <div className="bg-white rounded-2xl border border-slate-200 p-4 flex flex-wrap items-end gap-3">
          <label className="text-xs text-slate-600 flex-1 min-w-[200px]">{pick('Note (optional)', 'ملاحظة (اختياري)')}<input value={note} onChange={(e) => setNote(e.target.value)} className={`${inp} block w-full`} /></label>
          <button type="button" onClick={start} className="px-4 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer">{pick('Start a new count', 'بدء جرد جديد')}</button>
        </div>
        {waiting.length > 0 && (
          <div data-testid="awaiting-approval" className="bg-amber-50 rounded-2xl border border-amber-200 p-4 space-y-2">
            <h3 className="font-bold text-sm text-amber-900">{pick('Waiting for the owner\'s approval', 'في انتظار موافقة المالك')} ({waiting.length})</h3>
            <p className="text-xs text-amber-800">{pick('Over the limit. Stock changes after approval.', 'فوق الحد. المخزون بيتغير بعد الموافقة.')}</p>
            {isAdmin && <label className="text-xs text-slate-600 block">{pick('Note (optional)', 'ملاحظة (اختياري)')}<input aria-label={pick('Review note', 'ملاحظة المراجعة')} value={reviewNote} onChange={(e) => setReviewNote(e.target.value)} maxLength={255} className={`${inp} block w-full max-w-md`} /></label>}
            <div className="divide-y divide-amber-100">
              {waiting.map((h) => (
                <div key={h.id} className="py-2 flex flex-wrap items-center justify-between gap-2 text-xs">
                  <span className="min-w-0"><b className="font-mono">#{h.id}</b> {h.note} <span className="text-slate-500 tabular-nums">{h.lines} {pick('lines', 'سطر')}</span>
                    {h.variance_gross_value != null && <> · <span className="font-bold tabular-nums"><bdi dir="ltr">{money(Number(h.variance_gross_value))}</bdi></span></>}
                    {h.approval_reason && <span className="text-slate-500"> · {h.approval_reason === 'percent' ? pick('over the percent limit', 'فوق حد النسبة') : pick('over the value limit', 'فوق حد القيمة')}</span>}</span>
                  {isAdmin ? (
                    <span className="flex gap-2">
                      <button type="button" onClick={() => review(h, 'approve')} className="px-3 py-1.5 rounded-lg bg-emerald-700 text-white font-bold cursor-pointer">{pick('Approve', 'موافقة')}</button>
                      <button type="button" onClick={() => review(h, 'reject')} className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white font-bold cursor-pointer">{pick('Send back', 'إرجاع')}</button>
                    </span>
                  ) : <span className="text-amber-800 font-bold">{pick('Waiting for the owner', 'ينتظر المالك')}</span>}
                </div>
              ))}
            </div>
          </div>
        )}
        {list.length === 0 ? <p className="text-sm text-slate-500 p-6 text-center">{pick('No open counts.', 'مفيش جرد مفتوح.')}</p> : (
          <div className="bg-white rounded-2xl border border-slate-200 divide-y divide-slate-100">
            {list.map((h) => (
              <div key={h.id} className="p-3 flex flex-wrap items-center justify-between gap-2 text-xs">
                <span><b className="font-mono">#{h.id}</b> {h.note} <span className="text-slate-400 tabular-nums">{h.created_at?.slice(0, 16).replace('T', ' ')}</span>{h.review_note && <span className="block text-amber-800">{pick('Sent back: ', 'رجع للعد: ')}{h.review_note}</span>}</span>
                <button type="button" onClick={() => open(h.id)} className="px-3 py-1.5 rounded-lg border border-slate-200 font-bold cursor-pointer">{pick('Continue', 'متابعة')}</button>
              </div>
            ))}
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="bg-white rounded-2xl border border-slate-200 p-4 space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="font-bold text-sm">{pick('Count', 'جرد')} #{detail.id} {detail.note && <span className="font-normal text-slate-500">· {detail.note}</span>}</h3>
          <button type="button" onClick={() => { setCam(false); setDetail(null); setPending(null); loadList(); }} className="text-xs font-bold text-slate-600 cursor-pointer">{pick('Back to counts', 'رجوع للجرد')}</button>
        </div>
        <form onSubmit={(e) => { e.preventDefault(); scan(barcode); }} className="flex flex-wrap items-end gap-2">
          <label className="text-xs text-slate-600 flex-1 min-w-[200px]">{pick('Barcode', 'الباركود')}
            <input ref={inputRef} autoFocus dir="ltr" value={barcode} onChange={(e) => setBarcode(digitsToAscii(e.target.value))} className={`${inp} block w-full font-mono`} /></label>
          <label className="text-xs text-slate-600 w-24">{pick('Quantity', 'الكمية')}
            <input type="text" inputMode="numeric" dir="ltr" autoComplete="off" value={qty} aria-invalid={qtyError ? true : undefined} aria-describedby={qtyError ? 'count-qty-err' : undefined}
              onFocus={(e) => e.target.select()} onChange={(e) => { setQty(digitsToAscii(e.target.value)); setQtyError(''); }}
              className={`${inp} block w-full tabular-nums ${qtyError ? 'border-rose-400' : ''}`} /></label>
          <label className="text-xs text-slate-600">{pick('Mode', 'الطريقة')}
            <select value={mode} onChange={(e) => setMode(e.target.value as 'add' | 'set')} className={`${inp} block`}>
              <option value="add">{pick('Add to the count', 'إضافة للعدد')}</option><option value="set">{pick('Set the count to this', 'تحديد العدد بالقيمة دي')}</option>
            </select></label>
          <button type="submit" className="px-4 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer">{pick('Count it', 'عدّ')}</button>
          {hasDetector() && <button type="button" onClick={() => setCam((c) => !c)} className="px-3 py-2 rounded-xl border border-slate-300 text-xs font-bold cursor-pointer">{cam ? pick('Stop camera', 'إيقاف الكاميرا') : pick('Scan with camera', 'سكان بالكاميرا')}</button>}
        </form>
        {qtyError && <p id="count-qty-err" role="alert" className="text-xs text-rose-700">{qtyError}</p>}
        {cam && <video ref={videoRef} muted playsInline className="w-full max-w-sm rounded-xl bg-black" />}
        {pending && (
          <div role="group" aria-label={pick('Choose the lot', 'اختار التشغيلة')} className="bg-amber-50 border border-amber-200 rounded-xl p-3 space-y-2 text-xs">
            <div className="font-bold text-amber-900">{pick(pending.medicine_name_en || '', pending.medicine_name_ar || pending.medicine_name_en || '')}: {pick('which lot is this?', 'دي أنهي تشغيلة؟')}</div>
            <div className="flex flex-wrap gap-2">
              {pending.candidates.map((c) => (
                <button key={c.batch_id} type="button" onClick={() => scan(pending.barcode, { batch_number: c.batch_number, quantity: pending.quantity, mode: pending.mode })} className="px-3 py-1.5 rounded-lg bg-white border border-amber-300 font-bold cursor-pointer">
                  <span className="font-mono">{c.batch_number}</span> · {c.expiry_date || ''} · {pick('system', 'النظام')} {c.system_quantity}
                </button>
              ))}
              <button type="button" onClick={() => setPending(null)} className="px-3 py-1.5 rounded-lg text-slate-600 font-bold cursor-pointer">{pick('Skip', 'تخطي')}</button>
            </div>
          </div>
        )}
      </div>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-2 text-xs">
        <div className="rounded-xl bg-white border border-slate-200 p-3">{pick('Units counted', 'وحدات معدودة')}<div className="font-extrabold text-sm tabular-nums">{detail.units_counted}</div></div>
        <div className="rounded-xl bg-white border border-slate-200 p-3">{pick('Lines with a difference', 'سطور بها فرق')}<div className="font-extrabold text-sm tabular-nums">{detail.lines_with_variance}</div></div>
        <div className="rounded-xl bg-white border border-slate-200 p-3">{pick('Difference in units', 'الفرق بالوحدات')}<div className="font-extrabold text-sm tabular-nums"><bdi dir="ltr">{detail.variance_units}</bdi></div>{detail.variance_value != null && <div className="text-slate-500 tabular-nums"><bdi dir="ltr">{money(detail.variance_value)}</bdi></div>}</div>
        <div className="rounded-xl bg-amber-50 border border-amber-200 p-3">{pick('Not scanned', 'ما اتعدش')}<div className="font-extrabold text-sm tabular-nums text-amber-800">{detail.uncounted_batches}</div></div>
      </div>
      {detail.rows.length === 0 ? <p className="text-sm text-slate-500 p-6 text-center">{pick('Nothing counted yet. Scan the first box.', 'لسه ما اتعدش حاجة. اعمل سكان لأول علبة.')}</p> : (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
          <table className="w-full">
            <thead className="bg-slate-50"><tr>
              <th className={th}>{pick('Medicine', 'الدواء')}</th><th className={th}>{pick('Lot', 'التشغيلة')}</th><th className={th}>{pick('Expiry', 'الصلاحية')}</th>
              <th className={th}>{pick('Counted', 'المعدود')}</th><th className={th}>{pick('System', 'النظام')}</th><th className={th}>{pick('Difference', 'الفرق')}</th><th className={th}></th>
            </tr></thead>
            <tbody className="divide-y divide-slate-100">
              {detail.rows.map((r) => (
                <tr key={r.batch_id}>
                  <td className="px-3 py-2.5 text-xs font-medium">{pick(r.medicine_name_en, r.medicine_name_ar || r.medicine_name_en)}</td>
                  <td className={`${td} font-mono`}>{r.batch_number}</td>
                  <td className={`${td} whitespace-nowrap`}>{r.expiry_date || ''}</td>
                  <td className={`${td} font-bold`}>{r.counted_quantity}</td>
                  <td className={td}>{r.system_at_scan}</td>
                  <td className={`${td} font-bold ${r.variance === 0 ? 'text-slate-500' : r.variance < 0 ? 'text-rose-700' : 'text-emerald-700'}`}><bdi dir="ltr">{r.variance > 0 ? `+${r.variance}` : r.variance}</bdi></td>
                  <td className="px-3 py-2.5"><button type="button" onClick={() => removeLine(r)} className="px-2 py-1 rounded-lg text-xs font-bold text-rose-700 cursor-pointer">{pick('Remove', 'حذف')}</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="flex gap-2">
        <button type="button" disabled={detail.rows.length === 0} onClick={apply} className="px-4 py-2 rounded-xl bg-emerald-700 text-white text-xs font-bold cursor-pointer disabled:opacity-40">{pick('Apply the count', 'تطبيق الجرد')}</button>
        <button type="button" onClick={cancel} className="px-4 py-2 rounded-xl border border-slate-300 text-xs font-bold cursor-pointer">{pick('Cancel the count', 'إلغاء الجرد')}</button>
      </div>
    </div>
  );
};

import React, { useCallback, useEffect, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';

/** Returns above the owner's approval limit. The owner approves or rejects them here; everyone else sees their own
 *  waiting returns and their outcome, so a pharmacist knows the return did not vanish. */
export function ReturnApprovals() {
  const { user, lang, notify, money } = useApp();
  const ar = lang === 'ar';
  const isOwner = ['admin', 'owner'].includes(String(user?.role || ''));
  const L = (a: string, e: string) => (ar ? a : e);
  const [rows, setRows] = React.useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const [notes, setNotes] = useState<Record<number, string>>({});

  const load = useCallback(async () => {
    try {
      const res = await apiRequest('/api/return-approval-requests?status=pending');
      setRows(Array.isArray(res) ? res : []);
    } catch {
      setRows([]); // the panel is a courtesy; a failed read must never block the till
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const act = async (fn: () => Promise<any>, ok: string) => {
    setBusy(true);
    try {
      await fn();
      notify(ok, 'success');
      await load();
    } catch (err: any) {
      notify(err.message, 'error');
    } finally {
      setBusy(false);
    }
  };

  if (!rows.length) return null;

  return (
    <div className="bg-white rounded-2xl border border-amber-200 p-4" data-testid="return-approvals">
      <div className="flex items-center justify-between mb-2">
        <h3 className="font-bold text-slate-900">{L('مرتجعات مستنية موافقة المالك', 'Returns waiting for the owner')}</h3>
        <span className="text-xs text-slate-500">{L('فوق حد الموافقة، مفيش كاش خرج لسه.', 'Above the approval limit. No cash has gone back yet.')}</span>
      </div>
      <div className="space-y-2">
        {rows.map((r) => (
          <div key={r.id} className="flex flex-wrap items-center gap-2 text-xs bg-amber-50 rounded-xl px-3 py-2">
            <span className="font-medium flex-1 min-w-[160px]">
              {L('مرتجع', 'Return')} #{r.id}{r.invoice_number ? ` ${L('على فاتورة', 'on invoice')} ${r.invoice_number}` : ''} — {L('القيمة', 'Value')} {money(r.refund_value ?? r.total)}
              <span className="text-slate-500"> · {L('كاش من الدرج', 'cash out')} {money(r.cash_out ?? r.total)}
                {(r.debt_cancelled ?? 0) > 0 ? ` · ${L('دين بيتلغي', 'debt cancelled')} ${money(r.debt_cancelled)}` : ''}
                {' · '}{r.refund_method}{r.requested_by?.en || r.requested_by?.ar ? ` • ${ar ? r.requested_by.ar : r.requested_by.en}` : ''}</span>
            </span>
            {isOwner ? (
              <>
                <button disabled={busy} onClick={() => act(() => apiRequest(`/api/return-approval-requests/${r.id}/approve`, { method: 'POST' }), L('اتوافق على المرتجع', 'Return approved'))}
                  className="px-3 py-1 rounded-lg bg-teal-700 text-white font-bold cursor-pointer">{L('موافقة', 'Approve')}</button>
                <input maxLength={255} aria-label={L('سبب الرفض', 'Reject reason')} placeholder={L('سبب الرفض', 'Reason')} value={notes[r.id] || ''}
                  onChange={(e) => setNotes({ ...notes, [r.id]: e.target.value })}
                  className="px-2 py-1 rounded-lg border border-slate-200 w-28" />
                <button disabled={busy || (notes[r.id] || '').trim().length < 3}
                  onClick={() => act(() => apiRequest(`/api/return-approval-requests/${r.id}/reject`, { method: 'POST', body: JSON.stringify({ note: notes[r.id] }) }), L('اترفض المرتجع', 'Return rejected'))}
                  className="px-3 py-1 rounded-lg bg-rose-600 disabled:opacity-50 text-white font-bold cursor-pointer">{L('رفض', 'Reject')}</button>
              </>
            ) : (
              <span className="text-slate-500">{L('مستني المالك', 'Waiting for the owner')}</span>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

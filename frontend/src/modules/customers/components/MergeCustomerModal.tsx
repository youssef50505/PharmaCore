import React, { useEffect, useState } from 'react';
import { X } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { customerRecordName } from '@/shared/lib/customerName';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { DialogBox } from '@/shared/ui/DialogBox';

/**
 * Joining two cards of the same person. The admin picks the card that stays, reads both cards and exactly
 * what moves, and only then merges. The merge carries the snapshot of that preview, so a card that changed
 * in between is refused instead of merged blind. Nothing here is automatic and nothing is bulk.
 */
export const MergeCustomerModal: React.FC<{ customer: any; onClose: () => void; onMerged: () => void }> = ({ customer, onClose, onMerged }) => {
  const { pick, money, notify, lang } = useApp();
  const guard = useSubmitGuard();
  const [query, setQuery] = useState('');
  const [options, setOptions] = useState<any[]>([]);
  const [target, setTarget] = useState<any>(null);
  const [preview, setPreview] = useState<any>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    if (query.trim().length < 2) { setOptions([]); return; }
    let alive = true;
    apiRequest<any[]>(`/api/customers?search=${encodeURIComponent(query.trim())}&limit=20`)
      .then((rows) => { if (alive) setOptions((rows || []).filter((r) => r.id !== customer.id)); })
      .catch(() => { if (alive) setOptions([]); });
    return () => { alive = false; };
  }, [query, customer.id]);

  const loadPreview = async (other: any) => {
    setTarget(other);
    setProblem(null);
    try {
      const p = await apiRequest<any>('/api/customers/merge/preview', {
        method: 'POST', body: JSON.stringify({ source_id: customer.id, target_id: other.id }),
      });
      setPreview(p);
    } catch (e: any) {
      setPreview(null);
      setProblem(e.message);
    }
  };

  const merge = () => guard(async () => {
    if (!preview) return;
    try {
      await apiRequest('/api/customers/merge', {
        method: 'POST',
        body: JSON.stringify({ source_id: customer.id, target_id: preview.target.id, snapshot: preview.snapshot }),
      });
      notify(pick('The two cards are one', 'الكارتين بقوا كارت واحد'));
      onMerged();
    } catch (e: any) {
      if (e.code === 'customer_merge_stale') {
        // Someone took a payment while this was on screen: show the cards again, do not merge stale numbers.
        await loadPreview(target);
        notify(pick('A card changed while you were reading. The cards are refreshed; check them again.', 'حاجة اتغيرت في الكروت وإنت بتقرأ. الكروت اتحدثت، راجعها تاني.'), 'error');
      } else {
        notify(e.message, 'error');
      }
    }
  });

  const cardLine = (card: any) => (
    <div className="rounded-xl border border-slate-200 p-3 space-y-1">
      <div className="font-bold text-slate-800">{customerRecordName(card, lang)}</div>
      <div className="text-sm text-slate-500" dir="ltr">{card.phone}</div>
      <div className="text-sm text-slate-600">
        {pick('Owes', 'عليه')}: {money(card.debt_balance)} · {pick('Points', 'نقاط')}: {card.loyalty_points}
      </div>
    </div>
  );

  return (
    <div className="fixed inset-0 z-50 bg-slate-900/40 flex items-center justify-center p-4" onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <DialogBox onClose={onClose} labelledBy="merge-cards-title" className="bg-white rounded-2xl w-full max-w-2xl p-5 space-y-4">
        <div className="flex items-center justify-between">
          <h3 id="merge-cards-title" className="font-bold text-slate-800">{pick('Join two cards of the same person', 'دمج كارتين لنفس العميل')}</h3>
          <button onClick={onClose} className="p-1.5 rounded-lg hover:bg-slate-100 cursor-pointer" aria-label={pick('Close', 'إغلاق')}>
            <X className="w-4 h-4" />
          </button>
        </div>

        <p className="text-sm text-slate-600">
          {pick('The card you opened is the one that goes. Its invoices, payments, insurance and points move to the card you choose, and it is set inactive, not deleted.',
            'الكارت اللي فتحته هو اللي هيتشال. فواتيره ودفعاته وتأمينه ونقاطه بتتنقل للكارت اللي هتختاره، وهو بيتوقف مش بيتمسح.')}
        </p>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div>
            <div className="text-xs font-semibold text-slate-500 mb-1">{pick('Card that goes', 'الكارت اللي هيتشال')}</div>
            {cardLine(preview?.source || customer)}
          </div>
          <div>
            <div className="text-xs font-semibold text-slate-500 mb-1">{pick('Card that stays', 'الكارت اللي هيفضل')}</div>
            {preview?.target ? cardLine(preview.target) : (
              <div className="space-y-2">
                <input
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder={pick('Search by name or phone', 'دوّر بالاسم أو الرقم')}
                  className="w-full px-3 py-2 rounded-xl border border-slate-200 text-sm"
                  aria-label={pick('Search by name or phone', 'دوّر بالاسم أو الرقم')}
                />
                {options.slice(0, 6).map((o) => (
                  <button key={o.id} onClick={() => loadPreview(o)}
                    className="w-full text-start px-3 py-2 rounded-xl border border-slate-200 hover:bg-slate-50 text-sm cursor-pointer">
                    {customerRecordName(o, lang)} <span className="text-slate-400" dir="ltr">{o.phone}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>

        {problem && <div className="text-sm text-rose-700 bg-rose-50 rounded-xl p-3">{problem}</div>}

        {preview && (
          <div className="rounded-xl bg-slate-50 p-3 space-y-1 text-sm text-slate-700">
            <div>
              {pick('Moving', 'هيتنقل')}: {preview.moves.invoices} {pick('invoices', 'فاتورة')} · {preview.moves.payments} {pick('payments', 'دفعة')} · {preview.moves.policies} {pick('insurance', 'تأمين')}
            </div>
            <div>
              {pick('After the merge', 'بعد الدمج')}: {pick('owes', 'عليه')} {money(preview.after.debt)} · {pick('points', 'نقاط')} {preview.after.points}
            </div>
            {(preview.warnings || []).map((w: string, i: number) => (
              <div key={i} className="text-amber-700">{w}</div>
            ))}
          </div>
        )}

        <div className="flex items-center justify-end gap-2">
          <button onClick={onClose} className="px-4 py-2 rounded-xl bg-slate-100 hover:bg-slate-200 font-semibold cursor-pointer">
            {pick('Cancel', 'إلغاء')}
          </button>
          <button onClick={merge} disabled={!preview}
            className="px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 disabled:opacity-40 text-white font-semibold cursor-pointer">
            {pick('Merge the two cards', 'دمج الكارتين')}
          </button>
        </div>
      </DialogBox>
    </div>
  );
};

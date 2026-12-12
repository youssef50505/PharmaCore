import React, { useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatDate } from '@/shared/i18n/i18n';
import { DialogBox } from '@/shared/ui/DialogBox';
import { DateField } from '@/shared/ui/DateField';

/**
 * Correct a batch's expiry date.
 *
 * The expiry is the field that decides whether the boxes may be sold, and until the correction route existed a typo
 * in it was permanent: the shop either sold expired stock or wrote off good stock. The server owns the rules (dates
 * after manufacture, no rewriting of disposed / returned / recalled stock, no twin of an existing active batch), so
 * this dialog only collects the date and shows what the server said.
 *
 * What the person is told before they save: the status follows the date in both directions, and past movements keep
 * their own date - a sale already invoiced is not re-dated by correcting the lot it came from.
 */
export const BatchExpiryDialog: React.FC<{
  batch: any;
  onClose: () => void;
  onSaved: () => void;
}> = ({ batch, onClose, onSaved }) => {
  const { lang, pick, notify } = useApp();
  const [date, setDate] = useState<string>(batch.expiry_date || '');
  const [saving, setSaving] = useState(false);
  const unchanged = date === batch.expiry_date;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!date || unchanged || saving) return;
    setSaving(true);
    try {
      const res = await apiRequest(`/api/medicines/batches/${batch.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ expiry_date: date }),
      });
      notify(
        lang === 'ar'
          ? `تم تصحيح صلاحية التشغيلة ${batch.batch_number}: ${formatDate(batch.expiry_date, lang)} ← ${formatDate(res.expiry_date, lang)}`
          : `Expiry of batch ${batch.batch_number} corrected: ${formatDate(batch.expiry_date, lang)} -> ${formatDate(res.expiry_date, lang)}`,
      );
      onSaved();
      onClose();
    } catch (err: any) {
      // the server localises the refusal (expiry before manufacture, stock off the shelf, a twin batch)
      notify(err.message, 'error');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-slate-900/40 flex items-center justify-center p-4">
      <DialogBox
        onClose={() => !saving && onClose()}
        labelledBy="batch-expiry-title"
        className="bg-white rounded-2xl w-full max-w-md p-6 shadow-2xl space-y-4"
      >
        <div>
          <h3 id="batch-expiry-title" className="font-bold text-base">
            {pick('Correct the expiry date', 'تصحيح تاريخ الصلاحية')}
          </h3>
          <p className="text-xs text-slate-500 mt-1">
            {pick(batch.medicine_name_en, batch.medicine_name_ar)}
            {' · '}
            <span className="font-mono">{batch.batch_number}</span>
            {' · '}
            {pick(batch.branch_name_en, batch.branch_name_ar)}
          </p>
        </div>

        <form onSubmit={submit} className="space-y-3">
          <label className="block text-xs text-slate-600">
            {pick('Expiry date', 'تاريخ الصلاحية')}
            <DateField
              value={date}
              onChange={(v) => setDate(v)}
              ariaLabel={pick('Expiry date', 'تاريخ الصلاحية')}
              className="mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 text-sm"
            />
          </label>
          <p className="text-[11px] text-slate-500">
            {pick(
              `Currently ${formatDate(batch.expiry_date, lang)}. The status follows the new date: a date in the past makes the batch expired and unsellable, a date in the future makes it sellable again.`,
              `الحالي ${formatDate(batch.expiry_date, lang)}. الحالة بتتبع التاريخ الجديد: تاريخ فات يخلّي التشغيلة منتهية ومش هتتباع، وتاريخ جاي يرجّعها تتباع تاني.`,
            )}
          </p>
          <p className="text-[11px] text-amber-700 bg-amber-50 border border-amber-200 rounded-xl px-3 py-2">
            {pick(
              'Movements already recorded against this batch (sales, receipts, counts) keep their own date, and invoices already issued are not recalculated. The correction is written to the audit log with both dates.',
              'الحركات المسجلة بالفعل على التشغيلة دي (بيع، استلام، جرد) بتفضل بتاريخها، والفواتير اللي صدرت مش بتتحسب من جديد. التصحيح بيتسجل في سجل التدقيق بالتاريخين.',
            )}
          </p>
          <div className="flex items-center justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={onClose}
              disabled={saving}
              className="px-3 py-2 rounded-xl text-xs font-semibold text-slate-600 hover:bg-slate-100 cursor-pointer disabled:opacity-60"
            >
              {pick('Cancel', 'إلغاء')}
            </button>
            <button
              type="submit"
              disabled={saving || unchanged || !date}
              className="px-4 py-2 rounded-xl bg-teal-700 text-white text-xs font-semibold cursor-pointer disabled:opacity-60"
            >
              {saving ? pick('Saving...', 'جاري الحفظ...') : pick('Save', 'حفظ')}
            </button>
          </div>
        </form>
      </DialogBox>
    </div>
  );
};

import React, { useRef, useState } from 'react';
import { CheckCircle2, Download, FileSpreadsheet, Upload, X } from 'lucide-react';
import { apiDownload } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatSize, formatNum } from '@/shared/i18n/i18n';
import { DialogBox } from '@/shared/ui/DialogBox';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { MAX_FILE_BYTES,
  applyContactsImport,
  checkContactsFile,
  ContactsImportKind,
  ContactsImportReport,
  previewContactsImport,
} from '@/shared/lib/contactsImport';

/** Import customers or suppliers from a CSV/XLSX file: pick a file, review the preview, confirm, apply.
 *  Preview writes nothing; apply sends the same file with the preview's SHA-256. */
export const ContactsImportDialog: React.FC<{
  kind: ContactsImportKind;
  onClose: () => void;
  onApplied: () => void;
}> = ({ kind, onClose, onApplied }) => {
  const { pick, notify } = useApp();
  const [file, setFile] = useState<File | null>(null);
  const [report, setReport] = useState<ContactsImportReport | null>(null);
  const [applied, setApplied] = useState<ContactsImportReport | null>(null);
  const [label, setLabel] = useState('');
  const [busy, setBusy] = useState<'preview' | 'apply' | null>(null);
  const [confirming, setConfirming] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const guard = useSubmitGuard();

  const num = (n: number) => formatNum(n);
  const title = kind === 'customers' ? pick('Import customers', 'استيراد العملاء') : pick('Import suppliers', 'استيراد الموردين');

  const fileError = (code: string): string => {
    if (code === 'old_excel') return pick('Old .xls files are not supported. Save the sheet as .xlsx or CSV and try again.', 'ملفات .xls القديمة مش مدعومة. احفظ الشيت كـ .xlsx أو CSV وجرّب تاني.');
    if (code === 'too_big') return pick(`The file is larger than ${formatSize(MAX_FILE_BYTES, 'en')}.`, `الملف أكبر من ${formatSize(MAX_FILE_BYTES, 'ar')}.`);
    if (code === 'empty') return pick('The file is empty.', 'الملف فاضي.');
    return pick('Upload a .csv or .xlsx file.', 'ارفع ملف .csv أو .xlsx.');
  };

  const pickFile = (f: File | null) => {
    // a new file makes any old preview stale: it must be run again before apply
    setFile(f);
    setReport(null);
    setApplied(null);
    setConfirming(false);
    if (f) {
      const check = checkContactsFile(f);
      if (check !== 'ok') {
        notify(fileError(check), 'error');
        setFile(null);
        if (inputRef.current) inputRef.current.value = '';
      }
    }
  };

  const runPreview = () => file && guard(async () => {
    setBusy('preview');
    try {
      setReport(await previewContactsImport(kind, file));
    } catch (e: any) {
      notify(e?.message, 'error');
    } finally {
      setBusy(null);
    }
  });

  const runApply = () => file && report && guard(async () => {
    setBusy('apply');
    try {
      const res = await applyContactsImport(kind, file, report.file_sha256, label);
      setApplied(res);
      setConfirming(false);
      // stay open on the done state (run id + counts) until the user closes;
      // onApplied (list refresh + close) fires from handleClose below.
      // Reversal: restore the single `onApplied();` call here and drop the applied branch in handleClose.
    } catch (e: any) {
      // the file changed or a row was taken: the preview is no longer true, start over
      setConfirming(false);
      setReport(null);
      notify(e?.message, 'error');
    } finally {
      setBusy(null);
    }
  });

  const handleClose = () => {
    if (busy !== null) return;
    if (applied) onApplied();
    else onClose();
  };

  const counts = report?.counts ?? {};
  const createCount = counts.create ?? 0;
  const existingCount = counts.existing ?? 0;
  const errorCount = counts.error ?? 0;

  return (
    <div className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4" data-testid="contacts-import-dialog">
      <DialogBox onClose={handleClose} labelledBy="contacts-import-title"
                 className="bg-white rounded-3xl w-full max-w-2xl max-h-[90vh] overflow-y-auto p-6 shadow-2xl space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 id="contacts-import-title" className="text-lg font-bold text-slate-900">{title}</h2>
            <p className="text-xs text-slate-500 mt-1">
              {pick('Bring your list from Excel or your old system. You review every row before anything is saved; rows that already exist are left untouched.',
                    'انقل قايمتك من إكسل أو النظام القديم. بتراجع كل صف قبل ما يتحفظ أي حاجة؛ والصفوف الموجودة بتتساب زي ما هي.')}
            </p>
          </div>
          <button onClick={handleClose} aria-label={pick('Close', 'إغلاق')}
                  className="p-1.5 rounded-lg hover:bg-slate-100 cursor-pointer">
            <X className="w-4 h-4 text-slate-500" />
          </button>
        </div>

        <button
          onClick={() => apiDownload(`/api/contacts/import/template/${kind}`, `pharmacore_${kind}_template.csv`).catch((e: any) => notify(e?.message, 'error'))}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-bold cursor-pointer">
          <Download className="w-4 h-4" />
          {pick('Download an empty template', 'نزّل نموذج فاضي')}
        </button>

        <label className="flex items-center gap-3 px-4 py-3 rounded-2xl border-2 border-dashed border-slate-300 hover:border-teal-500 cursor-pointer">
          <FileSpreadsheet className="w-5 h-5 text-teal-700" />
          <span className="text-sm text-slate-700">{file ? file.name : pick('Choose a .csv or .xlsx file', 'اختار ملف .csv أو .xlsx')}</span>
          <input ref={inputRef} type="file" accept=".csv,.txt,.xlsx" className="hidden" data-testid="contacts-import-file"
                 onChange={(e) => pickFile(e.target.files?.[0] ?? null)} />
        </label>

        {file && !report && !applied && (
          <button onClick={runPreview} disabled={busy !== null}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-xs font-bold cursor-pointer">
            <Upload className="w-4 h-4" />
            {busy === 'preview' ? pick('Reading...', 'جاري القراءة...') : pick('Preview', 'معاينة')}
          </button>
        )}

        {report && !applied && (
          <div className="space-y-3" data-testid="contacts-import-preview">
            <div className="flex flex-wrap gap-2 text-xs font-bold">
              <span className="px-2.5 py-1 rounded-lg bg-teal-50 text-teal-700">{pick('New', 'جديد')}: {num(createCount)}</span>
              <span className="px-2.5 py-1 rounded-lg bg-slate-100 text-slate-600">{pick('Already exists (left untouched)', 'موجود بالفعل (هيتساب زي ما هو)')}: {num(existingCount)}</span>
              <span className="px-2.5 py-1 rounded-lg bg-rose-50 text-rose-700">{pick('Problems', 'مشاكل')}: {num(errorCount)}</span>
            </div>
            {report.columns_ignored.length > 0 && (
              <p className="text-xs text-amber-700 bg-amber-50 rounded-lg px-3 py-2">
                {pick('Columns not recognized (ignored)', 'أعمدة مش متعرف عليها (اتجاهلت)')}: {report.columns_ignored.join(', ')}
              </p>
            )}
            <div className="max-h-64 overflow-y-auto rounded-xl border border-slate-200">
              <table className="w-full text-xs">
                <thead className="bg-slate-50 text-slate-500 sticky top-0">
                  <tr>
                    <th className="px-3 py-2 text-start font-medium">{pick('Row', 'الصف')}</th>
                    <th className="px-3 py-2 text-start font-medium">{pick('Name', 'الاسم')}</th>
                    <th className="px-3 py-2 text-start font-medium">{pick('Result', 'النتيجة')}</th>
                  </tr>
                </thead>
                <tbody>
                  {report.items.map((it, i) => (
                    <tr key={i} className="border-t border-slate-100">
                      <td className="px-3 py-1.5 font-mono text-slate-500">{num(it.line)}</td>
                      <td className="px-3 py-1.5">{it.name}</td>
                      <td className="px-3 py-1.5">
                        {it.action === 'create' && (
                          <span className="text-teal-700 font-bold">
                            {pick('Will be added', 'هيتحفظ')}
                            {it.message_en && it.message_ar ? <span className="font-normal text-amber-700"> — {pick(it.message_en, it.message_ar)}</span> : null}
                          </span>
                        )}
                        {it.action === 'existing' && <span className="text-slate-500">{pick('Exists', 'موجود')}: {it.message_en && it.message_ar ? pick(it.message_en, it.message_ar) : ''}</span>}
                        {it.action === 'error' && <span className="text-rose-700">{pick(it.message_en, it.message_ar)}</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {report.items_truncated && <p className="px-3 py-2 text-[11px] text-slate-400">{pick('Showing the first rows only.', 'معروض أول صفوف بس.')}</p>}
            </div>
            {createCount > 0 ? (
              <div className="space-y-2">
                <input value={label} onChange={(e) => setLabel(e.target.value)} maxLength={160}
                       placeholder={pick('Label (optional), e.g. "old system export"', 'وصف اختياري، مثلاً «تصدير النظام القديم»')}
                       className="w-full px-3.5 py-2 rounded-xl border border-slate-200 text-sm outline-none focus:border-teal-600" />
                <button onClick={() => setConfirming(true)} disabled={busy !== null}
                        className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-xs font-bold cursor-pointer"
                        data-testid="contacts-import-apply">
                  {pick('Apply', 'نفّذ')} ({num(createCount)})
                </button>
              </div>
            ) : (
              <p className="text-xs text-slate-500">{pick('Nothing to apply: every row already exists or has a problem.', 'لا يوجد شيء يتنفّذ: كل الصفوف موجودة أو فيها مشكلة.')}</p>
            )}
          </div>
        )}

        {applied && (
          <div className="flex items-start gap-2 rounded-2xl bg-teal-50 border border-teal-200 p-4" data-testid="contacts-import-done">
            <CheckCircle2 className="w-5 h-5 text-teal-700 mt-0.5" />
            <div className="text-sm text-teal-900">
              <p className="font-bold">{pick('Done', 'تم')}</p>
              <p className="text-xs mt-1">
                {pick(`Added ${createCount}. Already existed: ${existingCount}. Problems: ${errorCount}. Run #${applied.run_id}.`,
                      `اتحفظ ${createCount}. موجود بالفعل: ${existingCount}. مشاكل: ${errorCount}. عملية رقم ${applied.run_id}.`)}
              </p>
            </div>
          </div>
        )}
      </DialogBox>

      {confirming && (
        <div className="fixed inset-0 z-[60] bg-black/50 flex items-center justify-center p-4">
          <DialogBox onClose={() => busy === null && setConfirming(false)} labelledBy="contacts-import-confirm-title"
                     className="bg-white rounded-3xl w-full max-w-md p-6 shadow-2xl space-y-4">
            <h3 id="contacts-import-confirm-title" className="font-bold text-slate-900">{pick('Apply the import?', 'تنفيذ الاستيراد؟')}</h3>
            <p className="text-sm text-slate-600">
              {pick(`${createCount} new ${kind === 'customers' ? 'customers' : 'suppliers'} will be added. Existing records are not changed.`,
                    `هيتحفظ ${createCount} ${kind === 'customers' ? 'عميل' : 'مورد'} جديد. السجلات الموجودة مش بتتغيّر.`)}
            </p>
            <div className="flex gap-2 justify-end">
              <button onClick={() => setConfirming(false)} disabled={busy !== null}
                      className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold cursor-pointer">{pick('Back', 'رجوع')}</button>
              <button onClick={runApply} disabled={busy !== null}
                      className="px-4 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-xs font-bold cursor-pointer"
                      data-testid="contacts-import-confirm-apply">
                {busy === 'apply' ? pick('Applying...', 'جاري التنفيذ...') : pick('Apply now', 'نفّذ دلوقتي')}
              </button>
            </div>
          </DialogBox>
        </div>
      )}
    </div>
  );
};

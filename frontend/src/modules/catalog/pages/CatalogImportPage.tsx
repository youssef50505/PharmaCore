import React, { useRef, useState } from 'react';
import { AlertTriangle, ArrowLeft, ArrowRight, CheckCircle2, Download, FileSpreadsheet, History, Upload } from 'lucide-react';
import { apiDownload } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatSize, formatNum } from '@/shared/i18n/i18n';
import { DialogBox } from '@/shared/ui/DialogBox';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import {
  applyImport,
  canImportCatalog,
  checkImportFile,
  clampPct,
  DEFAULT_OPTIONS,
  FileCheck,
  ImportKind,
  ImportOptionsState,
  ImportReport,
  MAX_FILE_BYTES,
  previewImport,
  writeSummary,
} from '@/modules/catalog/lib/catalogImport';
import { ImportItemsTable } from '@/modules/catalog/components/ImportItemsTable';
import { ImportRunsPanel } from '@/modules/catalog/components/ImportRunsPanel';
import { digitsToAscii } from '@/shared/lib/countInput';

type Tab = 'import' | 'runs';

interface PreviewContext {
  kind: ImportKind;
  file: File;
  options: ImportOptionsState;
}

/** Import a product list or an official price list: choose a file, review the preview, confirm, apply.
 *  Preview writes nothing; apply sends the same file with the preview's SHA-256 so the reviewed file is the written file. */
export const CatalogImportPage: React.FC<{ onBack?: () => void }> = ({ onBack }) => {
  const { user, lang, pick, notify } = useApp();
  const guard = useSubmitGuard();
  const fileRef = useRef<HTMLInputElement>(null);
  const [tab, setTab] = useState<Tab>('import');
  const [kind, setKind] = useState<ImportKind>('catalog');
  const [file, setFile] = useState<File | null>(null);
  const [options, setOptions] = useState<ImportOptionsState>(DEFAULT_OPTIONS);
  const [label, setLabel] = useState('');
  const [report, setReport] = useState<ImportReport | null>(null);
  const [ctx, setCtx] = useState<PreviewContext | null>(null);
  const [busy, setBusy] = useState<'preview' | 'apply' | null>(null);
  const [error, setError] = useState('');
  const [confirming, setConfirming] = useState(false);
  const [confirmDup, setConfirmDup] = useState(false);
  const [done, setDone] = useState<ImportReport | null>(null);
  const [runsKey, setRunsKey] = useState(0);
  const [dragOver, setDragOver] = useState(false);
  const num = (n: number) => formatNum(n, lang);
  const Back = lang === 'ar' ? ArrowRight : ArrowLeft;

  if (!canImportCatalog(user?.role)) {
    return (
      <div className="bg-white rounded-2xl border border-slate-200 p-8 text-center text-sm text-slate-600" role="alert">
        {pick('Only the owner and the pharmacist can import the catalog.', 'استيراد الكتالوج متاح للمالك والصيدلي بس.')}
      </div>
    );
  }

  const fileProblem = (c: FileCheck): string => {
    switch (c) {
      case 'old_excel':
        return pick('Old .xls files are not supported. Save the sheet as .xlsx or CSV and try again.', 'ملفات .xls القديمة مش مدعومة. احفظ الشيت كـ .xlsx أو CSV وجرّب تاني.');
      case 'bad_type':
        return pick('Choose a CSV or .xlsx file.', 'اختار ملف CSV أو .xlsx.');
      case 'empty':
        return pick('The file is empty.', 'الملف فاضي.');
      case 'too_big':
        return pick(`The file is larger than ${formatSize(MAX_FILE_BYTES, lang)}.`, `الملف أكبر من ${formatSize(MAX_FILE_BYTES, lang)}.`);
      default:
        return '';
    }
  };

  // any change to the file, the kind or an option makes the old preview stale: it must be run again before apply
  const resetPreview = () => {
    setReport(null);
    setCtx(null);
    setError('');
    setDone(null);
  };

  const chooseFile = (f: File | null) => {
    resetPreview();
    if (!f) {
      setFile(null);
      return;
    }
    const problem = fileProblem(checkImportFile(f));
    if (problem) {
      setFile(null);
      setError(problem);
      return;
    }
    setFile(f);
  };

  const setOpt = <K extends keyof ImportOptionsState>(k: K, v: ImportOptionsState[K]) => {
    resetPreview();
    setOptions((o) => ({ ...o, [k]: v }));
  };

  const runPreview = () =>
    guard(async () => {
      if (!file) return;
      setBusy('preview');
      setError('');
      setDone(null);
      try {
        const rep = await previewImport(kind, file, options);
        setReport(rep);
        setCtx({ kind, file, options: { ...options, max_price_change_pct: clampPct(options.max_price_change_pct) } });
      } catch (e: any) {
        setReport(null);
        setCtx(null);
        setError(e?.message || pick('Could not read the file.', 'مقدرناش نقرا الملف.'));
      } finally {
        setBusy(null);
      }
    });

  const runApply = () =>
    guard(async () => {
      if (!ctx || !report) return;
      setBusy('apply');
      try {
        const res = await applyImport(ctx.kind, ctx.file, ctx.options, report.file_sha256, label, confirmDup);
        setDone(res);
        setConfirmDup(false);
        setReport(null);
        setCtx(null);
        setFile(null);
        setLabel('');
        if (fileRef.current) fileRef.current.value = '';
        setRunsKey((n) => n + 1);
        notify(pick('Import applied.', 'تم تنفيذ الاستيراد.'), 'success');
      } catch (e: any) {
        setError(e?.message || pick('The import was not applied.', 'الاستيراد ماتنفّذش.'));
        // the file changed or a code was taken: the preview is no longer true, start over
        if (e?.code === 'file_changed' || e?.code === 'code_taken') {
          setReport(null);
          setCtx(null);
        }
      } finally {
        setBusy(null);
        setConfirming(false);
      }
    });

  const sum = report ? writeSummary(report.counts) : null;
  const heldCount = report?.counts.held ?? 0;

  return (
    <div className="space-y-5">
      <div className="bg-white rounded-2xl border border-slate-200 p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          {onBack && (
            <button type="button" onClick={onBack} aria-label={pick('Back to medicines', 'رجوع للأدوية')} className="p-2 rounded-xl hover:bg-slate-100 cursor-pointer">
              <Back className="w-5 h-5" />
            </button>
          )}
          <div>
            <h2 className="font-extrabold text-slate-900">{pick('Import catalog and official prices', 'استيراد الكتالوج وأسعار الجمهور')}</h2>
            <p className="text-xs text-slate-500">{pick('Preview first. Nothing is saved until you confirm.', 'معاينة الأول. مفيش حاجة بتتحفظ غير لما تأكد.')}</p>
          </div>
        </div>
        <div className="inline-flex rounded-xl bg-slate-100 p-1" role="tablist">
          {(['import', 'runs'] as Tab[]).map((id) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={tab === id}
              onClick={() => setTab(id)}
              className={`px-4 py-1.5 rounded-lg text-xs font-bold cursor-pointer inline-flex items-center gap-1.5 ${tab === id ? 'bg-white text-teal-800 shadow-sm' : 'text-slate-600'}`}
            >
              {id === 'import' ? <Upload className="w-3.5 h-3.5" /> : <History className="w-3.5 h-3.5" />}
              {id === 'import' ? pick('New import', 'استيراد جديد') : pick('History', 'السجل')}
            </button>
          ))}
        </div>
      </div>

      {tab === 'runs' && <ImportRunsPanel refreshKey={runsKey} openRunId={done?.run_id ?? null} />}

      {tab === 'import' && (
        <>
          {done && (
            <div className="bg-emerald-50 border border-emerald-200 rounded-2xl p-4 flex items-start gap-3" role="status" data-testid="import-done">
              <CheckCircle2 className="w-5 h-5 text-emerald-700 mt-0.5" />
              <div className="text-sm text-emerald-900 space-y-1">
                <p className="font-bold">
                  {pick('Import applied', 'تم تنفيذ الاستيراد')} #{num(done.run_id ?? 0)}
                </p>
                <p className="text-xs">
                  {pick(
                    `${num(done.stats.created ?? 0)} new, ${num(done.stats.updated ?? 0)} updated, ${num(done.stats.official_prices ?? 0)} official prices, ${num(done.stats.selling_prices ?? 0)} selling prices changed, ${num(done.stats.batches_capped ?? 0)} shelf batches capped.${done.stats.opening_units ? ` Opening stock: ${num(done.stats.opening_units)} units in ${num(done.stats.opening_batches ?? 0)} batches.` : ''}`,
                    `${num(done.stats.created ?? 0)} جديد، ${num(done.stats.updated ?? 0)} اتحدّث، ${num(done.stats.official_prices ?? 0)} سعر جمهور، ${num(done.stats.selling_prices ?? 0)} سعر بيع اتغيّر، ${num(done.stats.batches_capped ?? 0)} تشغيلة اتقلّلت.${done.stats.opening_units ? ` رصيد افتتاحي: ${num(done.stats.opening_units)} وحدة في ${num(done.stats.opening_batches ?? 0)} تشغيلة.` : ''}`,
                  )}
                </p>
                <button type="button" onClick={() => setTab('runs')} className="text-xs font-bold underline cursor-pointer">
                  {pick('Open the history', 'افتح السجل')}
                </button>
              </div>
            </div>
          )}

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {(['catalog', 'price-list'] as ImportKind[]).map((k) => (
              <button
                key={k}
                type="button"
                aria-pressed={kind === k}
                onClick={() => {
                  resetPreview();
                  setKind(k);
                }}
                className={`text-start p-4 rounded-2xl border cursor-pointer ${kind === k ? 'border-teal-600 bg-teal-50' : 'border-slate-200 bg-white hover:bg-slate-50'}`}
              >
                <span className="block font-bold text-slate-900 text-sm">{k === 'catalog' ? pick('Product list', 'قائمة أصناف') : pick('Official price list', 'قائمة أسعار الجمهور')}</span>
                <span className="block text-xs text-slate-500 mt-1">
                  {k === 'catalog'
                    ? pick('Adds new medicines and fills missing data. Also loads official prices.', 'بيضيف أدوية جديدة وبيكمّل البيانات الناقصة، وبيحمّل أسعار الجمهور كمان.')
                    : pick('Changes prices only. Never creates medicines.', 'بيغيّر الأسعار بس، ومبيضيفش أدوية.')}
                </span>
              </button>
            ))}
          </div>

          <div className="bg-white rounded-2xl border border-slate-200 p-5 space-y-4">
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragOver(true);
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragOver(false);
                chooseFile(e.dataTransfer.files?.[0] ?? null);
              }}
              className={`rounded-2xl border-2 border-dashed p-6 text-center ${dragOver ? 'border-teal-600 bg-teal-50' : 'border-slate-300'}`}
            >
              <FileSpreadsheet className="w-8 h-8 text-teal-700 mx-auto mb-2" />
              <input
                ref={fileRef}
                type="file"
                accept=".csv,.xlsx,.txt"
                aria-label={pick('Choose a file', 'اختار ملف')}
                className="hidden"
                onChange={(e) => chooseFile(e.target.files?.[0] ?? null)}
              />
              <button type="button" onClick={() => fileRef.current?.click()} className="px-4 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer">
                {pick('Choose file', 'اختار ملف')}
              </button>
              <p className="text-xs text-slate-500 mt-2">{pick(`or drop a CSV or .xlsx file here (up to ${formatSize(MAX_FILE_BYTES, 'en')})`, `أو اسحب ملف CSV أو .xlsx هنا (لحد ${formatSize(MAX_FILE_BYTES, 'ar')})`)}</p>
              {file && (
                <p className="mt-2 text-sm font-semibold text-slate-800" dir="auto" data-testid="chosen-file">
                  {file.name}
                </p>
              )}
              <button
                type="button"
                onClick={() => apiDownload(`/api/catalog/import/template/${kind}`, `pharmacore_${kind.replace('-', '_')}_template.csv`).catch((e: any) => notify(e?.message, 'error'))}
                className="mt-3 inline-flex items-center gap-1.5 text-xs font-bold text-teal-800 underline cursor-pointer"
              >
                <Download className="w-3.5 h-3.5" />
                {pick('Download an empty template', 'نزّل نموذج فاضي')}
              </button>
              {kind === 'catalog' && (
                <p className="mt-3 text-[11px] text-slate-600 text-start bg-slate-50 rounded-xl px-3 py-2" data-testid="opening-stock-hint">
                  {pick(
                    'Opening stock: add the columns quantity, expiry_date (required with a quantity) and batch_number (optional). Each row creates one batch and one stock entry. A row with a quantity but no expiry date is skipped.',
                    'رصيد أول المدة: ضيف الأعمدة quantity (الكمية) و expiry_date (تاريخ الصلاحية، لازم مع الكمية) و batch_number (رقم التشغيلة، اختياري). كل صف بيعمل تشغيلة واحدة وحركة مخزون. الصف اللي فيه كمية من غير تاريخ صلاحية بيتخطّى.',
                  )}
                </p>
              )}
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
              {kind === 'catalog' && (
                <>
                  <Check
                    checked={options.overwrite}
                    onChange={(v) => setOpt('overwrite', v)}
                    title={pick('Replace existing values', 'استبدل القيم الموجودة')}
                    hint={pick('Off: only blanks are filled and your own prices stay.', 'مقفول: بيكمّل الفاضي بس وأسعارك زي ما هي.')}
                  />
                  <Check
                    checked={options.generate_missing_barcodes}
                    onChange={(v) => setOpt('generate_missing_barcodes', v)}
                    title={pick('Create in-store barcodes', 'اعمل باركود داخلي')}
                    hint={pick('For rows with no barcode at all. Otherwise those rows are skipped.', 'للصفوف اللي مفيهاش باركود خالص. غير كده بتتخطّى.')}
                  />
                  <Check
                    checked={options.add_stock_to_existing}
                    onChange={(v) => setOpt('add_stock_to_existing', v)}
                    title={pick('Add stock to medicines that already exist', 'ضيف الكمية للأدوية الموجودة')}
                    hint={pick('Off: quantities only apply to new medicines. On: each row adds a new batch to an existing medicine.', 'مقفول: الكميات بتتسجّل للأدوية الجديدة بس. مفتوح: كل صف بيضيف تشغيلة جديدة لدوا موجود.')}
                  />
                </>
              )}
              <Check
                checked={options.allow_large_price_changes}
                onChange={(v) => setOpt('allow_large_price_changes', v)}
                title={pick('Allow large price changes', 'اسمح بتغييرات الأسعار الكبيرة')}
                hint={pick('Off: a price move above the limit is held, not applied.', 'مقفول: أي تغيير فوق الحد بيتعلّق ومبيتنفّذش.')}
              />
              <label className="flex items-center justify-between gap-3 p-3 rounded-xl border border-slate-200 bg-white">
                <span className="text-xs font-bold text-slate-800">{pick('Large change limit (%)', 'حد التغيير الكبير (٪)')}</span>
                <input
                  type="text"
                  inputMode="numeric"
                  dir="ltr"
                  value={options.max_price_change_pct}
                  onChange={(e) => {
                    // text so an Arabic keyboard works (٥٠)
                    const raw = digitsToAscii(e.target.value).replace(/[^0-9]/g, '');
                    if (raw !== '') setOpt('max_price_change_pct', Number(raw));
                  }}
                  className="w-20 px-2 py-1.5 rounded-lg border border-slate-200 text-sm text-center"
                  aria-label={pick('Large change limit (%)', 'حد التغيير الكبير (٪)')}
                />
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-3">
              <button
                type="button"
                onClick={runPreview}
                disabled={!file || busy !== null}
                className="px-5 py-2.5 rounded-xl bg-slate-900 hover:bg-slate-800 text-white text-xs font-bold cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
              >
                {busy === 'preview' ? pick('Reading...', 'جاري القراءة...') : pick('Preview', 'معاينة')}
              </button>
              {!file && <span className="text-xs text-slate-400">{pick('Choose a file first.', 'اختار ملف الأول.')}</span>}
            </div>

            {error && (
              <p className="text-sm text-rose-700 bg-rose-50 border border-rose-200 rounded-xl px-3 py-2" role="alert">
                {error}
              </p>
            )}
          </div>

          {report && sum && ctx && (
            <div className="bg-white rounded-2xl border border-slate-200 p-5 space-y-4" data-testid="import-preview">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h3 className="font-bold text-slate-900">{pick('Preview', 'المعاينة')}</h3>
                  <p className="text-xs text-slate-500">
                    {pick(`${num(report.rows_in_file)} rows in the file.`, `${num(report.rows_in_file)} صف في الملف.`)}{' '}
                    {report.columns_ignored.length > 0 && (
                      <span dir="auto">
                        {pick('Ignored columns:', 'أعمدة اتجاهلت:')} {report.columns_ignored.join(', ')}
                      </span>
                    )}
                  </p>
                </div>
                <div className="flex flex-wrap gap-2 text-xs">
                  <Badge tone="bg-emerald-100 text-emerald-800" text={`${pick('New', 'جديد')} ${num(sum.create)}`} />
                  <Badge tone="bg-blue-100 text-blue-800" text={`${pick('Update', 'تحديث')} ${num(sum.update)}`} />
                  <Badge tone="bg-amber-100 text-amber-800" text={`${pick('Skipped', 'اتخطّى')} ${num(sum.skipped)}`} />
                  <Badge tone="bg-slate-100 text-slate-600" text={`${pick('No change', 'بدون تغيير')} ${num(sum.unchanged)}`} />
                </div>
              </div>

              {heldCount > 0 && (
                <p className="text-xs text-amber-900 bg-amber-50 border border-amber-200 rounded-xl px-3 py-2 flex items-start gap-2">
                  <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" />
                  <span>
                    {pick(
                      `Price changes held above the limit: ${num(heldCount)}. To apply them, turn on "Allow large price changes" and preview again.`,
                      `${num(heldCount)} تغيير سعر فوق الحد ومتعلّق. عشان تنفّذه فعّل "اسمح بتغييرات الأسعار الكبيرة" وعاين تاني.`,
                    )}
                  </span>
                </p>
              )}

              <ImportItemsTable items={report.items} counts={report.counts} total={report.items_total} truncated={report.items_truncated} />

              <div className="flex flex-wrap items-end justify-between gap-3 pt-2 border-t border-slate-100">
                <label className="flex-1 min-w-[220px] text-xs font-bold text-slate-600">
                  {pick('Note for the history (optional)', 'ملاحظة للسجل (اختياري)')}
                  <input
                    value={label}
                    maxLength={160}
                    onChange={(e) => setLabel(e.target.value)}
                    placeholder={pick('e.g. EDA price list, Nov 2026', 'مثال: قائمة أسعار الهيئة، نوفمبر ٢٠٢٦')}
                    className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200 text-sm font-normal"
                  />
                </label>
                <button
                  type="button"
                  disabled={sum.writes === 0 || busy !== null}
                  onClick={() => { setConfirmDup(false); setConfirming(true); }}
                  className="px-5 py-2.5 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  {pick('Apply import...', 'نفّذ الاستيراد...')}
                </button>
              </div>
              {sum.writes === 0 && (
                <p className="text-xs text-slate-500">{pick('Nothing to apply: every row is unchanged, held or has a problem.', 'لا يوجد شيء يتنفّذ: كل الصفوف بدون تغيير أو معلّقة أو فيها مشكلة.')}</p>
              )}
            </div>
          )}
        </>
      )}

      {confirming && report && sum && ctx && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <DialogBox onClose={() => busy === null && setConfirming(false)} labelledBy="import-confirm-title" className="bg-white rounded-3xl w-full max-w-md p-6 shadow-2xl space-y-4">
            <h3 id="import-confirm-title" className="font-bold text-lg text-slate-900">
              {pick('Apply this import?', 'تنفّذ الاستيراد ده؟')}
            </h3>
            <ul className="text-sm text-slate-700 space-y-1">
              <li dir="auto" className="font-semibold">{ctx.file.name}</li>
              <li>{pick(`${num(sum.create)} medicines will be created`, `${num(sum.create)} دوا هيتضاف`)}</li>
              <li>{pick(`${num(sum.update)} medicines will be updated`, `${num(sum.update)} دوا هيتحدّث`)}</li>
              <li>{pick(`${num(sum.skipped)} rows are skipped`, `${num(sum.skipped)} صف هيتخطّى`)}</li>
            </ul>
            {(ctx.options.overwrite || ctx.options.allow_large_price_changes) && (
              <p className="text-xs text-amber-900 bg-amber-50 border border-amber-200 rounded-xl px-3 py-2">
                {ctx.options.overwrite && pick('Existing values will be replaced. ', 'القيم الموجودة هتتستبدل. ')}
                {ctx.options.allow_large_price_changes && pick('Large price changes will be applied.', 'تغييرات الأسعار الكبيرة هتتنفّذ.')}
              </p>
            )}
            {report?.already_applied && (
              <label className="flex items-start gap-2 text-xs text-rose-900 bg-rose-50 border border-rose-200 rounded-xl px-3 py-2" data-testid="duplicate-file-warning">
                <input type="checkbox" checked={confirmDup} onChange={(e) => setConfirmDup(e.target.checked)} className="mt-0.5" />
                <span>
                  {pick(
                    `This exact file was already applied (run #${num(report.already_applied.run_id)}). Applying it again adds its opening stock a second time. Tick to confirm that is what you want.`,
                    `نفس الملف ده اتنفّذ قبل كده (عملية رقم ${num(report.already_applied.run_id)}). تنفيذه تاني هيضيف الكميات مرة تانية. علّم هنا لو ده مقصود.`,
                  )}
                </span>
              </label>
            )}
            <p className="text-xs text-slate-500">
              {pick(
                'It is saved all at once and every price change is recorded. Take a backup first if this is real data (Security and Backup).',
                'بيتحفظ كله مرة واحدة وكل تغيير سعر بيتسجّل. اعمل نسخة احتياطية الأول لو دي بيانات حقيقية (الأمان والنسخ الاحتياطي).',
              )}
            </p>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setConfirming(false)} disabled={busy !== null} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold cursor-pointer">
                {pick('Cancel', 'إلغاء')}
              </button>
              <button type="button" onClick={runApply} disabled={busy !== null || (!!report?.already_applied && !confirmDup)} className="px-5 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer disabled:opacity-50">
                {busy === 'apply' ? pick('Applying...', 'جاري التنفيذ...') : pick('Apply now', 'نفّذ دلوقتي')}
              </button>
            </div>
          </DialogBox>
        </div>
      )}
    </div>
  );
};

const Badge: React.FC<{ tone: string; text: string }> = ({ tone, text }) => <span className={`px-3 py-1 rounded-full font-bold ${tone}`}>{text}</span>;

const Check: React.FC<{ checked: boolean; onChange: (v: boolean) => void; title: string; hint: string }> = ({ checked, onChange, title, hint }) => (
  <label className="flex items-start gap-2.5 p-3 rounded-xl border border-slate-200 bg-white cursor-pointer">
    <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="mt-0.5 rounded text-teal-700" />
    <span>
      <span className="block text-xs font-bold text-slate-800">{title}</span>
      <span className="block text-[11px] text-slate-500">{hint}</span>
    </span>
  </label>
);

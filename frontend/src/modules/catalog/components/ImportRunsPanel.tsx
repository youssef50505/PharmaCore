import React, { useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { useApp } from '@/shared/state/AppContext';
import { formatNum } from '@/shared/i18n/i18n';
import { formatDateTime } from '@/shared/i18n/dateFormat';
import { fetchRun, fetchRuns, ImportRun, normalizeKind } from '@/modules/catalog/lib/catalogImport';
import { ImportItemsTable } from '@/modules/catalog/components/ImportItemsTable';

/** History of applied imports: who, when, which file, and what it changed. A row opens the skipped rows of that run. */
export const ImportRunsPanel: React.FC<{ refreshKey?: number; openRunId?: number | null }> = ({ refreshKey = 0, openRunId = null }) => {
  const { lang, pick, notify } = useApp();
  const [runs, setRuns] = useState<ImportRun[] | null>(null);
  const [open, setOpen] = useState<ImportRun | null>(null);
  const [loadingRun, setLoadingRun] = useState<number | null>(null);
  const [tick, setTick] = useState(0);
  const num = (n: number) => formatNum(n, lang);

  useEffect(() => {
    const ctl = new AbortController();
    setRuns(null);
    fetchRuns(undefined, ctl.signal)
      .then(setRuns)
      .catch((e: any) => {
        if (e?.name === 'AbortError') return;
        setRuns([]);
        notify(e?.message || pick('Could not load the import history.', 'مقدرناش نحمّل سجل الاستيراد.'), 'error');
      });
    return () => ctl.abort();
  }, [refreshKey, tick]);

  const show = async (id: number) => {
    setLoadingRun(id);
    try {
      setOpen(await fetchRun(id));
    } catch (e: any) {
      notify(e?.message || pick('Could not open this run.', 'مقدرناش نفتح العملية دي.'), 'error');
    } finally {
      setLoadingRun(null);
    }
  };

  useEffect(() => {
    if (openRunId) void show(openRunId);
  }, [openRunId]);

  const kindText = (k: string) => (normalizeKind(k) === 'catalog' ? pick('Catalog', 'كتالوج') : pick('Price list', 'قائمة أسعار'));

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h3 className="font-bold text-slate-900">{pick('Applied imports', 'الاستيرادات المنفّذة')}</h3>
        <button
          type="button"
          onClick={() => setTick((n) => n + 1)}
          className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 hover:bg-slate-50 text-xs font-semibold cursor-pointer"
        >
          <RefreshCw className="w-4 h-4" />
          {pick('Refresh', 'تحديث')}
        </button>
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-xs text-slate-500 border-b border-slate-200">
            <tr>
              <th className="px-3 py-2 text-start">{pick('Date', 'التاريخ')}</th>
              <th className="px-3 py-2 text-start">{pick('Type', 'النوع')}</th>
              <th className="px-3 py-2 text-start">{pick('File', 'الملف')}</th>
              <th className="px-3 py-2 text-start">{pick('By', 'بواسطة')}</th>
              <th className="px-3 py-2 text-center">{pick('New', 'جديد')}</th>
              <th className="px-3 py-2 text-center">{pick('Updated', 'متحدّث')}</th>
              <th className="px-3 py-2 text-center">{pick('Unchanged', 'بدون تغيير')}</th>
              <th className="px-3 py-2 text-center">{pick('Skipped', 'اتخطّى')}</th>
              <th className="px-3 py-2" />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {(runs || []).map((r) => (
              <tr key={r.id}>
                <td className="px-3 py-2 text-xs whitespace-nowrap">{formatDateTime(r.created_at, lang)}</td>
                <td className="px-3 py-2 text-xs">{kindText(r.kind)}</td>
                <td className="px-3 py-2">
                  <div className="font-semibold text-slate-800 text-xs" dir="auto">{r.filename || '-'}</div>
                  {r.source_label && <div className="text-[11px] text-slate-400" dir="auto">{r.source_label}</div>}
                </td>
                <td className="px-3 py-2 text-xs">{r.username || '-'}</td>
                <td className="px-3 py-2 text-center font-bold text-emerald-700">{num(r.created)}</td>
                <td className="px-3 py-2 text-center font-bold text-blue-700">{num(r.updated)}</td>
                <td className="px-3 py-2 text-center text-slate-500">{num(r.unchanged)}</td>
                <td className={`px-3 py-2 text-center font-bold ${r.skipped > 0 ? 'text-amber-700' : 'text-slate-400'}`}>{num(r.skipped)}</td>
                <td className="px-3 py-2 text-end">
                  <button
                    type="button"
                    onClick={() => show(r.id)}
                    disabled={loadingRun === r.id}
                    className="px-3 py-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 text-xs font-bold cursor-pointer disabled:opacity-50"
                  >
                    {pick('Details', 'التفاصيل')}
                  </button>
                </td>
              </tr>
            ))}
            {runs !== null && runs.length === 0 && (
              <tr>
                <td colSpan={9} className="px-3 py-10 text-center text-xs text-slate-400">
                  {pick('No import has been applied yet.', 'لا يوجد استيراد اتنفّذ بعد.')}
                </td>
              </tr>
            )}
            {runs === null && (
              <tr>
                <td colSpan={9} className="px-3 py-10 text-center text-xs text-slate-400">{pick('Loading...', 'جاري التحميل...')}</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {open && (
        <div className="bg-white rounded-2xl border border-slate-200 p-5 space-y-3" data-testid="run-details">
          <div className="flex items-start justify-between gap-3">
            <div>
              <h4 className="font-bold text-slate-900">
                {pick('Import', 'استيراد')} #{num(open.id)} • <span dir="auto">{open.filename}</span>
              </h4>
              <p className="text-[11px] text-slate-400 font-mono" dir="ltr">SHA-256 {open.file_sha256.slice(0, 16)}</p>
            </div>
            <button type="button" onClick={() => setOpen(null)} className="px-3 py-1.5 rounded-lg hover:bg-slate-100 text-xs font-bold cursor-pointer">
              {pick('Close', 'إغلاق')}
            </button>
          </div>
          {open.summary?.stats && (
            <div className="flex flex-wrap gap-2 text-xs">
              <Stat label={pick('Official prices set', 'أسعار جمهور اتحدّثت')} value={num(open.summary.stats.official_prices ?? 0)} />
              <Stat label={pick('Selling prices changed', 'أسعار بيع اتغيّرت')} value={num(open.summary.stats.selling_prices ?? 0)} />
              <Stat label={pick('Shelf batches capped', 'تشغيلات اتقلّلت')} value={num(open.summary.stats.batches_capped ?? 0)} />
            </div>
          )}
          {open.summary?.skipped && open.summary.skipped.length > 0 ? (
            <>
              <p className="text-xs font-bold text-slate-600">{pick('Rows that were skipped', 'الصفوف اللي اتخطّت')}</p>
              <ImportItemsTable
                items={open.summary.skipped}
                counts={open.summary.counts || {}}
                total={open.summary.skipped_total ?? open.summary.skipped.length}
                truncated={(open.summary.skipped_total ?? 0) > open.summary.skipped.length}
                initialFilter="all"
              />
            </>
          ) : (
            <p className="text-xs text-slate-500">{pick('No rows were skipped in this import.', 'لا توجد صفوف اتخطّت في الاستيراد ده.')}</p>
          )}
        </div>
      )}
    </div>
  );
};

const Stat: React.FC<{ label: string; value: string }> = ({ label, value }) => (
  <span className="px-3 py-1.5 rounded-xl bg-slate-50 border border-slate-200">
    {label}: <span className="font-bold">{value}</span>
  </span>
);

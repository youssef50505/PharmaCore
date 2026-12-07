import React, { useEffect, useMemo, useState } from 'react';
import { CalendarX2, AlertTriangle, CheckCircle2, Trash2, Undo2, FileDown, Search } from 'lucide-react';
import { apiDownload, apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { useAbortSignal } from '@/shared/hooks/useAbortSignal';
import { ExpiryDiscountsPanel } from '@/modules/inventory/pages/ExpiryDiscountsPanel';
import { matchesSearch } from '@/shared/lib/searchText';
import { formatDate, formatNum } from '@/shared/i18n/i18n';
import { AR_DAYS, arCountPhrase } from '@/shared/i18n/arabicCount';
import { hasAnyRole } from '@/shared/lib/roles';

export const ExpirationsPage: React.FC = () => {
  const { user, lang, pick, money, selectedBranchId, notify } = useApp();
  const [data, setData] = useState<any>(null);
  const [bucket, setBucket] = useState<'expired' | 'critical_30' | 'warning_90' | 'safe'>('expired');
  const [search, setSearch] = useState('');
  const [total, setTotal] = useState(0);
  const [loaded, setLoaded] = useState(0);
  // batches the server has already settled (returned or disposed): they leave the table at once,
  // while the refresh below is still in flight, so their own buttons cannot be pressed again
  const [handledIds, setHandledIds] = useState<number[]>([]);
  const [refreshing, setRefreshing] = useState(false);
  // a lot can reach the shelf with no supplier (seeded, imported, or received before the supplier was recorded).
  // Returning it used to empty the row and book nothing, so the page asks which supplier it came from (#1922)
  const [suppliers, setSuppliers] = useState<any[]>([]);
  const [pickedSupplier, setPickedSupplier] = useState<Record<number, number | ''>>({});

  const guard = useSubmitGuard();
  const nextSignal = useAbortSignal();

  const canAct = user && hasAnyRole(user.role, ['admin', 'pharmacist', 'inventory_manager']);

  // the list is paged (500 per request); urgent buckets sort first, and "load more" appends the
  // next page into them - the KPI cards always show whole-set counts from the backend
  const load = async (offset = 0) => {
    const signal = nextSignal();
    if (offset === 0) setRefreshing(true);
    const qs = `?limit=500&offset=${offset}${selectedBranchId ? `&branch_id=${selectedBranchId}` : ''}`;
    try {
      const meta: { total?: number } = {};
      const res = await apiRequest(`/api/expirations${qs}`, { signal }, meta);
      if (signal.aborted) return;
      setTotal(meta.total ?? 0);
      setLoaded(offset + 500);
      setData((prev: any) => {
        if (!prev || offset === 0) return res;
        const merged: any = { ...res, buckets: { ...res.buckets } };
        for (const k of Object.keys(merged.buckets)) merged.buckets[k] = [...(prev.buckets?.[k] || []), ...merged.buckets[k]];
        return merged;
      });
      if (offset === 0) setHandledIds([]);
    } catch (err: any) {
      if (err?.name === 'AbortError' || signal.aborted) return;
      notify(err.message, 'error');
    } finally {
      if (!signal.aborted) setRefreshing(false);
    }
  };

  useEffect(() => {
    load();
  }, [selectedBranchId]);

  useEffect(() => {
    if (!canAct) return;
    let live = true;
    apiRequest<any[]>('/api/expirations/suppliers')
      .then((rows) => { if (live) setSuppliers(Array.isArray(rows) ? rows : []); })
      .catch(() => { if (live) setSuppliers([]); });  // the picker stays empty and the refusal still explains itself
    return () => { live = false; };
  }, [canAct]);

  const handleAction = (row: any, action: 'dispose' | 'return_supplier') => {
    const batchId = row.id;
    const needsSupplier = action === 'return_supplier' && !row.supplier_name;
    const chosen = pickedSupplier[batchId] || '';
    if (needsSupplier && !chosen) {
      notify(pick('Choose the supplier this batch came from first.', 'اختار المورد اللي التشغيلة دي جت منه الأول.'), 'error');
      return;
    }
    const pickedRow = needsSupplier ? suppliers.find((s) => s.id === chosen) : undefined;
    const chosenName = pickedRow ? pick(pickedRow.name_en || '', pickedRow.name_ar || '') : '';
    const msg =
      action === 'dispose'
        ? pick('Confirm disposing this batch? Quantity will be set to 0 and logged as loss.', 'تأكيد إعدام التشغيلة دي؟ الكمية هتبقى صفر وهتتسجل كخسارة.')
        : needsSupplier
          // the batch carries no supplier, so the promise is about what this click writes: the lot records who it
          // came from and the credit note is booked against that account - not "the balance will be credited"
          ? pick(`Confirm returning this batch to ${chosenName}? The supplier is recorded on the batch and a credit note is booked against their account.`,
                 `تأكيد إرجاع التشغيلة دي للمورد ${chosenName}؟ المورد هيتسجل على الدفعة وهيتعمل إشعار دائن على حسابه.`)
          : pick('Confirm returning this batch to supplier? Supplier balance will be credited.', 'تأكيد إرجاع التشغيلة دي للمورد؟ رصيد المورد هيتزود.');
    if (!confirm(msg)) return;
    return guard(async () => {
      try {
        await apiRequest(`/api/expirations/${batchId}/action?action=${action}${needsSupplier ? `&supplier_id=${chosen}` : ''}`, { method: 'POST' });
        notify(action === 'dispose' ? pick('Batch marked disposed', 'تم إعدام التشغيلة') : pick('Batch returned to supplier', 'تم إرجاع التشغيلة للمورد'));
        setHandledIds((prev) => (prev.includes(batchId) ? prev : [...prev, batchId]));
        load();
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };

  const c = data?.counts || {};
  // the backend omits cost money for roles that sell without seeing costs (assistant/cashier/delivery),
  // even when the owner granted them this page - hide the value column and value chips then
  const showCost = data ? c.expired_value !== undefined : true;
  const list = useMemo(() => {
    const raw = (data?.buckets?.[bucket] || []).filter((b: any) => !handledIds.includes(b.id));
    if (!search.trim()) return raw;
    // Arabic spellings fold here too (alef forms, taa marbuta, yaa, tatweel, vowels, Arabic-Indic digits),
    // the same folding the backend applies to its own search boxes
    return raw.filter((b: any) => matchesSearch(`${b.medicine_name_en || ''} ${b.medicine_name_ar || ''} ${b.batch_number || ''}`, search));
  }, [data, bucket, search, handledIds]);

  return (
    <div className="space-y-5">
      {/* Bucket KPI Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <button
          onClick={() => setBucket('expired')}
          className={`p-4 rounded-2xl border text-start transition cursor-pointer ${
            bucket === 'expired' ? 'border-rose-500 bg-rose-50 ring-2 ring-rose-500/20' : 'border-rose-200 bg-white'
          }`}
        >
          <div className="flex items-center justify-between text-rose-700 text-xs font-bold">
            <span>{lang === 'ar' ? 'منتهي الصلاحية (محظور)' : 'Expired (Blocked at POS)'}</span>
            <CalendarX2 className="w-4 h-4" />
          </div>
          <div className="text-2xl font-extrabold text-rose-700 mt-1">{formatNum(c.expired || 0, lang)}</div>
          {showCost && <div className="text-[11px] text-rose-600/80">{lang === 'ar' ? 'القيمة:' : 'Value:'} {money(c.expired_value)}</div>}
        </button>

        <button
          onClick={() => setBucket('critical_30')}
          className={`p-4 rounded-2xl border text-start transition cursor-pointer ${
            bucket === 'critical_30' ? 'border-amber-500 bg-amber-50 ring-2 ring-amber-500/20' : 'border-amber-200 bg-white'
          }`}
        >
          <div className="flex items-center justify-between text-amber-800 text-xs font-bold">
            <span>{lang === 'ar' ? 'حرج (خلال 30 يوم)' : 'Critical (≤ 30 Days)'}</span>
            <AlertTriangle className="w-4 h-4" />
          </div>
          <div className="text-2xl font-extrabold text-amber-800 mt-1">{formatNum(c.critical_30 || 0, lang)}</div>
          <div className="text-[11px] text-amber-700/80">{lang === 'ar' ? 'أولوية صرف FEFO' : 'Dispense first (FEFO)'}</div>
        </button>

        <button
          onClick={() => setBucket('warning_90')}
          className={`p-4 rounded-2xl border text-start transition cursor-pointer ${
            bucket === 'warning_90' ? 'border-yellow-500 bg-yellow-50 ring-2 ring-yellow-500/20' : 'border-slate-200 bg-white'
          }`}
        >
          <div className="text-xs font-bold text-slate-600">{lang === 'ar' ? 'قرب الانتهاء (31–90 يوم)' : 'Warning (31–90 Days)'}</div>
          <div className="text-2xl font-extrabold text-slate-900 mt-1">{formatNum(c.warning_90 || 0, lang)}</div>
          {showCost && <div className="text-[11px] text-slate-500">{lang === 'ar' ? 'قيمة قريب الانتهاء:' : 'At-risk value:'} {money(c.near_expiry_value)}</div>}
        </button>

        <button
          onClick={() => setBucket('safe')}
          className={`p-4 rounded-2xl border text-start transition cursor-pointer ${
            bucket === 'safe' ? 'border-emerald-500 bg-emerald-50 ring-2 ring-emerald-500/20' : 'border-slate-200 bg-white'
          }`}
        >
          <div className="flex items-center justify-between text-emerald-700 text-xs font-bold">
            <span>{lang === 'ar' ? 'آمن (> 90 يوم)' : 'Safe (> 90 Days)'}</span>
            <CheckCircle2 className="w-4 h-4" />
          </div>
          <div className="text-2xl font-extrabold text-emerald-700 mt-1">{formatNum(c.safe || 0, lang)}</div>
          <div className="text-[11px] text-emerald-600/80">{lang === 'ar' ? 'صلاحية ممتازة' : 'Healthy shelf life'}</div>
        </button>
      </div>

      {/* Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="relative flex-1 min-w-[220px] max-w-md">
          <Search className="w-4 h-4 text-slate-400 absolute start-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={lang === 'ar' ? 'بحث في التشغيلات بالاسم أو رقم التشغيلة...' : 'Search batches by medicine or batch #...'}
            className="w-full ps-9 pe-3 py-2 rounded-xl border border-slate-200 bg-white text-xs outline-none focus:border-teal-600"
          />
        </div>
        <button
          onClick={() => apiDownload(`/api/reports/export?report_type=expired&fmt=pdf${selectedBranchId ? `&branch_id=${selectedBranchId}` : ''}`, 'expiration_report.pdf')}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-teal-700 text-white text-xs font-semibold cursor-pointer whitespace-nowrap shrink-0"
        >
          <FileDown className="w-4 h-4 shrink-0" />
          {lang === 'ar' ? 'تقرير الصلاحيات PDF' : 'Expiration Report PDF'}
        </button>
      </div>

      {/* Table */}
      <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
        <table className="w-full text-xs sm:text-sm">
          <thead className="bg-slate-50 text-xs text-slate-500 uppercase border-b border-slate-200">
            <tr>
              <th className="px-2.5 xl:px-4 py-3 text-start">{lang === 'ar' ? 'الدواء' : 'Medicine'}</th>
              <th className="px-2.5 xl:px-4 py-3 text-start">{lang === 'ar' ? 'الفرع' : 'Branch'}</th>
              <th className="px-2.5 xl:px-4 py-3 text-start whitespace-nowrap">{lang === 'ar' ? 'رقم التشغيلة' : 'Batch #'}</th>
              <th className="px-2.5 xl:px-4 py-3 text-start whitespace-nowrap">{lang === 'ar' ? 'تاريخ الصلاحية' : 'Expiry Date'}</th>
              <th className="px-2.5 xl:px-4 py-3 text-center whitespace-nowrap">{lang === 'ar' ? 'الكمية (علب + أقراص)' : 'Qty (boxes + tablets)'}</th>
              {showCost && <th className="px-2.5 xl:px-4 py-3 text-end whitespace-nowrap">{lang === 'ar' ? 'قيمة التكلفة' : 'Cost Value'}</th>}
              {canAct && <th className="px-2.5 xl:px-4 py-3 text-end whitespace-nowrap sticky end-0 z-10 bg-slate-50 border-s border-slate-200">{lang === 'ar' ? 'إجراءات' : 'Actions'}</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {list.map((b: any) => (
              <tr key={b.id} className="hover:bg-slate-50">
                <td className="px-2.5 xl:px-4 py-3 font-bold text-slate-900">
                  <span className="block">{pick(b.medicine_name_en, b.medicine_name_ar)}</span>
                  {/* the supplier decides whether the batch can go back to one at all, so it is on the row before
                      anyone clicks (#1922) */}
                  <span className={`block text-[11px] font-semibold ${b.supplier_name ? 'text-slate-500' : 'text-rose-600'}`}>
                    {b.supplier_name
                      ? `${lang === 'ar' ? 'المورد' : 'Supplier'}: ${b.supplier_name}`
                      : (lang === 'ar' ? 'بدون مورد — اختار المورد قبل المرتجع' : 'No supplier — choose one to return it')}
                  </span>
                </td>
                <td className="px-2.5 xl:px-4 py-3 text-xs text-slate-600">{pick(b.branch_name_en, b.branch_name_ar)}</td>
                <td className="px-2.5 xl:px-4 py-3 font-mono text-xs whitespace-nowrap">{b.batch_number}</td>
                <td className="px-2.5 xl:px-4 py-3 text-xs whitespace-nowrap">
                  <span className={`font-bold ${b.days_left <= 0 ? 'text-rose-600' : b.days_left <= 30 ? 'text-amber-700' : 'text-slate-700'}`}>
                    <span dir="ltr">{formatDate(b.expiry_date, lang)}</span>{' '}
                    ({b.days_left <= 0
                      ? lang === 'ar'
                        ? `منذ ${arCountPhrase(Math.abs(b.days_left), AR_DAYS, (n) => formatNum(n, lang))}`
                        : `${Math.abs(b.days_left)}d ago`
                      : lang === 'ar'
                        ? `باقي ${arCountPhrase(b.days_left, AR_DAYS, (n) => formatNum(n, lang))}`
                        : `${b.days_left}d left`})
                  </span>
                </td>
                <td className="px-2.5 xl:px-4 py-3 text-center font-bold tabular-nums whitespace-nowrap">
                  {/* both numbers carry the unit the API gives them: an opened box is 0 boxes plus its loose tablets, never nothing */}
                  <span>{formatNum(b.quantity, lang)} {b.unit === 'box' ? pick('boxes', 'علب') : (b.unit || '')}</span>
                  {Number(b.loose_units) > 0 && (
                    <span className="block text-[11px] font-semibold text-amber-700">
                      + {formatNum(b.loose_units, lang)} {pick('tablets', 'أقراص')}
                    </span>
                  )}
                </td>
                {showCost && <td className="px-2.5 xl:px-4 py-3 text-end font-semibold whitespace-nowrap tabular-nums">{money(b.cost_value)}</td>}
                {canAct && (
                  <td className="px-2.5 xl:px-4 py-3 text-end sticky end-0 z-10 bg-white border-s border-slate-100">
                    <div className="inline-flex items-center justify-end gap-1.5">
                      {!b.supplier_name && (
                        <select
                          aria-label={lang === 'ar' ? 'المورد اللي التشغيلة جت منه' : 'Supplier this batch came from'}
                          data-testid={`supplier-pick-${b.id}`}
                          value={pickedSupplier[b.id] ?? ''}
                          onChange={(e) => setPickedSupplier((p) => ({ ...p, [b.id]: e.target.value === '' ? '' : Number(e.target.value) }))}
                          className="px-1.5 py-1 rounded-lg border border-slate-200 text-[11px] max-w-[9rem]"
                        >
                          <option value="">{lang === 'ar' ? 'اختر المورد' : 'Choose supplier'}</option>
                          {suppliers.map((s: any) => (
                            <option key={s.id} value={s.id}>{pick(s.name_en, s.name_ar)}</option>
                          ))}
                        </select>
                      )}
                      <button
                        onClick={() => handleAction(b, 'return_supplier')}
                        className="px-2 py-1 rounded-lg bg-blue-50 text-blue-700 hover:bg-blue-100 text-[11px] font-semibold inline-flex items-center gap-1 cursor-pointer whitespace-nowrap"
                      >
                        <Undo2 className="w-3.5 h-3.5 shrink-0" />
                        {lang === 'ar' ? 'مرتجع للمورد' : 'Return'}
                      </button>
                      <button
                        onClick={() => handleAction(b, 'dispose')}
                        className="px-2 py-1 rounded-lg bg-rose-50 text-rose-700 hover:bg-rose-100 text-[11px] font-semibold inline-flex items-center gap-1 cursor-pointer whitespace-nowrap"
                      >
                        <Trash2 className="w-3.5 h-3.5 shrink-0" />
                        {lang === 'ar' ? 'إعدام' : 'Dispose'}
                      </button>
                    </div>
                  </td>
                )}
              </tr>
            ))}
            {list.length === 0 && (
              <tr>
                <td colSpan={showCost ? 7 : 6} className="px-4 py-10 text-center text-xs text-slate-400">
                  {refreshing
                    ? lang === 'ar' ? 'جارٍ التحديث…' : 'Refreshing…'
                    : lang === 'ar' ? 'لا توجد تشغيلات في هذه الفئة' : 'No batches in this expiration bucket.'}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {loaded < total && (
        <button
          onClick={() => load(loaded)}
          className="w-full py-2.5 rounded-xl border border-slate-200 bg-white text-xs font-semibold text-teal-700 hover:bg-teal-50 cursor-pointer"
        >
          {lang === 'ar'
            ? `تحميل المزيد (${formatNum(Math.min(loaded, total), lang)} من ${formatNum(total, lang)})`
            : `Load more (${formatNum(Math.min(loaded, total), lang)} of ${formatNum(total, lang)})`}
        </button>
      )}
      {canAct && <ExpiryDiscountsPanel />}
    </div>
  );
};

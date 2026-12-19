import React, { useEffect, useState } from 'react';
import { Boxes, AlertTriangle, ClipboardCheck, ArrowRightLeft, History, PlusCircle, ClipboardList, Search, Pencil } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatNum } from '@/shared/i18n/i18n';
import { AR_BATCHES, AR_DAYS, arCountPhrase } from '@/shared/i18n/arabicCount';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { useAbortSignal } from '@/shared/hooks/useAbortSignal';
import { parseCount, countErrorText, digitsToAscii } from '@/shared/lib/countInput';
import { movementTypeLabel } from '@/modules/inventory/movementTypes';
import { StocktakeHistory } from '@/modules/inventory/components/StocktakeHistory';
import { StockCountPanel } from '@/modules/inventory/components/StockCountPanel';
import { ShortageModal } from '@/modules/inventory/components/ShortageModal';
import { BatchExpiryDialog } from '@/modules/inventory/components/BatchExpiryDialog';
import { hasAnyRole } from '@/shared/lib/roles';

export const InventoryPage: React.FC = () => {
  const { user, lang, pick, money, selectedBranchId, notify, setPage } = useApp();
  const [data, setData] = useState<any>(null);
  const [tab, setTab] = useState<'batches' | 'adjust' | 'stocktake' | 'scancount' | 'reorder' | 'movements'>('batches');
  const [batchSearch, setBatchSearch] = useState('');
  const [batchStatusFilter, setBatchStatusFilter] = useState<'all' | 'active' | 'expired'>('all');
  const [shortageOpen, setShortageOpen] = useState(false);
  // the batch whose expiry is being corrected, or null. The server refuses a correction on stock that is disposed,
  // returned or recalled, so the row only offers it where it can work.
  const [expiryBatch, setExpiryBatch] = useState<any>(null);
  const [historyKey, setHistoryKey] = useState(0);
  const [counts, setCounts] = useState<Record<number, string>>({});
  // the tablets of an opened box, counted beside the boxes: a lot of 1 box + 6 loose whose six tablets are
  // gone is a real variance, and this tab used to have nowhere to say it (#1801)
  const [looseCounts, setLooseCounts] = useState<Record<number, string>>({});
  const [adjForm, setAdjForm] = useState({
    batch_id: '',
    movement_type: 'adjustment_in',
    reason: '',
  });
  // The quantity stays text so an Arabic keyboard works (٥): a type="number" box drops those
  // digits and the field used to snap to 0. digitsToAscii + parseCount read it like the stock counts.
  const [adjQty, setAdjQty] = useState('5');

  const guard = useSubmitGuard();
  const nextSignal = useAbortSignal();

  const canEdit = user && hasAnyRole(user.role, ['admin', 'pharmacist', 'inventory_manager']);

  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [loadingMore, setLoadingMore] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(batchSearch.trim()), 300);
    return () => clearTimeout(t);
  }, [batchSearch]);

  // The batch list comes one page at a time (search and status filter run on the server);
  // valuation and reorder suggestions always cover every batch.
  const load = async (append = false) => {
    const signal = nextSignal();
    const params = new URLSearchParams();
    if (selectedBranchId) params.set('branch_id', String(selectedBranchId));
    if (debouncedSearch) params.set('batch_search', debouncedSearch);
    if (batchStatusFilter !== 'all') params.set('batch_status', batchStatusFilter);
    if (append) params.set('batch_offset', String(data?.batches?.length || 0));
    const qs = params.toString() ? `?${params.toString()}` : '';
    try {
      const res = await apiRequest(`/api/inventory/overview${qs}`, { signal });
      if (signal.aborted) return;
      if (append) {
        setData((prev: any) => {
          const seen = new Set((prev?.batches || []).map((b: any) => b.id));
          return { ...res, batches: [...(prev?.batches || []), ...res.batches.filter((b: any) => !seen.has(b.id))] };
        });
      } else {
        setData(res);
      }
    } catch (err: any) {
      if (err?.name === 'AbortError' || signal.aborted) return;
      // Keep the old rows from sitting under a filter they no longer match.
      if (!append) setData((prev: any) => (prev ? { ...prev, batches: [], batches_total: 0 } : prev));
      notify(err.message, 'error');
    }
  };

  const loadMore = async () => {
    setLoadingMore(true);
    try {
      await load(true);
    } finally {
      setLoadingMore(false);
    }
  };

  useEffect(() => {
    load();
  }, [selectedBranchId, debouncedSearch, batchStatusFilter]);

  const handleAdjust = (e: React.FormEvent) => {
    e.preventDefault();
    const batch = (data?.batches || []).find((b: any) => b.id === Number(adjForm.batch_id));
    if (!batch) {
      notify(pick('Please select a batch', 'اختار تشغيلة الأول'), 'error');
      return;
    }
    const parsed = parseCount(adjQty);
    if ('empty' in parsed) {
      notify(pick('Type the quantity.', 'اكتب الكمية.'), 'error');
      return;
    }
    if ('error' in parsed) {
      notify(countErrorText(parsed.error, pick), 'error');
      return;
    }
    if (parsed.value < 1) {
      notify(pick('The quantity must be at least 1.', 'الكمية لازم تكون ١ على الأقل.'), 'error');
      return;
    }
    return guard(async () => {
    try {
      await apiRequest('/api/inventory/adjust', {
        method: 'POST',
        body: JSON.stringify({
          medicine_id: batch.medicine_id,
          batch_id: batch.id,
          branch_id: batch.branch_id,
          movement_type: adjForm.movement_type,
          quantity: parsed.value,
          reason: adjForm.reason || adjForm.movement_type,
        }),
      });
      notify(lang === 'ar' ? 'تم تحديث رصيد المخزون بنجاح' : 'Inventory adjusted successfully');
      setAdjForm({ ...adjForm, reason: '' });
      setAdjQty('5');
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
    });
  };

  // Every typed count, read once: a number, blank, or a named problem. Blank rows are left alone.
  const countRows = (data?.batches || []).map((b: any) => ({
    b, p: parseCount(counts[b.id] ?? ''), pl: parseCount(looseCounts[b.id] ?? ''),
  }));
  const looseOf = (b: any) => Number(b.loose_units || 0);
  const boxesDiffer = (r: any) => 'value' in r.p && r.p.value !== r.b.quantity;
  const looseDiffer = (r: any) => 'value' in r.pl && r.pl.value !== looseOf(r.b);
  const countErrors = countRows.filter((r: any) => 'error' in r.p || 'error' in r.pl);
  const countChanges = countRows.filter((r: any) => boxesDiffer(r) || looseDiffer(r));
  const countEntered = countRows.filter((r: any) => 'value' in r.p || 'value' in r.pl).length;
  const netUnits = countChanges.reduce((t: number, r: any) => t + (('value' in r.p ? r.p.value : r.b.quantity) - r.b.quantity), 0);
  const netTablets = countChanges.reduce((t: number, r: any) => t + (('value' in r.pl ? r.pl.value : looseOf(r.b)) - looseOf(r.b)), 0);
  const focusCount = (batchId: number) => {
    const el = document.querySelector<HTMLInputElement>(`[data-count-input="${batchId}"]`);
    el?.focus(); el?.select();
  };
  const stepCount = (batchId: number, dir: 1 | -1) => {
    const ids: number[] = (data?.batches || []).map((x: any) => x.id);
    const next = ids[ids.indexOf(batchId) + dir];
    if (next !== undefined) focusCount(next);
  };

  const handleStocktake = () => {
    if (countErrors.length > 0) {
      notify(pick(`Fix ${countErrors.length} count(s) marked in red first.`, `صحّح ${countErrors.length} كمية معلّمة بالأحمر الأول.`), 'error');
      focusCount(countErrors[0].b.id);
      return;
    }
    if (countEntered === 0) {
      notify(pick('Enter physical counts for at least one batch first.', 'اكتب الجرد الفعلي لتشغيلة واحدة على الأقل الأول.'), 'info');
      return;
    }
    if (countChanges.length === 0) {
      notify(pick('Every count you entered matches the system. Nothing to adjust.', 'كل الكميات اللي كتبتها زي النظام. مفيش حاجة تتعدل.'), 'info');
      return;
    }
    // expected_quantity is the system quantity this screen showed: the server turns the count into
    // counted + (system now - shown), so sales and transfers made while people were counting are kept.
    // The opened box's tablets travel the same way, and only when the counter actually counted them: a
    // blank loose field means "not counted", never "zero tablets" (#1801).
    const items = countChanges.map((r: any) => {
      const item: any = {
        batch_id: r.b.id,
        physical_quantity: 'value' in r.p ? (r.p.value as number) : r.b.quantity,
        expected_quantity: r.b.quantity,
        reason: 'Physical stocktake verification',
      };
      if ('value' in r.pl) { item.physical_loose = r.pl.value; item.expected_loose = looseOf(r.b); }
      return item;
    });
    const zeroed = countChanges.filter((r: any) => 'value' in r.p && r.p.value === 0 && r.b.quantity > 0).length;
    const sign = netUnits > 0 ? `+${netUnits}` : String(netUnits);
    const tablets = netTablets > 0 ? `+${netTablets}` : String(netTablets);
    const ok = window.confirm(
      pick(`Apply ${items.length} stock change(s)? Net ${sign} boxes.`, `تطبيق ${items.length} تعديل في المخزون؟ الصافي ${sign} علبة.`) +
      (netTablets !== 0 ? pick(` ${tablets} tablets.`, ` ${tablets} قرص.`) : '') +
      (zeroed ? pick(` ${zeroed} batch(es) will be set to zero.`, ` ${zeroed} تشغيلة هتتصفّر.`) : ''));
    if (!ok) return;
    return guard(async () => {
    try {
      const res = await apiRequest<{ adjusted_count: number }>('/api/inventory/stocktake', {
        method: 'POST',
        body: JSON.stringify(items),
      });
      notify(lang === 'ar' ? `تم اعتماد الجرد (تم تعديل ${arCountPhrase(res.adjusted_count, AR_BATCHES, (n) => formatNum(n, lang))})` : `Stocktake applied (${res.adjusted_count} batches adjusted)`);
      setCounts({});
      setHistoryKey((k) => k + 1);
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
    });
  };

  const val = data?.valuation || {};
  // The row's money is the API's number, not the screen's: a batch is its whole boxes plus the loose tablets of an
  // opened box, priced pro-rata, and the server sends that as cost_value. A role that sells without seeing costs gets
  // no cost_value at all, so the column disappears instead of printing a zero it was never given.
  const showCost = data ? (data.batches || []).some((b: any) => b.cost_value !== undefined) : true;
  const statusLabel = (s: string) => {
    if (lang !== 'ar') return s;
    const map: Record<string, string> = {
      active: 'نشط',
      expired: 'منتهي',
      depleted: 'نفد',
      disposed: 'مُعدَم',
      returned: 'مرتجع',
    };
    return map[s] || s;
  };
  const filteredBatches: any[] = data?.batches || [];
  const batchesTotal: number = data?.batches_total ?? filteredBatches.length;

  return (
    <div className="space-y-5">
      {/* Valuation Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        <div className="bg-white p-4 rounded-2xl border border-slate-200 min-w-0">
          <div className="text-xs font-semibold text-slate-500">
            {/* the count is whole boxes plus the fraction of an opened box, so it is labelled a box equivalent from the API */}
            {lang === 'ar' ? 'إجمالي المخزون' : 'Total stock'}
            {val.total_active_units_unit === 'box_equivalent' ? (lang === 'ar' ? ' (ما يعادل العبوات)' : ' (boxes equivalent)') : ''}
          </div>
          <div className="text-xl xl:text-2xl font-extrabold text-slate-900 mt-1 tabular-nums">{formatNum(val.total_active_units, lang)}</div>
          <div className="text-[11px] text-slate-400">{formatNum(val.total_batches || 0, lang)} {lang === 'ar' ? 'تشغيلة' : 'active batches'}</div>
        </div>
        {val.cost_value !== undefined && (
          <div className="bg-white p-4 rounded-2xl border border-slate-200 min-w-0">
            <div className="text-xs font-semibold text-slate-500">{lang === 'ar' ? 'تقييم التكلفة' : 'Cost Valuation'}</div>
            <div className="text-xl xl:text-2xl font-extrabold text-slate-900 mt-1 tabular-nums whitespace-nowrap">{money(val.cost_value)}</div>
            {/* Expired stock is on the books until a pharmacist writes it off, so it is a line of its own and never
                subtracted from the figure above: the total is what account 1200 carries, and the screen is read
                against the ledger (#2549). A zero line is not printed - it would say nothing. */}
            {Number(val.expired_cost_value) > 0 && (
              <div className="text-[11px] text-amber-700 mt-0.5 tabular-nums whitespace-nowrap">
                {lang === 'ar' ? 'منتهي الصلاحية: ' : 'Expired: '}{money(val.expired_cost_value)}
              </div>
            )}
            {Number(val.non_sellable_cost_value) > 0 && (
              <div className="text-[11px] text-slate-500 mt-0.5 tabular-nums whitespace-nowrap">
                {lang === 'ar' ? 'غير قابل للبيع: ' : 'Not sellable: '}{money(val.non_sellable_cost_value)}
              </div>
            )}
            {/* Goods on a transfer that has shipped and not been received are in no batch row, so they are not in
                any line above, while 1200 still carries them (#2516). Without this line the four figures under the
                total would not add up on a shop with a transfer on the road, and the label would claim a tie the
                number does not have. */}
            {Number(val.in_transit_cost_value) > 0 && (
              <div className="text-[11px] text-sky-700 mt-0.5 tabular-nums whitespace-nowrap">
                {lang === 'ar' ? 'في الطريق: ' : 'In transit: '}{money(val.in_transit_cost_value)}
              </div>
            )}
            {val.cost_value_total !== undefined && (
              <div className="text-[11px] text-slate-600 mt-0.5 tabular-nums whitespace-nowrap">
                {lang === 'ar' ? 'الإجمالي بالتكلفة (يطابق حساب المخزون): ' : 'Total at cost (ties to account 1200): '}
                {/* the server adds the four lines and sends the figure that ties to 1200; the screen reads it
                    instead of adding money fields itself, so a missing one prints nothing rather than a zero */}
                {money(val.cost_value_total_with_in_transit !== undefined
                  ? val.cost_value_total_with_in_transit
                  : val.cost_value_total)}
              </div>
            )}
          </div>
        )}
        <div className="bg-white p-4 rounded-2xl border border-slate-200 min-w-0">
          <div className="text-xs font-semibold text-slate-500">{lang === 'ar' ? 'قيمة البيع المتوقعة' : 'Retail Valuation'}</div>
          <div className="text-xl xl:text-2xl font-extrabold text-teal-700 mt-1 tabular-nums whitespace-nowrap">{money(val.retail_value)}</div>
        </div>
        {val.potential_profit !== undefined && (
          <div className="bg-white p-4 rounded-2xl border border-slate-200 min-w-0">
            <div className="text-xs font-semibold text-slate-500">{lang === 'ar' ? 'هامش الربح المتوقع' : 'Potential Gross Profit'}</div>
            <div className="text-xl xl:text-2xl font-extrabold text-emerald-700 mt-1 tabular-nums whitespace-nowrap">{money(val.potential_profit)}</div>
          </div>
        )}
      </div>

      {/* Tabs */}
      <div className="flex flex-wrap gap-2">
        {[
          { id: 'batches', labelEn: 'Batch Stock', labelAr: 'أرصدة التشغيلات', icon: Boxes },
          { id: 'reorder', labelEn: `Reorder Suggestions (${data?.reorder_suggestions?.length || 0})`, labelAr: `اقتراحات إعادة الطلب (${formatNum(data?.reorder_suggestions?.length || 0, 'ar')})`, icon: AlertTriangle },
          { id: 'adjust', labelEn: 'Adjust / Damage / Return', labelAr: 'تسوية / تالف / مرتجع', icon: ArrowRightLeft },
          { id: 'stocktake', labelEn: 'Physical Stocktake', labelAr: 'الجرد الفعلي', icon: ClipboardCheck },
          { id: 'scancount', labelEn: 'Scan Count', labelAr: 'جرد بالسكان', icon: Search },
          { id: 'movements', labelEn: 'Movement Ledger', labelAr: 'سجل الحركات', icon: History },
        ].map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              onClick={() => setTab(item.id as any)}
              className={`px-3.5 py-2 rounded-xl text-xs font-bold flex items-center gap-1.5 border transition cursor-pointer ${
                tab === item.id
                  ? 'bg-teal-700 text-white border-teal-700'
                  : 'bg-white text-slate-700 border-slate-200 hover:bg-slate-50'
              }`}
            >
              <Icon className="w-4 h-4" />
              {lang === 'ar' ? item.labelAr : item.labelEn}
            </button>
          );
        })}
        <button
          type="button"
          onClick={() => setShortageOpen(true)}
          className="px-3.5 py-2 rounded-xl text-xs font-bold flex items-center gap-1.5 border bg-amber-50 text-amber-800 border-amber-200 hover:bg-amber-100 transition cursor-pointer"
        >
          <ClipboardList className="w-4 h-4" />
          {lang === 'ar' ? 'سجل النواقص' : 'Shortage Radar'}
        </button>
      </div>

      {/* Tab Content */}
      {tab === 'batches' && (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
          <div className="p-3 border-b border-slate-100 flex flex-wrap items-center justify-between gap-2.5 bg-slate-50/50">
            <div className="relative flex-1 min-w-[200px] max-w-md">
              <Search className="w-4 h-4 text-slate-400 absolute start-3 top-1/2 -translate-y-1/2" />
              <input aria-label={lang === 'ar' ? 'بحث سريع بالدواء أو رقم التشغيلة...' : 'Filter by medicine or batch #...'}
                type="text"
                value={batchSearch}
                onChange={(e) => setBatchSearch(e.target.value)}
                placeholder={lang === 'ar' ? 'بحث سريع بالدواء أو رقم التشغيلة...' : 'Filter by medicine or batch #...'}
                className="w-full ps-9 pe-3 py-1.5 rounded-xl border border-slate-200 bg-white text-xs outline-none focus:border-teal-600"
              />
            </div>
            <div className="inline-flex rounded-xl bg-white border border-slate-200 p-0.5 text-xs font-bold">
              {([
                { id: 'all', ar: 'الكل', en: 'All' },
                { id: 'active', ar: 'نشط', en: 'Active' },
                { id: 'expired', ar: 'منتهي', en: 'Expired' },
              ] as const).map((f) => (
                <button
                  key={f.id}
                  type="button"
                  onClick={() => setBatchStatusFilter(f.id)}
                  className={`px-2.5 py-1 rounded-lg transition cursor-pointer ${
                    batchStatusFilter === f.id ? 'bg-teal-700 text-white' : 'text-slate-600 hover:bg-slate-50'
                  }`}
                >
                  {lang === 'ar' ? f.ar : f.en}
                </button>
              ))}
            </div>
          </div>
          <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500 uppercase border-b border-slate-200">
              <tr>
                <th className="px-4 py-3 text-start">{pick('Medicine', 'الدواء')}</th>
                <th className="px-4 py-3 text-start">{pick('Branch', 'الفرع')}</th>
                <th className="px-4 py-3 text-start">{pick('Batch #', 'رقم التشغيلة')}</th>
                <th className="px-4 py-3 text-start">{pick('Expiry', 'الصلاحية')}</th>
                <th className="px-4 py-3 text-center">{pick('Qty', 'الكمية')}</th>
                {showCost && <th className="px-4 py-3 text-end">{pick('Cost Value', 'قيمة التكلفة')}</th>}
                <th className="px-4 py-3 text-center">{pick('Status', 'الحالة')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filteredBatches.map((b: any) => (
                <tr key={b.id} className="hover:bg-slate-50">
                  <td className="px-4 py-3 font-semibold text-slate-900">{pick(b.medicine_name_en, b.medicine_name_ar)}</td>
                  <td className="px-4 py-3 text-xs text-slate-600">{pick(b.branch_name_en, b.branch_name_ar)}</td>
                  <td className="px-4 py-3 font-mono text-xs whitespace-nowrap">{b.batch_number}</td>
                  <td className="px-4 py-3 text-xs whitespace-nowrap">
                    <span dir="ltr">{formatDate(b.expiry_date, lang)}</span>{' '}
                    <span className="text-slate-400">
                      ({lang === 'ar' ? <><bdi dir="ltr">{formatNum(b.days_left, lang)}</bdi> يوم</> : `${b.days_left}d`})
                    </span>
                    {canEdit && (b.status === 'active' || b.status === 'expired') && (
                      <button
                        type="button"
                        onClick={() => setExpiryBatch(b)}
                        aria-label={pick(`Correct the expiry of batch ${b.batch_number}`, `تصحيح صلاحية التشغيلة ${b.batch_number}`)}
                        title={pick('Correct the expiry date', 'تصحيح تاريخ الصلاحية')}
                        className="ms-2 align-middle p-1 rounded-lg text-slate-400 hover:text-teal-700 hover:bg-teal-50 cursor-pointer"
                      >
                        <Pencil className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </td>
                  <td className="px-4 py-3 text-center font-bold tabular-nums">
                    <span>{formatNum(b.quantity, lang)}</span>
                    {/* an opened box is 0 boxes plus its loose tablets, never nothing */}
                    {Number(b.loose_units) > 0 && (
                      <span className="block text-[11px] font-semibold text-amber-700">
                        + {formatNum(b.loose_units, lang)} {pick('tablets', 'أقراص')}
                      </span>
                    )}
                  </td>
                  {showCost && <td className="px-4 py-3 text-end text-xs font-semibold whitespace-nowrap tabular-nums">{money(b.cost_value)}</td>}
                  <td className="px-4 py-3 text-center">
                    <span
                      className={`px-2 py-0.5 rounded-full text-[11px] font-bold whitespace-nowrap ${
                        b.status === 'expired'
                          ? 'bg-rose-100 text-rose-700'
                          : b.status === 'active'
                          ? 'bg-emerald-100 text-emerald-800'
                          : 'bg-slate-100 text-slate-600'
                      }`}
                    >
                      {statusLabel(b.status)}
                    </span>
                  </td>
                </tr>
              ))}
              {filteredBatches.length === 0 && (
                <tr>
                  <td colSpan={showCost ? 7 : 6} className="px-4 py-8 text-center text-xs text-slate-400">
                    {lang === 'ar' ? 'لا توجد تشغيلات مطابقة للبحث' : 'No matching batches found.'}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
          </div>
          {batchesTotal > filteredBatches.length && (
            <div className="p-3 border-t border-slate-100 flex items-center justify-between gap-3 text-xs text-slate-600">
              <span>
                {lang === 'ar'
                  ? `عرض ${formatNum(filteredBatches.length, lang)} من ${arCountPhrase(batchesTotal, AR_BATCHES, (n) => formatNum(n, lang))}`
                  : `Showing ${formatNum(filteredBatches.length, lang)} of ${formatNum(batchesTotal, lang)} batches`}
              </span>
              <button
                type="button"
                disabled={loadingMore}
                onClick={loadMore}
                className="px-3 py-1.5 rounded-xl bg-teal-700 text-white font-semibold cursor-pointer disabled:opacity-60"
              >
                {lang === 'ar' ? 'عرض المزيد' : 'Load more'}
              </button>
            </div>
          )}
        </div>
      )}

      {tab === 'reorder' && (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
          <div className="p-4 border-b border-slate-100 flex items-center justify-between">
            <h3 className="font-bold text-sm">{lang === 'ar' ? 'أصناف تحت الحد الأدنى تحتاج إعادة طلب' : 'Automatic Reorder Suggestions'}</h3>
            <button
              onClick={() => setPage('suppliers')}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-teal-700 text-white text-xs font-semibold cursor-pointer"
            >
              <PlusCircle className="w-4 h-4" />
              {lang === 'ar' ? 'إنشاء أمر شراء' : 'Create Purchase Order'}
            </button>
          </div>
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500 uppercase">
              <tr>
                <th className="px-4 py-3 text-start">{pick('Medicine', 'الدواء')}</th>
                <th className="px-4 py-3 text-center">{pick('Available', 'المتاح')}</th>
                <th className="px-4 py-3 text-center">{pick('Min Stock', 'الحد الأدنى')}</th>
                <th className="px-4 py-3 text-center">{pick('Sold / day (30d)', 'المبيع يومياً (٣٠ يوم)')}</th>
                <th className="px-4 py-3 text-center">{pick('Days left', 'تكفي (يوم)')}</th>
                <th className="px-4 py-3 text-center">{pick('On order', 'في الطلبيات')}</th>
                <th className="px-4 py-3 text-center">{pick('Suggested Qty', 'الكمية المقترحة')}</th>
                <th className="px-4 py-3 text-end">{pick('Est. Cost', 'التكلفة التقديرية')}</th>
                <th className="px-4 py-3 text-start">{pick('Best supplier', 'أفضل مورد')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(data?.reorder_suggestions || []).map((r: any) => (
                <tr key={r.medicine_id}>
                  <td className="px-4 py-3 font-bold text-slate-900">{pick(r.name_en, r.name_ar)}</td>
                  <td className="px-4 py-3 text-center font-bold text-rose-600">{formatNum(r.available_quantity, lang)}</td>
                  <td className="px-4 py-3 text-center">{formatNum(r.min_stock, lang)}</td>
                  <td className="px-4 py-3 text-center">{formatNum(r.avg_daily_sales ?? 0, lang, 2)}</td>
                  <td className="px-4 py-3 text-center">{r.days_of_cover == null ? '-' : formatNum(r.days_of_cover, lang, 1)}</td>
                  <td className="px-4 py-3 text-center">{r.on_order_qty ? formatNum(r.on_order_qty, lang) : '-'}</td>
                  <td className="px-4 py-3 text-center font-bold text-teal-700"><bdi dir="ltr">+{formatNum(r.suggested_order_qty, lang)}</bdi></td>
                  <td className="px-4 py-3 text-end font-semibold">{money(r.estimated_cost)}</td>
                  <td className="px-4 py-3 text-xs">
                    {r.best_supplier_id ? (
                      <>
                        <span className="font-bold text-slate-800">{pick(r.best_supplier_name_en, r.best_supplier_name_ar)}</span>
                        {r.best_unit_price != null && <span className="text-slate-600"> · {money(r.best_unit_price)}</span>}
                        {r.estimated_cost_best != null && <span className="block text-slate-500">{pick('Est.', 'تقدير')} {money(r.estimated_cost_best)} · {pick(`${r.best_lead_days} days`, arCountPhrase(r.best_lead_days, AR_DAYS, (n) => formatNum(n, lang)))}{r.best_min_order_qty > 1 ? pick(` · min ${r.best_min_order_qty}`, ` · حد أدنى ${formatNum(r.best_min_order_qty, lang)}`) : ''}</span>}
                      </>
                    ) : <span className="text-slate-400">{pick('No quote', 'مفيش عرض')}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {tab === 'adjust' && (
        <div className="bg-white rounded-2xl border border-slate-200 p-6 max-w-xl">
          <h3 className="font-bold text-slate-900 mb-4">{lang === 'ar' ? 'تسوية مخزون أو تسجيل تالف' : 'Stock Adjustment / Damage / Return'}</h3>
          {!canEdit ? (
            <p className="text-sm text-rose-600">{pick('Insufficient role permissions to adjust stock.', 'صلاحياتك مش كافية لتعديل المخزون.')}</p>
          ) : (
            <form onSubmit={handleAdjust} className="space-y-4 text-sm">
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('Select Medicine Batch *', 'اختار تشغيلة الدواء *')}</label>
                <select
                  required
                  value={adjForm.batch_id}
                  onChange={(e) => setAdjForm({ ...adjForm, batch_id: e.target.value })}
                  className="w-full mt-1 px-3 py-2.5 rounded-xl border border-slate-200 bg-white"
                >
                  <option value="">{pick('-- Choose Batch --', '-- اختار التشغيلة --')}</option>
                  {(data?.batches || []).map((b: any) => (
                    <option key={b.id} value={b.id}>
                      {pick(b.medicine_name_en, b.medicine_name_ar)} | {b.batch_number} ({pick(b.branch_name_en, b.branch_name_ar)}) — {pick('Qty', 'الكمية')}: {formatNum(b.quantity, lang)}
                    </option>
                  ))}
                </select>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="text-xs font-semibold text-slate-600">{pick('Movement Type', 'نوع الحركة')}</label>
                  <select
                    value={adjForm.movement_type}
                    onChange={(e) => setAdjForm({ ...adjForm, movement_type: e.target.value })}
                    className="w-full mt-1 px-3 py-2.5 rounded-xl border border-slate-200 bg-white"
                  >
                    <option value="adjustment_in">{pick('Stock Increase (+)', 'زيادة مخزون (+)')}</option>
                    <option value="adjustment_out">{pick('Stock Decrease (-)', 'خفض مخزون (-)')}</option>
                    <option value="damage">{pick('Damaged / Broken Write-off (-)', 'تالف / مكسور (-)')}</option>
                  </select>
                  <p className="text-[11px] text-slate-500 mt-1">
                    {pick(
                      'Returning stock to a supplier? Do it from the supplier page, so the credit note is booked too.',
                      'بترجع مخزون لمورد؟ اعملها من صفحة المورد، عشان إشعار الدائن يتسجل كمان.',
                    )}
                  </p>
                </div>
                <div>
                  <label className="text-xs font-semibold text-slate-600">{pick('Quantity', 'الكمية')}</label>
                  <input
                    type="text"
                    inputMode="numeric"
                    dir="ltr"
                    autoComplete="off"
                    required
                    value={adjQty}
                    onFocus={(e) => e.target.select()}
                    onChange={(e) => setAdjQty(digitsToAscii(e.target.value))}
                    className="w-full mt-1 px-3 py-2.5 rounded-xl border border-slate-200 text-center tabular-nums"
                  />
                </div>
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('Reason / Notes *', 'السبب / ملاحظات *')}</label>
                <input aria-label={pick('e.g. Crushed box during delivery, shelf audit correction...', 'مثال: علبة مكسورة أثناء التوصيل، تصحيح جرد الرف...')}
                  required
                  value={adjForm.reason}
                  onChange={(e) => setAdjForm({ ...adjForm, reason: e.target.value })}
                  placeholder={pick('e.g. Crushed box during delivery, shelf audit correction...', 'مثال: علبة مكسورة أثناء التوصيل، تصحيح جرد الرف...')}
                  className="w-full mt-1 px-3 py-2.5 rounded-xl border border-slate-200"
                />
              </div>
              <button type="submit" className="px-5 py-2.5 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer">
                {lang === 'ar' ? 'تأكيد التسوية' : 'Apply Stock Adjustment'}
              </button>
            </form>
          )}
        </div>
      )}

      {tab === 'scancount' && <StockCountPanel />}

      {tab === 'stocktake' && (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
          <div className="p-4 border-b border-slate-100 flex items-center justify-between">
            <div>
              <h3 className="font-bold text-sm">{lang === 'ar' ? 'الجرد الفعلي والفروقات' : 'Physical Stocktake & Variance'}</h3>
              <p className="text-xs text-slate-500">{pick('Enter actual counted quantities to automatically compute and record stock variances.', 'اكتب الكميات الفعلية بعد الجرد، والنظام يحسب الفروق ويسجلها.')}</p>
            </div>
            {canEdit && (
              <div className="flex items-center gap-2">
              {countEntered > 0 && (
                <button type="button" onClick={() => { setCounts({}); setLooseCounts({}); }} className="px-3 py-2 rounded-xl border border-slate-300 text-xs font-bold cursor-pointer">{pick('Clear counts', 'مسح الكميات')}</button>
              )}
              <button
                onClick={handleStocktake}
                className="px-4 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer"
              >
                {lang === 'ar' ? 'اعتماد فروقات الجرد' : 'Apply Stocktake Counts'}
              </button>
              </div>
            )}
          </div>
          {countEntered > 0 && (
            <div data-testid="count-summary" className="px-4 py-2 border-b border-slate-100 text-xs text-slate-600 flex flex-wrap gap-x-4 gap-y-1">
              <span>{pick('Counted', 'اتعد')}: <b className="tabular-nums">{formatNum(countEntered, lang)}</b></span>
              <span>{pick('With a difference', 'فيها فرق')}: <b className="tabular-nums">{formatNum(countChanges.length, lang)}</b></span>
              <span>{pick('Net boxes', 'صافي العلب')}: <b className="tabular-nums"><bdi dir="ltr">{netUnits > 0 ? `+${formatNum(netUnits, lang)}` : formatNum(netUnits, lang)}</bdi></b></span>
              {netTablets !== 0 && <span>{pick('Net tablets', 'صافي الأقراص')}: <b className="tabular-nums"><bdi dir="ltr">{netTablets > 0 ? `+${formatNum(netTablets, lang)}` : formatNum(netTablets, lang)}</bdi></b></span>}
              {countErrors.length > 0 && <span className="text-rose-700 font-bold">{pick('Needs fixing', 'محتاج تصحيح')}: {formatNum(countErrors.length, lang)}</span>}
            </div>
          )}
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-xs text-slate-500 uppercase">
                <tr>
                  <th className="px-4 py-3 text-start">{pick('Medicine & Batch', 'الدواء والتشغيلة')}</th>
                  <th className="px-4 py-3 text-center">{pick('System Qty', 'كمية النظام')}</th>
                  <th className="px-4 py-3 text-center">{pick('Physical Count', 'الجرد الفعلي')}</th>
                  <th className="px-4 py-3 text-center">{pick('Loose Tablets', 'أقراص سايبة')}</th>
                  <th className="px-4 py-3 text-center">{pick('Variance', 'الفرق')}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {countRows.map(({ b, p, pl }: any) => {
                  const valStr = counts[b.id] ?? '';
                  const looseValStr = looseCounts[b.id] ?? '';
                  const hasVal = 'value' in p;
                  const hasLoose = 'value' in pl;
                  const diff = hasVal ? p.value - b.quantity : 0;
                  const looseNow = looseOf(b);
                  const looseDiff = hasLoose ? pl.value - looseNow : 0;
                  const err = 'error' in p ? (p.error as any) : null;
                  const looseErr = 'error' in pl ? (pl.error as any) : null;
                  const label = `${pick('Physical count', 'الجرد الفعلي')}: ${pick(b.medicine_name_en, b.medicine_name_ar)} ${b.batch_number}`;
                  const looseLabel = `${pick('Loose tablets', 'أقراص سايبة')}: ${pick(b.medicine_name_en, b.medicine_name_ar)} ${b.batch_number}`;
                  return (
                    <tr key={b.id} className={(err || looseErr) ? 'bg-rose-50/60' : (hasVal && diff !== 0) || (hasLoose && looseDiff !== 0) ? 'bg-amber-50/50' : ''}>
                      <td className="px-4 py-2.5">
                        <div className="font-semibold text-xs">{pick(b.medicine_name_en, b.medicine_name_ar)}</div>
                        <div className="text-[11px] font-mono text-slate-400">{b.batch_number} • {pick(b.branch_name_en, b.branch_name_ar)}</div>
                      </td>
                      <td className="px-4 py-2.5 text-center font-bold tabular-nums">
                        {formatNum(b.quantity, lang)}
                        {looseNow > 0 && <div className="text-[11px] font-normal text-slate-500">+ {formatNum(looseNow, lang)} {pick('tablets', 'أقراص')}</div>}
                      </td>
                      <td className="px-4 py-2.5 text-center">
                        <input
                          type="text"
                          inputMode="numeric"
                          dir="ltr"
                          autoComplete="off"
                          data-count-input={b.id}
                          aria-label={label}
                          aria-invalid={err ? true : undefined}
                          aria-describedby={err ? `count-err-${b.id}` : undefined}
                          value={valStr}
                          placeholder={String(b.quantity)}
                          onFocus={(e) => e.target.select()}
                          onChange={(e) => setCounts({ ...counts, [b.id]: digitsToAscii(e.target.value) })}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === 'ArrowDown') { e.preventDefault(); stepCount(b.id, 1); }
                            else if (e.key === 'ArrowUp') { e.preventDefault(); stepCount(b.id, -1); }
                            else if (e.key === 'Escape') { setCounts((c) => { const n = { ...c }; delete n[b.id]; return n; }); }
                          }}
                          className={`w-24 px-2.5 py-1 rounded-lg border text-center text-xs tabular-nums ${err ? 'border-rose-400 bg-white' : 'border-slate-200'}`}
                        />
                        {err && <div id={`count-err-${b.id}`} role="alert" className="mt-1 text-[11px] text-rose-700">{countErrorText(err, pick)}</div>}
                      </td>
                      <td className="px-4 py-2.5 text-center">
                        <input
                          type="text"
                          inputMode="numeric"
                          dir="ltr"
                          autoComplete="off"
                          data-loose-input={b.id}
                          aria-label={looseLabel}
                          aria-invalid={looseErr ? true : undefined}
                          aria-describedby={looseErr ? `loose-err-${b.id}` : undefined}
                          value={looseValStr}
                          placeholder={String(looseNow)}
                          onFocus={(e) => e.target.select()}
                          onChange={(e) => setLooseCounts({ ...looseCounts, [b.id]: digitsToAscii(e.target.value) })}
                          onKeyDown={(e) => {
                            if (e.key === 'Escape') { setLooseCounts((c) => { const n = { ...c }; delete n[b.id]; return n; }); }
                          }}
                          className={`w-24 px-2.5 py-1 rounded-lg border text-center text-xs tabular-nums ${looseErr ? 'border-rose-400 bg-white' : 'border-slate-200'}`}
                        />
                        {looseErr && <div id={`loose-err-${b.id}`} role="alert" className="mt-1 text-[11px] text-rose-700">{countErrorText(looseErr, pick)}</div>}
                      </td>
                      <td className={`px-4 py-2.5 text-center font-bold text-xs tabular-nums ${diff > 0 || looseDiff > 0 ? 'text-emerald-700' : diff < 0 || looseDiff < 0 ? 'text-rose-600' : 'text-slate-400'}`}>
                        {hasVal ? <bdi dir="ltr">{diff > 0 ? `+${formatNum(diff, lang)}` : formatNum(diff, lang)}</bdi> : '-'}
                        {hasLoose && looseDiff !== 0 && <div className="text-[11px]"><bdi dir="ltr">{looseDiff > 0 ? `+${formatNum(looseDiff, lang)}` : formatNum(looseDiff, lang)}</bdi> {pick('tablets', 'أقراص')}</div>}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {batchesTotal > filteredBatches.length && (
            <div className="p-3 border-t border-slate-100 flex items-center justify-between gap-3 text-xs text-slate-600">
              <span>
                {lang === 'ar'
                  ? `عرض ${formatNum(filteredBatches.length, lang)} من ${arCountPhrase(batchesTotal, AR_BATCHES, (n) => formatNum(n, lang))}`
                  : `Showing ${formatNum(filteredBatches.length, lang)} of ${formatNum(batchesTotal, lang)} batches`}
              </span>
              <button
                type="button"
                disabled={loadingMore}
                onClick={loadMore}
                className="px-3 py-1.5 rounded-xl bg-teal-700 text-white font-semibold cursor-pointer disabled:opacity-60"
              >
                {lang === 'ar' ? 'عرض المزيد' : 'Load more'}
              </button>
            </div>
          )}
          <StocktakeHistory refreshKey={historyKey} branchId={selectedBranchId} />
        </div>
      )}

      {tab === 'movements' && (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500 uppercase border-b border-slate-200">
              <tr>
                <th className="px-4 py-3 text-start">{pick('Date', 'التاريخ')}</th>
                <th className="px-4 py-3 text-start">{pick('Medicine / Batch', 'الدواء / التشغيلة')}</th>
                <th className="px-4 py-3 text-start">{pick('Type', 'النوع')}</th>
                <th className="px-4 py-3 text-center">{pick('Change', 'التغيير')} ({data?.movements?.[0]?.unit === 'tablet' ? pick('tablets', 'أقراص') : pick('units', 'وحدات')})</th>
                <th className="px-4 py-3 text-start">{pick('Reason', 'السبب')}</th>
                <th className="px-4 py-3 text-start">{pick('User', 'المستخدم')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(data?.movements || []).map((mv: any) => (
                <tr key={mv.id}>
                  <td className="px-4 py-2.5 text-xs text-slate-500">{formatDate(mv.created_at, lang, true)}</td>
                  <td className="px-4 py-2.5">
                    <div className="font-semibold text-xs">{pick(mv.medicine_name_en, mv.medicine_name_ar)}</div>
                    <div className="text-[11px] font-mono text-slate-400">{mv.batch_number}</div>
                  </td>
                  <td className="px-4 py-2.5">
                    <span className="px-2 py-0.5 rounded-full bg-slate-100 text-[11px] font-bold">{movementTypeLabel(mv.movement_type, lang)}</span>
                  </td>
                  <td className={`px-4 py-2.5 text-center font-bold text-xs ${mv.quantity_change >= 0 ? 'text-emerald-700' : 'text-rose-600'}`}>
                    <bdi dir="ltr">{mv.quantity_change > 0 ? `+${formatNum(mv.quantity_change, lang)}` : formatNum(mv.quantity_change, lang)}</bdi>
                  </td>
                  <td className="px-4 py-2.5 text-xs text-slate-600">{mv.reason}</td>
                  <td className="px-4 py-2.5 text-xs text-slate-500">{mv.user_name}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {shortageOpen && (
        <ShortageModal
          onClose={() => setShortageOpen(false)}
          branchId={selectedBranchId}
        />
      )}

      {expiryBatch && (
        <BatchExpiryDialog
          batch={expiryBatch}
          onClose={() => setExpiryBatch(null)}
          onSaved={() => load()}
        />
      )}
    </div>
  );
};

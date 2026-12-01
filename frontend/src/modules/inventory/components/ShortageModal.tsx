import React, { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, ClipboardList, MessageCircle, PackageCheck, Plus, Search, X } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { DialogBox } from '@/shared/ui/DialogBox';
import { parseCount, countErrorText, digitsToAscii } from '@/shared/lib/countInput';
import { formatNum } from '@/shared/i18n/i18n';

export interface ShortageItem {
  id: number;
  branch_id: number;
  medicine_id: number | null;
  item_name: string;
  customer_name: string;
  customer_phone: string;
  requested_qty: number;
  notes: string;
  status: 'open' | 'ordered' | 'fulfilled' | 'cancelled';
  recorded_by: number | null;
  session_id: number | null;
  created_at: string | null;
  fulfilled_at: string | null;
  whatsapp_url: string;
}

interface TopDemandedItem {
  item_name: string;
  normalized_name: string;
  request_count: number;
  total_qty: number;
}

interface ShortageListResponse {
  items: ShortageItem[];
  total: number;
  top_demanded: TopDemandedItem[];
}

export interface ShortageModalProps {
  onClose: () => void;
  initialItemName?: string;
  initialMedicineId?: number | null;
  branchId?: number | null;
  onSaved?: () => void;
}

export const ShortageModal: React.FC<ShortageModalProps> = ({
  onClose,
  initialItemName = '',
  initialMedicineId = null,
  branchId = null,
  onSaved,
}) => {
  const { lang, user, selectedBranchId, notify } = useApp();
  const ar = lang === 'ar';
  const effectiveBranchId = branchId ?? selectedBranchId ?? user?.branch_id ?? null;

  const [items, setItems] = useState<ShortageItem[]>([]);
  const [topDemanded, setTopDemanded] = useState<TopDemandedItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [statusFilter, setStatusFilter] = useState<string>('open');
  const [search, setSearch] = useState('');
  const [busyId, setBusyId] = useState<number | null>(null);
  const [justFulfilledId, setJustFulfilledId] = useState<number | null>(null);

  const [itemName, setItemName] = useState(initialItemName);
  // text, not a number box: an Arabic keyboard types ٣ and a type="number" field silently drops it
  const [requestedQty, setRequestedQty] = useState('1');
  const [customerName, setCustomerName] = useState('');
  const [customerPhone, setCustomerPhone] = useState('');
  const [notes, setNotes] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const qs = new URLSearchParams();
      if (statusFilter) qs.set('status', statusFilter);
      if (effectiveBranchId != null) qs.set('branch_id', String(effectiveBranchId));
      if (search.trim()) qs.set('search', search.trim());
      qs.set('limit', '50');
      const res = await apiRequest<ShortageListResponse>(`/api/shortages?${qs.toString()}`);
      setItems(res.items || []);
      setTopDemanded(res.top_demanded || []);
    } catch (err: any) {
      notify(err.message || (ar ? 'تعذر تحميل سجل النواقص' : 'Failed to load shortages'), 'error');
    } finally {
      setLoading(false);
    }
  }, [statusFilter, effectiveBranchId, search, ar, notify]);

  useEffect(() => {
    load();
  }, [load]);

  const submitNew = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!itemName.trim() && initialMedicineId == null) {
      notify(ar ? 'اكتب اسم الصنف المطلوب' : 'Enter the requested item name', 'error');
      return;
    }
    const pickText = (en: string, arText: string) => (ar ? arText : en);
    const parsedQty = parseCount(requestedQty, 100000);
    if ('empty' in parsedQty) {
      notify(pickText('Type the quantity.', 'اكتب الكمية.'), 'error');
      return;
    }
    if ('error' in parsedQty) {
      notify(countErrorText(parsedQty.error, pickText, 100000), 'error');
      return;
    }
    if (parsedQty.value < 1) {
      notify(pickText('The quantity must be at least 1.', 'الكمية لازم تكون ١ على الأقل.'), 'error');
      return;
    }
    setSubmitting(true);
    try {
      await apiRequest<ShortageItem>('/api/shortages', {
        method: 'POST',
        body: JSON.stringify({
          item_name: itemName.trim(),
          medicine_id: initialMedicineId,
          branch_id: effectiveBranchId,
          customer_name: customerName.trim(),
          customer_phone: customerPhone.trim(),
          requested_qty: parsedQty.value,
          notes: notes.trim(),
        }),
      });
      notify(ar ? 'تم تسجيل الناقص بنجاح' : 'Shortage logged');
      setItemName('');
      setRequestedQty('1');
      setCustomerName('');
      setCustomerPhone('');
      setNotes('');
      onSaved?.();
      await load();
    } catch (err: any) {
      notify(err.message || (ar ? 'فشل تسجيل الناقص' : 'Could not log shortage'), 'error');
    } finally {
      setSubmitting(false);
    }
  };

  const updateStatus = async (row: ShortageItem, nextStatus: ShortageItem['status']) => {
    setBusyId(row.id);
    try {
      const updated = await apiRequest<ShortageItem>(`/api/shortages/${row.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ status: nextStatus }),
      });
      setItems((prev) =>
        statusFilter && statusFilter !== nextStatus
          ? prev.map((x) => (x.id === row.id ? updated : x))
          : prev.map((x) => (x.id === row.id ? updated : x))
      );
      if (nextStatus === 'fulfilled') {
        setJustFulfilledId(row.id);
        notify(ar ? 'تم التحديث إلى متوفر — يمكنك إخطار العميل بالواتساب' : 'Marked fulfilled — WhatsApp notify ready');
      } else {
        notify(ar ? 'تم تحديث الحالة' : 'Status updated');
      }
      onSaved?.();
    } catch (err: any) {
      notify(err.message || (ar ? 'فشل تحديث الحالة' : 'Could not update shortage'), 'error');
    } finally {
      setBusyId(null);
    }
  };

  const statusBadge = (s: ShortageItem['status']) => {
    switch (s) {
      case 'open':
        return { cls: 'bg-amber-100 text-amber-800', label: ar ? 'مطلوب' : 'Open' };
      case 'ordered':
        return { cls: 'bg-sky-100 text-sky-800', label: ar ? 'تم الطلب' : 'Ordered' };
      case 'fulfilled':
        return { cls: 'bg-emerald-100 text-emerald-800', label: ar ? 'تم التوفير' : 'Fulfilled' };
      case 'cancelled':
        return { cls: 'bg-slate-100 text-slate-600', label: ar ? 'ملغي' : 'Cancelled' };
    }
  };

  const inputCls = 'w-full px-3 py-2 rounded-xl border border-slate-200 text-sm bg-white';

  return (
    <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
      <DialogBox
        onClose={onClose}
        labelledBy="shortage-modal-title"
        className="bg-white rounded-3xl w-full max-w-3xl max-h-[90vh] overflow-y-auto p-6 shadow-2xl space-y-5"
      >
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-teal-50 text-teal-700 flex items-center justify-center">
              <ClipboardList className="w-5 h-5" />
            </div>
            <div>
              <h3 id="shortage-modal-title" className="font-bold text-base text-slate-900">
                {ar ? 'سجل النواقص (رادار الطلب المفقود)' : 'Shortage Radar (Lost Demand Log)'}
              </h3>
              <p className="text-xs text-slate-500">
                {ar
                  ? 'سجّل الأصناف غير المتوفرة وأخطِر العملاء عبر واتساب فور وصولها'
                  : 'Log out-of-stock requests and notify customers on WhatsApp once restocked'}
              </p>
            </div>
          </div>
          <button type="button" onClick={onClose} aria-label={ar ? 'إغلاق' : 'Close'} className="p-1.5 rounded-lg hover:bg-slate-100">
            <X className="w-5 h-5 text-slate-500" />
          </button>
        </div>

        <form onSubmit={submitNew} className="p-4 rounded-2xl bg-slate-50 border border-slate-200 space-y-3">
          <div className="text-xs font-bold text-slate-700 flex items-center gap-1.5">
            <Plus className="w-3.5 h-3.5 text-teal-700" />
            {ar ? 'تسجيل طلب ناقص جديد' : 'Log a new shortage'}
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-4 gap-2.5">
            <input
              type="text"
              required
              maxLength={160}
              value={itemName}
              onChange={(e) => setItemName(e.target.value)}
              placeholder={ar ? 'اسم الدواء أو الصنف *' : 'Medicine / item name *'}
              aria-label={ar ? 'اسم الدواء أو الصنف' : 'Item name'}
              className={`${inputCls} sm:col-span-3`}
            />
            <input
              type="text"
              inputMode="numeric"
              dir="ltr"
              autoComplete="off"
              required
              value={requestedQty}
              onChange={(e) => setRequestedQty(digitsToAscii(e.target.value))}
              placeholder={ar ? 'الكمية' : 'Qty'}
              aria-label={ar ? 'الكمية المطلوبة' : 'Requested quantity'}
              className={`${inputCls} text-center tabular-nums`}
            />
            <input
              type="text"
              maxLength={140}
              value={customerName}
              onChange={(e) => setCustomerName(e.target.value)}
              placeholder={ar ? 'اسم العميل (اختياري)' : 'Customer name (optional)'}
              aria-label={ar ? 'اسم العميل' : 'Customer name'}
              className={`${inputCls} sm:col-span-2`}
            />
            <input
              type="tel"
              inputMode="tel"
              maxLength={40}
              value={customerPhone}
              onChange={(e) => setCustomerPhone(e.target.value)}
              placeholder={ar ? 'رقم الموبايل للواتساب (01...)' : 'WhatsApp phone (01...)'}
              aria-label={ar ? 'رقم الموبايل' : 'Customer phone'}
              className={`${inputCls} sm:col-span-2`}
            />
            <input
              type="text"
              maxLength={255}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder={ar ? 'ملاحظات (تركيز بديل، شركة...)' : 'Notes (alternative strength, brand...)'}
              aria-label={ar ? 'ملاحظات' : 'Notes'}
              className={`${inputCls} sm:col-span-3`}
            />
            <button
              type="submit"
              disabled={submitting}
              className="px-4 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold disabled:opacity-60 cursor-pointer"
            >
              {submitting ? (ar ? 'جاري الحفظ...' : 'Saving...') : (ar ? 'تسجيل الناقص' : 'Log Shortage')}
            </button>
          </div>
        </form>

        {topDemanded.length > 0 && (
          <div className="space-y-1.5">
            <div className="text-xs font-bold text-slate-600">
              {ar ? 'الأكثر طلباً (مفتوحة)' : 'Top demanded (open)'}
            </div>
            <div className="flex flex-wrap gap-1.5">
              {topDemanded.slice(0, 6).map((t) => (
                <span
                  key={t.normalized_name}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-amber-50 border border-amber-200 text-[11px] font-semibold text-amber-900"
                >
                  <span>{t.item_name}</span>
                  <span className="px-1.5 py-0.2 rounded-full bg-amber-200/70 text-[10px] font-bold">
                    {formatNum(t.total_qty, ar ? 'ar' : 'en')}
                  </span>
                </span>
              ))}
            </div>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-1.5">
            {(['open', 'ordered', 'fulfilled', ''] as const).map((st) => {
              const label =
                st === 'open'
                  ? ar ? 'مفتوحة' : 'Open'
                  : st === 'ordered'
                  ? ar ? 'مطلوبة' : 'Ordered'
                  : st === 'fulfilled'
                  ? ar ? 'متوفرة' : 'Fulfilled'
                  : ar ? 'الكل' : 'All';
              const active = statusFilter === st;
              return (
                <button
                  key={st || 'all'}
                  type="button"
                  onClick={() => setStatusFilter(st)}
                  className={`px-3 py-1.5 rounded-xl text-xs font-bold cursor-pointer border ${
                    active
                      ? 'bg-teal-700 text-white border-teal-700'
                      : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-50'
                  }`}
                >
                  {label}
                </button>
              );
            })}
          </div>
          <div className="relative w-full sm:w-56">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute top-2.5 start-3" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={ar ? 'بحث بالصنف أو العميل...' : 'Search item or customer...'}
              className="w-full ps-8 pe-3 py-1.5 rounded-xl border border-slate-200 text-xs bg-white"
            />
          </div>
        </div>

        <div className="space-y-2">
          {loading && (
            <div className="py-8 text-center text-xs text-slate-400">
              {ar ? 'جاري التحميل...' : 'Loading...'}
            </div>
          )}
          {!loading && items.length === 0 && (
            <div className="py-8 text-center text-xs text-slate-400 border border-dashed border-slate-200 rounded-2xl">
              {ar ? 'لا توجد نواقص مطابقة.' : 'No matching shortage requests.'}
            </div>
          )}
          {!loading &&
            items.map((row) => {
              const badge = statusBadge(row.status);
              const showWhatsapp = Boolean(row.whatsapp_url) && (row.status === 'fulfilled' || justFulfilledId === row.id);
              return (
                <div
                  key={row.id}
                  className="p-3 rounded-2xl border border-slate-200 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5"
                >
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-bold text-sm text-slate-900">{row.item_name}</span>
                      <span className="text-xs font-bold text-slate-500">×<bdi dir="ltr">{formatNum(row.requested_qty, ar ? 'ar' : 'en')}</bdi></span>
                      <span className={`px-2 py-0.5 rounded-full text-[11px] font-bold ${badge.cls}`}>
                        {badge.label}
                      </span>
                    </div>
                    {(row.customer_name || row.customer_phone || row.notes) && (
                      <div className="text-xs text-slate-500 flex flex-wrap gap-x-3 gap-y-0.5">
                        {row.customer_name && <span>{row.customer_name}</span>}
                        {row.customer_phone && <span dir="ltr">{row.customer_phone}</span>}
                        {row.notes && <span className="text-slate-400">{row.notes}</span>}
                      </div>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                    {row.status === 'open' && (
                      <button
                        type="button"
                        disabled={busyId === row.id}
                        onClick={() => updateStatus(row, 'ordered')}
                        className="px-2.5 py-1.5 rounded-xl border border-slate-200 text-xs font-bold text-slate-700 hover:bg-slate-50 cursor-pointer"
                      >
                        {ar ? 'تم طلبه' : 'Mark Ordered'}
                      </button>
                    )}
                    {(row.status === 'open' || row.status === 'ordered') && (
                      <button
                        type="button"
                        disabled={busyId === row.id}
                        onClick={() => updateStatus(row, 'fulfilled')}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold cursor-pointer"
                      >
                        <PackageCheck className="w-3.5 h-3.5" />
                        {ar ? 'توفر' : 'Fulfill'}
                      </button>
                    )}
                    {showWhatsapp && (
                      <a
                        href={row.whatsapp_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-xl bg-green-700 hover:bg-green-800 text-white text-xs font-bold"
                      >
                        <MessageCircle className="w-3.5 h-3.5" />
                        {ar ? 'إبلاغ واتساب' : 'Notify WhatsApp'}
                      </a>
                    )}
                    {row.status === 'fulfilled' && !row.whatsapp_url && (
                      <span className="inline-flex items-center gap-1 text-[11px] text-emerald-700 font-semibold">
                        <CheckCircle2 className="w-3.5 h-3.5" />
                        {ar ? 'مكتمل' : 'Done'}
                      </span>
                    )}
                  </div>
                </div>
              );
            })}
        </div>
      </DialogBox>
    </div>
  );
};

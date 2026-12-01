import React, { useEffect, useState } from 'react';
import { Bell, CheckCheck, AlertTriangle, Info, ShieldAlert, RefreshCw, Download } from 'lucide-react';
import { apiDownload, apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { useAbortSignal, useMountSignal } from '@/shared/hooks/useAbortSignal';
import { NotificationItem } from '@/shared/types';
import { SkeletonList } from '@/shared/ui/Skeleton';
import { formatNum, localizeDigits } from '@/shared/i18n/i18n';

export const NotificationsPage: React.FC = () => {
  const { lang, pick, refreshGlobal, notify, branches } = useApp();
  const nextSignal = useAbortSignal();
  const getMountSignal = useMountSignal();
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [filter, setFilter] = useState<'all' | 'unread' | 'critical'>('all');
  const [category, setCategory] = useState('');
  const [branchId, setBranchId] = useState('');
  const [muted, setMuted] = useState<string[]>([]);
  const [showMute, setShowMute] = useState(false);
  const CATEGORIES: Record<string, [string, string]> = {
    low_stock: ['Low stock', 'نواقص'],
    expiry: ['Expiry', 'الصلاحية'],
    payables_overdue: ['Supplier payables', 'مستحقات الموردين'],
    shift_difference: ['Shift cash', 'درج الشيفت'],
    security: ['Security', 'الأمان'],
    expired: ['Expired stock', 'مخزون منتهي'],
    purchase: ['Purchasing', 'المشتريات'],
    backup: ['Backup', 'النسخ الاحتياطي'],
    attendance: ['Attendance', 'الحضور'],
    damage_loss: ['Damage & loss', 'التالف والفاقد'],
  };
  const catLabel = (c: string) => (CATEGORIES[c] ? CATEGORIES[c][lang === 'ar' ? 1 : 0] : c);
  const relTime = (iso: string) => {
    const mins = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 60000));
    if (lang !== 'ar') {
      if (mins < 1) return 'just now';
      if (mins < 60) return `${mins}m ago`;
      const h = Math.floor(mins / 60);
      if (h < 24) return `${h}h ago`;
      return new Date(iso).toLocaleString('en-GB');
    }
    if (mins < 1) return 'دلوقتي';
    if (mins < 60) return `من ${formatNum(mins, lang)} دقيقة`;
    const h = Math.floor(mins / 60);
    if (h < 24) return `من ${formatNum(h, lang)} ساعة`;
    return new Date(iso).toLocaleString('ar-EG');
  };
  const FILTER_LABELS = { all: ['All', 'الكل'], unread: ['Unread', 'غير المقروء'], critical: ['Needs attention', 'محتاج متابعة'] } as const;

  const load = async () => {
    const signal = nextSignal();
    try {
      const qs = branchId ? `?branch_id=${branchId}` : '';
      const data = await apiRequest<NotificationItem[]>(`/api/notifications${qs}`, { signal });
      setItems(data);
      setLoadError(false);
    } catch (e: any) {
      if (e?.name === 'AbortError') return;
      setLoadError(true);
      notify(lang === 'ar' ? 'تعذر تحميل التنبيهات. جرّب تاني.' : 'Could not load alerts. Try again.', 'error');
    } finally {
      if (!signal.aborted) setLoading(false);
    }
  };

  useEffect(() => {
    load();
    apiRequest<{ muted: string[] }>('/api/notifications/preferences', { signal: getMountSignal() }).then((p) => setMuted(Array.isArray(p?.muted) ? p.muted : [])).catch(() => {});
  }, [branchId]);

  const toggleMute = async (c: string) => {
    const next = muted.includes(c) ? muted.filter((x) => x !== c) : [...muted, c];
    try {
      const r = await apiRequest<{ muted: string[] }>('/api/notifications/preferences', { method: 'PUT', body: JSON.stringify({ muted: next }) });
      setMuted(r.muted);
      await Promise.all([load(), refreshGlobal()]);
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  const failed = () =>
    notify(lang === 'ar' ? 'حصلت مشكلة، العملية متمتش. جرّب تاني.' : 'Something went wrong. Try again.', 'error');

  const markRead = async (id: number) => {
    try {
      await apiRequest(`/api/notifications/${id}/read`, { method: 'POST' });
      await Promise.all([load(), refreshGlobal()]);
    } catch {
      failed();
    }
  };

  const scanNow = async () => {
    try {
      const r = await apiRequest<{ created: number }>('/api/notifications/scan', { method: 'POST' });
      await Promise.all([load(), refreshGlobal()]);
      notify(
        r.created > 0
          ? (lang === 'ar' ? `تم إضافة ${formatNum(r.created, lang)} تنبيه جديد` : `${r.created} new alert(s)`)
          : (lang === 'ar' ? 'مفيش تنبيهات جديدة' : 'No new alerts'),
      );
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  const markAll = async () => {
    try {
      await apiRequest('/api/notifications/read-all', { method: 'POST' });
      await Promise.all([load(), refreshGlobal()]);
      notify(lang === 'ar' ? 'تم تحديد كل التنبيهات كمقروءة' : 'All alerts marked as read');
    } catch {
      failed();
    }
  };

  const visible = items.filter((n) => {
    if (filter === 'unread') return !n.is_read;
    if (filter === 'critical' && !(n.severity === 'critical' || n.severity === 'warning')) return false;
    if (category && n.category !== category) return false;
    return true;
  });
  const groups: { key: string; items: NotificationItem[] }[] = [];
  visible.forEach((n) => {
    const g = groups.find((x) => x.key === n.category);
    if (g) g.items.push(n);
    else groups.push({ key: n.category, items: [n] });
  });
  const unreadCount = items.filter((n) => !n.is_read).length;
  const exportFailed = () =>
    notify(lang === 'ar' ? 'تعذر تصدير الملف. جرّب تاني.' : 'Could not export the file. Try again.', 'error');
  const filtersActive = filter !== 'all' || category !== '' || branchId !== '';

  return (
    <div className="space-y-5 max-w-4xl">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-xl bg-white border border-slate-200 p-1">
          {(['all', 'unread', 'critical'] as const).map((f) => (
            <button
              key={f}
              onClick={() => setFilter(f)}
              aria-pressed={filter === f}
              className={`px-3.5 py-1.5 min-h-10 rounded-lg text-xs font-bold capitalize cursor-pointer ${
                filter === f ? 'bg-teal-700 text-white' : 'text-slate-600'
              }`}
            >
              {FILTER_LABELS[f][lang === 'ar' ? 1 : 0]}
            </button>
          ))}
        </div>
        <div className="flex gap-2 flex-wrap">
          <select
            value={category}
            onChange={(e) => setCategory(e.target.value)}
            className="px-3 py-2 rounded-xl border border-slate-200 bg-white text-xs font-bold"
            aria-label={lang === 'ar' ? 'النوع' : 'Type'}
          >
            <option value="">{lang === 'ar' ? 'كل الأنواع' : 'All types'}</option>
            {Object.keys(CATEGORIES).map((c) => (
              <option key={c} value={c}>{catLabel(c)}</option>
            ))}
          </select>
          {branches.length > 1 && (
          <select
            value={branchId}
            onChange={(e) => setBranchId(e.target.value)}
            className="px-3 py-2 rounded-xl border border-slate-200 bg-white text-xs font-bold"
            aria-label={lang === 'ar' ? 'الفرع' : 'Branch'}
          >
            <option value="">{lang === 'ar' ? 'كل الفروع' : 'All branches'}</option>
            {branches.map((b) => (
              <option key={b.id} value={b.id}>{pick(b.name_en, b.name_ar)}</option>
            ))}
          </select>
          )}
        </div>
        <button
          onClick={() => setShowMute((v) => !v)}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 min-h-10 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-bold cursor-pointer"
        >
          {lang === 'ar' ? 'كتم أنواع لي' : 'Mute types for me'}{muted.length > 0 ? ` (${formatNum(muted.length, lang)})` : ''}
        </button>
        {(['xlsx', 'pdf'] as const).map((f) => (
          <button
            key={f}
            onClick={() => apiDownload(`/api/reports/export?report_type=notifications&fmt=${f}&lang=${lang}`, `pharmacore_notifications.${f}`).catch(exportFailed)}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 min-h-10 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-bold cursor-pointer"
          >
            <Download className="w-4 h-4 text-teal-700" />
            {f === 'xlsx' ? (lang === 'ar' ? 'تصدير Excel' : 'Export Excel') : (lang === 'ar' ? 'تصدير PDF' : 'Export PDF')}
          </button>
        ))}
        <button
          onClick={scanNow}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 min-h-10 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-bold cursor-pointer"
        >
          <RefreshCw className="w-4 h-4 text-teal-700" />
          {lang === 'ar' ? 'فحص التنبيهات الآن' : 'Check alerts now'}
        </button>
        <button
          onClick={markAll}
          disabled={unreadCount === 0}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 min-h-10 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-bold cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
        >
          <CheckCheck className="w-4 h-4 text-teal-700" />
          {lang === 'ar' ? 'تحديد الكل كمقروء' : 'Mark All Read'}{unreadCount > 0 ? ` (${unreadCount.toLocaleString(lang === 'ar' ? 'ar-EG' : 'en-US')})` : ''}
        </button>
      </div>

      {loading && <SkeletonList label={lang === 'ar' ? 'جاري تحميل التنبيهات' : 'Loading alerts'} />}
      {!loading && loadError && items.length === 0 && (
        <div role="alert" className="bg-rose-50 rounded-2xl border border-rose-200 p-8 text-center text-rose-800 text-sm">
          <ShieldAlert className="w-8 h-8 mx-auto mb-2 opacity-60" />
          <div className="font-bold mb-3">{lang === 'ar' ? 'مقدرناش نحمّل التنبيهات' : 'We could not load the alerts'}</div>
          <button
            onClick={() => { setLoading(true); load(); }}
            className="px-3.5 py-1.5 min-h-10 rounded-xl bg-white border border-rose-200 text-xs font-bold cursor-pointer"
          >
            {lang === 'ar' ? 'إعادة المحاولة' : 'Retry'}
          </button>
        </div>
      )}
      {showMute && (
        <div className="bg-white rounded-2xl border border-slate-200 p-4 text-xs">
          <p className="text-slate-500 mb-2">
            {lang === 'ar' ? 'الأنواع المكتومة مش بتظهر ليك ولا في عداد الجرس. باقي المستخدمين مش بيتأثروا.' : 'Muted types are hidden for you and from the bell count. Other users are not affected.'}
          </p>
          <div className="flex flex-wrap gap-3">
            {['low_stock', 'expiry', 'payables_overdue', 'shift_difference'].map((c) => (
              <label key={c} className="inline-flex items-center gap-2 cursor-pointer">
                <input type="checkbox" className="accent-teal-700" checked={muted.includes(c)} onChange={() => toggleMute(c)} />
                <span className="font-bold text-slate-700">{catLabel(c)}</span>
              </label>
            ))}
          </div>
        </div>
      )}

      {!loading && !(loadError && items.length === 0) && (

      <div className="space-y-5">
        {groups.map((g) => (
          <div key={g.key}>
            <div className="flex items-center gap-2 mb-2 px-1">
              <span className="text-xs font-bold text-slate-500">{catLabel(g.key)}</span>
              <span className="text-[11px] text-slate-400">({formatNum(g.items.length, lang)})</span>
              {g.items.some((n) => !n.is_read) && (
                <span className="text-[11px] font-bold text-rose-600">
                  {lang === 'ar' ? `${formatNum(g.items.filter((n) => !n.is_read).length, lang)} غير مقروء` : `${g.items.filter((n) => !n.is_read).length} unread`}
                </span>
              )}
            </div>
            <div className="space-y-2.5">
        {g.items.map((n) => {
          const Icon = n.severity === 'critical' ? ShieldAlert : n.severity === 'warning' ? AlertTriangle : Info;
          const tone =
            n.severity === 'critical'
              ? 'border-rose-200 bg-rose-50/70 text-rose-800'
              : n.severity === 'warning'
              ? 'border-amber-200 bg-amber-50/70 text-amber-900'
              : 'border-slate-200 bg-white text-slate-800';
          return (
            <div
              key={n.id}
              className={`p-4 rounded-2xl border flex items-start justify-between gap-4 ${tone} ${n.is_read ? 'opacity-65' : ''}`}
            >
              <div className="flex items-start gap-3">
                <Icon className="w-5 h-5 mt-0.5 shrink-0" />
                <div>
                  <div className="font-bold text-sm">{localizeDigits(pick(n.title_en, n.title_ar), lang)}</div>
                  <div className="text-xs opacity-90 mt-0.5">{localizeDigits(pick(n.message_en, n.message_ar), lang)}</div>
                  <div className="text-[11px] opacity-60 mt-1.5">
                    {catLabel(n.category)} • <span title={new Date(n.created_at).toLocaleString(lang === 'ar' ? 'ar-EG' : 'en-GB')}>{relTime(n.created_at)}</span>
                  </div>
                </div>
              </div>
              {!n.is_read && (
                <button
                  onClick={() => markRead(n.id)}
                  className="px-2.5 py-1 min-h-10 rounded-lg bg-white/80 hover:bg-white border border-slate-200 text-[11px] font-bold text-slate-700 shrink-0 cursor-pointer"
                >
                  {lang === 'ar' ? 'مقروء' : 'Mark read'}
                </button>
              )}
            </div>
          );
        })}
            </div>
          </div>
        ))}
        {visible.length === 0 && (
          <div className="bg-white rounded-2xl border border-slate-200 p-10 text-center text-slate-400 text-sm">
            <Bell className="w-8 h-8 mx-auto mb-2 opacity-40" />
            {filter === 'unread' && category === '' && branchId === ''
              ? (lang === 'ar' ? 'مفيش تنبيهات غير مقروءة، كله تمام' : 'No unread alerts. All caught up.')
              : filtersActive
              ? (lang === 'ar' ? 'مفيش تنبيهات مطابقة للفلاتر الحالية' : 'No alerts match the current filters')
              : (lang === 'ar' ? 'مفيش تنبيهات دلوقتي، كله تمام' : 'All caught up. No alerts here.')}
          </div>
        )}
      </div>
      )}
    </div>
  );
};

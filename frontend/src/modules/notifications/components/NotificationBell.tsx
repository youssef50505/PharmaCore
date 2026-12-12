import React, { useEffect, useRef, useState } from 'react';
import { AlertTriangle, Bell, Info, ShieldAlert } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { NotificationItem } from '@/shared/types';
import { localizeDigits } from '@/shared/i18n/i18n';

/** Bell with a small list of the latest unread alerts (already limited to what this user may see). */
export const NotificationBell: React.FC = () => {
  const { lang, pick, setPage, unreadNotifications, refreshGlobal } = useApp();
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<NotificationItem[]>([]);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    apiRequest<NotificationItem[]>('/api/notifications?unread_only=true')
      .then((rows) => setItems(rows.slice(0, 6)))
      .catch(() => setItems([]));
    const close = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const openItem = async (n: NotificationItem) => {
    setOpen(false);
    try {
      await apiRequest(`/api/notifications/${n.id}/read`, { method: 'POST' });
      await refreshGlobal();
    } catch {
      /* the page still opens */
    }
    setPage('notifications');
  };

  return (
    <div className="relative" ref={box}>
      <button
        onClick={() => setOpen((v) => !v)}
        aria-label={lang === 'ar' ? 'التنبيهات' : 'Notifications'}
        aria-expanded={open}
        className="relative p-2 rounded-xl border border-slate-200 hover:bg-slate-100 text-slate-600 transition cursor-pointer"
      >
        <Bell className="w-4 h-4" />
        {unreadNotifications > 0 && (
          <span className="absolute -top-1 -end-1 w-4 h-4 rounded-full bg-rose-600 text-white text-[10px] font-bold flex items-center justify-center">
            {localizeDigits(unreadNotifications > 9 ? '9+' : String(unreadNotifications), lang)}
          </span>
        )}
      </button>
      {open && (
        <div className="absolute end-0 mt-2 w-80 max-w-[90vw] bg-white rounded-2xl border border-slate-200 shadow-xl z-50 overflow-hidden">
          <div className="px-4 py-3 border-b border-slate-100 text-xs font-bold text-slate-800">
            {lang === 'ar' ? 'آخر التنبيهات غير المقروءة' : 'Latest unread alerts'}
          </div>
          <div className="max-h-80 overflow-y-auto divide-y divide-slate-100">
            {items.length === 0 && (
              <div className="px-4 py-6 text-center text-xs text-slate-400">{lang === 'ar' ? 'لا توجد تنبيهات جديدة' : 'No new alerts'}</div>
            )}
            {items.map((n) => {
              const Icon = n.severity === 'critical' ? ShieldAlert : n.severity === 'warning' ? AlertTriangle : Info;
              const tone = n.severity === 'critical' ? 'text-rose-600' : n.severity === 'warning' ? 'text-amber-600' : 'text-slate-500';
              return (
                <button key={n.id} onClick={() => openItem(n)} className="w-full text-start px-4 py-3 hover:bg-slate-50 flex gap-2.5 cursor-pointer">
                  <Icon className={`w-4 h-4 mt-0.5 shrink-0 ${tone}`} />
                  <span className="min-w-0">
                    <span className="block text-xs font-bold text-slate-900 truncate">{localizeDigits(pick(n.title_en, n.title_ar), lang)}</span>
                    <span className="block text-[11px] text-slate-500 line-clamp-2">{localizeDigits(pick(n.message_en, n.message_ar), lang)}</span>
                  </span>
                </button>
              );
            })}
          </div>
          <button
            onClick={() => { setOpen(false); setPage('notifications'); }}
            className="w-full px-4 py-2.5 text-xs font-bold text-teal-700 bg-slate-50 hover:bg-slate-100 border-t border-slate-100 cursor-pointer"
          >
            {lang === 'ar' ? 'عرض كل التنبيهات' : 'View all alerts'}
          </button>
        </div>
      )}
    </div>
  );
};

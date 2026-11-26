import React, { useEffect, useState } from 'react';
import { Bell, CheckCheck, AlertTriangle, Info, ShieldAlert } from 'lucide-react';
import { apiRequest } from '../api';
import { useApp } from '../context/AppContext';
import { NotificationItem } from '../types';

export const NotificationsPage: React.FC = () => {
  const { lang, pick, refreshGlobal } = useApp();
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [filter, setFilter] = useState<'all' | 'unread' | 'critical'>('all');

  const load = async () => {
    const data = await apiRequest<NotificationItem[]>('/api/notifications');
    setItems(data);
  };

  useEffect(() => {
    load();
  }, []);

  const markRead = async (id: number) => {
    await apiRequest(`/api/notifications/${id}/read`, { method: 'POST' });
    await Promise.all([load(), refreshGlobal()]);
  };

  const markAll = async () => {
    await apiRequest('/api/notifications/read-all', { method: 'POST' });
    await Promise.all([load(), refreshGlobal()]);
  };

  const visible = items.filter((n) => {
    if (filter === 'unread') return !n.is_read;
    if (filter === 'critical') return n.severity === 'critical' || n.severity === 'warning';
    return true;
  });

  return (
    <div className="space-y-5 max-w-4xl">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-xl bg-white border border-slate-200 p-1">
          {(['all', 'unread', 'critical'] as const).map((f) => (
            <button
              key={f}
              onClick={() => setFilter(f)}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-bold capitalize cursor-pointer ${
                filter === f ? 'bg-teal-700 text-white' : 'text-slate-600'
              }`}
            >
              {f}
            </button>
          ))}
        </div>
        <button
          onClick={markAll}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-bold cursor-pointer"
        >
          <CheckCheck className="w-4 h-4 text-teal-700" />
          {lang === 'ar' ? 'تحديد الكل كمقروء' : 'Mark All Read'}
        </button>
      </div>

      <div className="space-y-2.5">
        {visible.map((n) => {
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
                  <div className="font-bold text-sm">{pick(n.title_en, n.title_ar)}</div>
                  <div className="text-xs opacity-90 mt-0.5">{pick(n.message_en, n.message_ar)}</div>
                  <div className="text-[11px] opacity-60 mt-1.5">
                    {n.category.toUpperCase()} • {new Date(n.created_at).toLocaleString()}
                  </div>
                </div>
              </div>
              {!n.is_read && (
                <button
                  onClick={() => markRead(n.id)}
                  className="px-2.5 py-1 rounded-lg bg-white/80 hover:bg-white border border-slate-200 text-[11px] font-bold text-slate-700 shrink-0 cursor-pointer"
                >
                  {lang === 'ar' ? 'مقروء' : 'Mark read'}
                </button>
              )}
            </div>
          );
        })}
        {visible.length === 0 && (
          <div className="bg-white rounded-2xl border border-slate-200 p-10 text-center text-slate-400 text-sm">
            <Bell className="w-8 h-8 mx-auto mb-2 opacity-40" />
            {lang === 'ar' ? 'لا توجد تنبيهات حالياً' : 'All caught up — no alerts here.'}
          </div>
        )}
      </div>
    </div>
  );
};

import React, { useEffect, useState } from 'react';
import { Users } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { useSharedDeviceSettings } from '@/modules/auth/lib/sharedDevice';

interface OnNow {
  session_id: number;
  user_id: number;
  name_ar: string;
  name_en: string;
  role: string;
  status: string;
  minutes_so_far?: number | null;
}

/** Who is working on this computer right now (shared-device mode only). Hours of others show only to managers. */
export const WhoIsOn: React.FC = () => {
  const { user, lang, t } = useApp();
  const cfg = useSharedDeviceSettings();
  const [rows, setRows] = useState<OnNow[]>([]);
  const ar = lang === 'ar';

  useEffect(() => {
    if (!cfg.on || !user) return;
    let alive = true;
    const load = () =>
      apiRequest<{ on_now: OnNow[] }>('/api/sessions/current')
        .then((r) => alive && setRows(r.on_now || []))
        .catch(() => {});
    load();
    const id = setInterval(load, 30_000);
    // refresh right away when sessions change (shift close, switch, logout).
    // Do NOT listen for pharmacore:session-locked here: a locked session makes this very
    // call 401, apiRequest re-dispatches that event, and the listener would re-trigger itself forever.
    window.addEventListener('pharmacore:sessions-changed', load);
    return () => {
      alive = false;
      clearInterval(id);
      window.removeEventListener('pharmacore:sessions-changed', load);
    };
  }, [cfg.on, user]);

  if (!cfg.on || !user || rows.length === 0) return null;
  const fmt0 = (m?: number | null) => (m == null ? '' : m < 1 ? (ar ? ' • الآن' : ' • just now') : m >= 60 ? ` • ${Math.floor(m / 60)}${ar ? 'س' : 'h'} ${m % 60}${ar ? 'د' : 'm'}` : ` • ${m}${ar ? 'د' : 'm'}`);
  const fmt = (m?: number | null) => (ar ? fmt0(m).replace(/\d/g, (d) => '٠١٢٣٤٥٦٧٨٩'[Number(d)]) : fmt0(m));
  return (
    <div data-testid="who-is-on" className="hidden md:flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl bg-teal-50 border border-teal-200 text-[11px] text-teal-900 max-w-[340px] overflow-hidden" title={ar ? 'على الجهاز دلوقتي' : 'On this device now'}>
      <Users className="w-3.5 h-3.5 shrink-0 text-teal-700" />
      <span className="truncate">
        {rows.map((r, i) => (
          <span key={r.session_id} className={r.user_id === user.id ? 'font-extrabold' : ''}>
            {i > 0 ? ' ، ' : ''}
            {ar ? r.name_ar : r.name_en}
            {r.status === 'locked' ? (ar ? ' 🔒' : ' (locked)') : ''}
            {fmt(r.minutes_so_far)}
          </span>
        ))}
      </span>
      <span className="sr-only">{t('role_' + user.role)}</span>
    </div>
  );
};

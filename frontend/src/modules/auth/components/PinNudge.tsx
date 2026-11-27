import React, { useEffect, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { SetPinModal } from '@/modules/auth/components/SetPinModal';
import { useSharedDeviceSettings } from '@/modules/auth/lib/sharedDevice';

// Shared-device mode: the first time someone signs in without a PIN, ask them to make one.
// "Later" hides it for this browser session only, so the quick switch is never blocked.
export const PinNudge: React.FC = () => {
  const { user, lang } = useApp();
  const cfg = useSharedDeviceSettings();
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!cfg.on || !user) return;
    const skip = `pharmacore_pin_nudge_skip_${user.id}`;
    if (sessionStorage.getItem(skip)) return;
    let alive = true;
    apiRequest<{ id: number; has_pin: boolean }[]>('/api/auth/switch-roster')
      .then((rows) => {
        if (alive && rows.find((r) => r.id === user.id)?.has_pin === false) setOpen(true);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [cfg.on, user?.id]);

  if (!open || !user) return null;
  const later = () => {
    sessionStorage.setItem(`pharmacore_pin_nudge_skip_${user.id}`, '1');
    setOpen(false);
  };
  return (
    <SetPinModal
      onClose={later}
      intro={lang === 'ar' ? 'الجهاز مشترك. اعمل رقم سري (PIN) تدخل بيه بسرعة من غير ما تكتب كلمة المرور كل مرة.' : 'This computer is shared. Set a PIN so you can switch in fast without typing your password.'}
    />
  );
};

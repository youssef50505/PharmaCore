import { useEffect, useState } from 'react';
import { apiRequest } from '@/shared/api/api';

export interface SharedDeviceSettings {
  on: boolean;
  pinRequired: boolean;
  idleMinutes: number;
}

const OFF: SharedDeviceSettings = { on: false, pinRequired: false, idleMinutes: 10 };

/** Reads the shared-device settings once. Everything stays off when the mode is off or the call fails. */
export function useSharedDeviceSettings(): SharedDeviceSettings {
  const [s, setS] = useState<SharedDeviceSettings>(OFF);
  useEffect(() => {
    let alive = true;
    apiRequest<Record<string, string>>('/api/settings')
      .then((r) => {
        if (!alive) return;
        const mins = Number(r.session_idle_lock_minutes);
        setS({
          on: String(r.shared_device_mode).toLowerCase() === 'true',
          pinRequired: String(r.session_pin_required).toLowerCase() === 'true',
          idleMinutes: Number.isFinite(mins) && mins >= 1 ? mins : 10,
        });
      })
      .catch(() => alive && setS(OFF));
    return () => {
      alive = false;
    };
  }, []);
  return s;
}

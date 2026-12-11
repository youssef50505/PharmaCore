import { useSyncExternalStore } from 'react';
import { getZoom, subscribeZoom } from '@/shared/lib/zoom';

/** The current zoom level, and a re-render whenever it changes. */
export const useZoom = (): number => useSyncExternalStore(subscribeZoom, getZoom, getZoom);

/**
 * The app's own zoom (#2693). The cashier who cannot read the sidebar at 100% has three ways to make it bigger, and
 * all three go through this file so they cannot disagree: the A- / A+ buttons in the sidebar, Ctrl with the mouse
 * wheel, and Ctrl + / - / 0.
 *
 * The page is scaled with CSS `zoom` on the root element rather than by the browser's own zoom, because the register's
 * layout mode is decided by how much room it really has: a 1366x768 window at 150% has 911x512 CSS pixels to work with,
 * and the compact band is what fits in that. `isCompactViewport` below is the one place that answers it.
 */
export const ZOOM_MIN = 100;
export const ZOOM_MAX = 110;
export const ZOOM_STEP = 10;
export const ZOOM_STORAGE_KEY = 'pharmacore_zoom_pct';

/** A zoom level the app will use: a multiple of 10 between 100 and 130. Anything else is pulled to the nearest one.
 * 130 is the ceiling for now, measured: at 150% on a 1366x768 till the invoice list has room for one row, because the
 * register's own chrome and the tender bar already take most of a 512 CSS-pixel-tall layout. A bigger till needs the
 * compact card row first (#2695), not a bigger multiplier (#2693). */
export const clampZoom = (pct: number): number => {
  if (!Number.isFinite(pct)) return ZOOM_MIN;
  const stepped = Math.round(pct / ZOOM_STEP) * ZOOM_STEP;
  return Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, stepped));
};

/** One press of A+ or A-, one notch of the wheel: never past the ends. */
export const stepZoom = (current: number, direction: 1 | -1): number => clampZoom(current + direction * ZOOM_STEP);

/** The level this machine was left at, or 100% the first time. A stored value the app cannot use reads as 100%. */
export const readZoom = (storage?: Pick<Storage, 'getItem'> | null): number => {
  try {
    const raw = (storage ?? (typeof localStorage === 'undefined' ? null : localStorage))?.getItem(ZOOM_STORAGE_KEY);
    if (raw === null || raw === undefined || raw === '') return ZOOM_MIN;
    return clampZoom(Number(raw));
  } catch {
    return ZOOM_MIN;
  }
};

/** Remembers the level on this machine: the cashier who zooms in every morning should not have to do it again. */
export const saveZoom = (pct: number, storage?: Pick<Storage, 'setItem'> | null): number => {
  const value = clampZoom(pct);
  try {
    (storage ?? (typeof localStorage === 'undefined' ? null : localStorage))?.setItem(ZOOM_STORAGE_KEY, String(value));
  } catch {
    // a full or disabled storage must not stop the zoom from working for this session
  }
  return value;
};

/** The scale the page is drawn at, as CSS `zoom` wants it: 1 = 100%. */
export const zoomFactor = (pct: number): number => clampZoom(pct) / 100;

/** Paints the level. Kept apart from the store so a test can read what it would do without a document. */
export const applyZoom = (pct: number, root?: any): void => {
  const target = root ?? (typeof document === 'undefined' ? null : document.documentElement);
  if (!target) return;
  target.style.zoom = String(zoomFactor(pct));
  // the screens that pin themselves to the window read this, so they stay one screen tall at any level (see index.css)
  target.style.setProperty?.('--app-zoom', String(zoomFactor(pct)));
};

/** The room a page drawn at `pct` really has, in CSS pixels: the window divided by the scale it is drawn at. */
export const effectiveViewport = (width: number, height: number, pct: number): { width: number; height: number } => {
  const f = zoomFactor(pct);
  return { width: width / f, height: height / f };
};

type ZoomListener = (pct: number) => void;
let current = ZOOM_MIN;
const listeners = new Set<ZoomListener>();

export const getZoom = (): number => current;

/** Sets the level everywhere at once: the store, this machine's memory, the page, and every listener. */
export const setZoom = (pct: number): number => {
  current = saveZoom(pct);
  applyZoom(current);
  listeners.forEach((listener) => listener(current));
  return current;
};

export const subscribeZoom = (listener: ZoomListener): (() => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

/** Puts the level this machine was left at onto the page. Called once, before the app renders. */
export const initZoom = (): number => {
  current = readZoom();
  applyZoom(current);
  return current;
};

/**
 * Ctrl + mouse wheel, and Ctrl + / - / 0, wired explicitly instead of left to the shell: in the desktop window a held
 * Ctrl is passed through to the page (the scanner capture lets every modified key through since #2671), and whether the
 * shell zooms on its own is not something this app can promise. Returns a function that removes both listeners.
 */
export const installZoomShortcuts = (target?: { addEventListener: any; removeEventListener: any } | null): (() => void) => {
  const el = target ?? (typeof window === 'undefined' ? null : window);
  if (!el) return () => {};
  const onWheel = (event: any) => {
    if (!event.ctrlKey && !event.metaKey) return;
    event.preventDefault();
    setZoom(stepZoom(getZoom(), event.deltaY < 0 ? 1 : -1));
  };
  const onKey = (event: any) => {
    if (!event.ctrlKey && !event.metaKey) return;
    if (event.key === '+' || event.key === '=') {
      event.preventDefault();
      setZoom(stepZoom(getZoom(), 1));
    } else if (event.key === '-' || event.key === '_') {
      event.preventDefault();
      setZoom(stepZoom(getZoom(), -1));
    } else if (event.key === '0') {
      event.preventDefault();
      setZoom(ZOOM_MIN);
    }
  };
  el.addEventListener('wheel', onWheel, { passive: false });
  el.addEventListener('keydown', onKey);
  return () => {
    el.removeEventListener('wheel', onWheel);
    el.removeEventListener('keydown', onKey);
  };
};

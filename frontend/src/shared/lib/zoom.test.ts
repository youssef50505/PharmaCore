import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  ZOOM_MAX, ZOOM_MIN, ZOOM_STEP, ZOOM_STORAGE_KEY,
  clampZoom, effectiveViewport, getZoom, initZoom, installZoomShortcuts, readZoom, saveZoom, setZoom, stepZoom, zoomFactor,
} from './zoom';
import { isCompactViewport } from '@/modules/pos/lib/compact';

const store = (initial: Record<string, string> = {}) => {
  const data = { ...initial };
  return {
    getItem: (k: string) => (k in data ? data[k] : null),
    setItem: (k: string, v: string) => { data[k] = v; },
    data,
  };
};

describe('the zoom level (#2693)', () => {
  beforeEach(() => {
    localStorage.clear();
    setZoom(ZOOM_MIN);
  });

  it('stays between 100% and 150%, in steps of 10', () => {
    expect(clampZoom(50)).toBe(ZOOM_MIN);
    expect(clampZoom(0)).toBe(ZOOM_MIN);
    expect(clampZoom(-40)).toBe(ZOOM_MIN);
    expect(clampZoom(250)).toBe(ZOOM_MAX);
    expect(ZOOM_MAX).toBe(150);
    expect(clampZoom(126)).toBe(130);
    expect(clampZoom(124)).toBe(120);
    expect(clampZoom(Number.NaN)).toBe(ZOOM_MIN);
    expect(ZOOM_STEP).toBe(10);
  });

  it('steps one notch at a time and stops at both ends', () => {
    expect(stepZoom(100, 1)).toBe(110);
    expect(stepZoom(140, 1)).toBe(150);
    expect(stepZoom(150, 1)).toBe(150);
    expect(stepZoom(110, -1)).toBe(100);
    expect(stepZoom(100, -1)).toBe(100);
  });

  it('remembers the level on this machine and gives it back on the next open', () => {
    const s = store();
    saveZoom(130, s);
    expect(s.data[ZOOM_STORAGE_KEY]).toBe('130');
    expect(readZoom(s)).toBe(130);
    saveZoom(150, s);
    expect(readZoom(s)).toBe(150);
    // a level the app cannot use reads as 100% instead of throwing or painting a broken page
    expect(readZoom(store({ [ZOOM_STORAGE_KEY]: 'nonsense' }))).toBe(ZOOM_MIN);
    expect(readZoom(store({ [ZOOM_STORAGE_KEY]: '900' }))).toBe(ZOOM_MAX);
    expect(readZoom(store())).toBe(ZOOM_MIN);
  });

  it('the saved level comes back onto the page when the app starts', () => {
    localStorage.setItem(ZOOM_STORAGE_KEY, '150');
    expect(initZoom()).toBe(150);
    expect(getZoom()).toBe(150);
    expect(document.documentElement.style.zoom).toBe('1.5');
  });

  it('a storage that refuses to save does not stop the zoom from working', () => {
    const angry = { setItem: () => { throw new Error('quota'); }, getItem: () => { throw new Error('blocked'); } };
    expect(() => saveZoom(130, angry)).not.toThrow();
    expect(saveZoom(130, angry)).toBe(130);
    expect(readZoom(angry)).toBe(ZOOM_MIN);
  });

  it('draws the page at the level, and the room it has shrinks with it', () => {
    expect(zoomFactor(100)).toBe(1);
    expect(zoomFactor(130)).toBe(1.3);
    expect(effectiveViewport(1366, 768, 100)).toEqual({ width: 1366, height: 768 });
    expect(effectiveViewport(1366, 768, 150)).toEqual({ width: 1366 / 1.5, height: 768 / 1.5 });
  });

  it('the register is compact at the zoomed size, which is the point of measuring it', () => {
    // 1366x768 is already compact at 100%; 1440x900 is not, and stays not until the zoom takes its room away
    expect(isCompactViewport(1366, 768)).toBe(true);
    expect(isCompactViewport(1440, 900)).toBe(false);
    const at150 = effectiveViewport(1440, 900, 150);
    expect(isCompactViewport(at150.width, at150.height)).toBe(true);
  });

  it('Ctrl + wheel changes the level, and a plain wheel does not', () => {
    const el = { handlers: {} as Record<string, any>, addEventListener(t: string, h: any) { this.handlers[t] = h; }, removeEventListener(t: string) { delete this.handlers[t]; } };
    const off = installZoomShortcuts(el);
    const wheel = (ctrlKey: boolean, deltaY: number) => {
      const e = { ctrlKey, deltaY, prevented: false, preventDefault() { this.prevented = true; } };
      el.handlers.wheel(e);
      return e;
    };
    expect(wheel(false, -120).prevented).toBe(false);
    expect(getZoom()).toBe(100);
    expect(wheel(true, -120).prevented).toBe(true);
    expect(getZoom()).toBe(110);
    wheel(true, -120);
    expect(getZoom()).toBe(120);
    wheel(true, 120);
    expect(getZoom()).toBe(110);
    off();
    expect(el.handlers.wheel).toBeUndefined();
  });

  it('Ctrl + / - / 0 work from the keyboard, and other keys are left alone', () => {
    const el = { handlers: {} as Record<string, any>, addEventListener(t: string, h: any) { this.handlers[t] = h; }, removeEventListener(t: string) { delete this.handlers[t]; } };
    const off = installZoomShortcuts(el);
    const key = (k: string, ctrlKey = true) => {
      const e = { key: k, ctrlKey, prevented: false, preventDefault() { this.prevented = true; } };
      el.handlers.keydown(e);
      return e;
    };
    key('+');
    expect(getZoom()).toBe(110);
    key('=');
    expect(getZoom()).toBe(120);
    key('-');
    expect(getZoom()).toBe(110);
    key('0');
    expect(getZoom()).toBe(100);
    // no modifier: the cashier is typing in the invoice, not asking for zoom
    expect(key('+', false).prevented).toBe(false);
    expect(getZoom()).toBe(100);
    off();
  });

  it('never goes past the ends however many notches arrive', () => {
    const el = { handlers: {} as Record<string, any>, addEventListener(t: string, h: any) { this.handlers[t] = h; }, removeEventListener(t: string) { delete this.handlers[t]; } };
    installZoomShortcuts(el);
    for (let i = 0; i < 40; i++) el.handlers.wheel({ ctrlKey: true, deltaY: -120, preventDefault() {} });
    expect(getZoom()).toBe(ZOOM_MAX);
    for (let i = 0; i < 40; i++) el.handlers.wheel({ ctrlKey: true, deltaY: 120, preventDefault() {} });
    expect(getZoom()).toBe(ZOOM_MIN);
  });
});

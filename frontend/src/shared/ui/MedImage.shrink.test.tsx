import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { shrinkImage } from '@/shared/ui/MedImage';

// Photos of medicine boxes are shrunk in the browser before they are uploaded, so a 4 MB phone photo
// does not become a 4 MB row. These tests pin the two things that matter: the long side never exceeds
// the limit, and the result is retried at a lower quality until it is small enough to send.
type Canvas = { width: number; height: number; toDataURL: (t?: string, q?: number) => string };

function stubCanvas(sizes: number[]) {
  const drawn: { w: number; h: number }[] = [];
  const qualities: (number | undefined)[] = [];
  let i = 0;
  const make = (): Canvas => ({
    width: 0,
    height: 0,
    toDataURL: (_t?: string, q?: number) => {
      qualities.push(q);
      const len = sizes[Math.min(i, sizes.length - 1)];
      i += 1;
      return 'data:image/jpeg;base64,' + 'A'.repeat(Math.max(0, len - 23));
    },
  });
  vi.spyOn(document, 'createElement').mockImplementation(((tag: string) => {
    if (tag !== 'canvas') return document.createElement.bind(document)(tag);
    const c = make();
    (c as any).getContext = () => ({ fillStyle: '', fillRect: () => {}, drawImage: (_i: any, _x: number, _y: number, w: number, h: number) => { drawn.push({ w, h }); } });
    return c as any;
  }) as any);
  return { drawn, qualities };
}

function stubImage(width: number, height: number, fail = false) {
  class FakeImage {
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    width = width;
    height = height;
    set src(_v: string) {
      setTimeout(() => (fail ? this.onerror?.() : this.onload?.()), 0);
    }
  }
  vi.stubGlobal('Image', FakeImage as any);
}

const file = () => new File(['x'], 'box.jpg', { type: 'image/jpeg' });

describe('shrinkImage', () => {
  beforeEach(() => {
    let n = 0;
    vi.stubGlobal('URL', Object.assign(URL, {
      createObjectURL: vi.fn(() => `blob:${++n}`),
      revokeObjectURL: vi.fn(),
    }));
  });
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('keeps the long side at the limit and the photo proportions', async () => {
    stubImage(1000, 500);
    const { drawn } = stubCanvas([4000]);
    await shrinkImage(file(), 320);
    expect(drawn).toEqual([{ w: 320, h: 160 }]);
  });

  it('never enlarges a photo that is already small', async () => {
    stubImage(200, 120);
    const { drawn } = stubCanvas([4000]);
    await shrinkImage(file(), 320);
    expect(drawn).toEqual([{ w: 200, h: 120 }]);
  });

  it('steps the quality down until the data URL fits the upload budget', async () => {
    stubImage(1000, 1000);
    const { qualities } = stubCanvas([200000, 120000]);
    const out = await shrinkImage(file(), 320);
    expect(qualities[0]).toBe(0.85);
    expect(qualities.length).toBeGreaterThan(1);
    expect(qualities[1]).toBeCloseTo(0.75, 5);
    expect(out.length).toBeLessThanOrEqual(130000);
  });

  it('frees the object URL even when the file cannot be read', async () => {
    stubImage(0, 0, true);
    stubCanvas([4000]);
    await expect(shrinkImage(file(), 320)).rejects.toThrow('Cannot read image');
    expect((URL.revokeObjectURL as any)).toHaveBeenCalledTimes(1);
  });
});

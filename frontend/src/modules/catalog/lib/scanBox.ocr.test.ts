import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// The OCR entry point behind a box photo: two passes over the same image (a contrast-stretched
// grayscale one, then the plain colour one for light text on a coloured band), merged into one set
// of lines. What matters to the pharmacist is that a line both passes read is offered once, that the
// colour pass cannot inject its own low-confidence guesses, and that the parser still gets the name.
type Line = { text: string; confidence: number; bbox: { y0: number; y1: number } };

const blocks = (lines: Line[]) => ({ data: { blocks: [{ paragraphs: [{ lines }] }] } });
const line = (text: string, confidence = 95, h = 20): Line => ({ text, confidence, bbox: { y0: 0, y1: h } });

const recognize = vi.fn();
vi.mock('tesseract.js', () => ({
  createWorker: async () => ({ setParameters: async () => {}, recognize }),
}));

function stubCanvas() {
  vi.spyOn(document, 'createElement').mockImplementation(((tag: string) => {
    if (tag !== 'canvas') return document.createElement.bind(document)(tag);
    return {
      width: 0,
      height: 0,
      getContext: () => ({
        drawImage: () => {},
        getImageData: (_x: number, _y: number, w: number, h: number) => ({ data: new Uint8ClampedArray(w * h * 4) }),
        putImageData: () => {},
      }),
    } as any;
  }) as any);
}

async function scan(passes: { gray: Line[]; colour: Line[] }) {
  let call = 0;
  recognize.mockImplementation(async () => (call++ === 0 ? blocks(passes.gray) : blocks(passes.colour)));
  const { scanBox } = await import('./scanBox');
  return scanBox({} as any, 1200, 800);
}

describe('scanBox', () => {
  beforeEach(() => {
    stubCanvas();
    recognize.mockReset();
  });
  afterEach(() => vi.restoreAllMocks());

  it('keeps the more confident reading of a line both passes saw, and only one copy of it', async () => {
    const r = await scan({
      gray: [line('PANADOL 500 mg', 60), line('24 film coated tablets', 90)],
      colour: [line('Panadol 500 mg', 95), line('Paracetamol', 92)],
    });
    // the weaker first reading must not survive: the confident pass spells it, and only once
    expect(r.raw).toContain('Panadol 500 mg');
    expect(r.raw).not.toContain('PANADOL 500 mg');
    expect(r.raw.toLowerCase().split('panadol 500 mg').length - 1).toBe(1);
    expect(r.raw).toContain('Paracetamol');
    expect(r.name).toBe('Panadol 500 mg');
  });

  it('keeps the first reading when both passes are equally confident', async () => {
    const r = await scan({
      gray: [line('PANADOL 500 mg', 95)],
      colour: [line('Panadol 500 mg', 95)],
    });
    expect(r.raw).toBe('PANADOL 500 mg');
  });

  it('drops what only the colour pass saw when it is not confident', async () => {
    const r = await scan({
      gray: [line('PANADOL 500 mg', 90)],
      colour: [line('GlaxoSmithKline Egypt', 55)],
    });
    expect(r.raw).not.toContain('GlaxoSmithKline');
  });

  it('skips fragments too short to be a medicine name', async () => {
    const r = await scan({
      gray: [line('PANADOL 500 mg', 90), line('mg', 99), line('24', 99)],
      colour: [],
    });
    expect(r.raw).toBe('PANADOL 500 mg');
  });

  it('returns the parsed strength and form with the raw text', async () => {
    const r = await scan({
      gray: [line('PANADOL', 90, 60), line('Paracetamol 500 mg', 90), line('24 film coated tablets', 88)],
      colour: [],
    });
    expect(r.name).toBe('PANADOL');
    expect(r.strength).toBe('500 mg');
    expect(r.form).toBe('Tablet');
    expect(r.qty).toBe('24 Tablets');
    expect(r.raw.split('\n')).toHaveLength(3);
  });
});

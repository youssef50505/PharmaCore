/**
 * The ETA e-invoice receipt and GS1 pack labels print QR codes that outside scanners (tax
 * authority apps, GS1 readers) must decode. uqr replaced the `qrcode` package for bundle size;
 * this test renders each matrix to pixels and decodes it with jsQR back to the exact payload.
 */
import { describe, expect, it } from 'vitest';
import jsQR from 'jsqr';
import { qrMatrix } from './qrCode';

function renderPixels(text: string, margin = 4, scale = 8) {
  const { data, size } = qrMatrix(text);
  const side = (size + margin * 2) * scale;
  const px = new Uint8ClampedArray(side * side * 4).fill(255);
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      if (!data[y][x]) continue;
      for (let dy = 0; dy < scale; dy++) {
        for (let dx = 0; dx < scale; dx++) {
          const i = ((y + margin) * scale + dy) * side * 4 + ((x + margin) * scale + dx) * 4;
          px[i] = px[i + 1] = px[i + 2] = 0;
        }
      }
    }
  }
  return { px, side };
}

function roundTrip(text: string) {
  const { px, side } = renderPixels(text);
  const decoded = jsQR(px, side, side);
  expect(decoded, `jsQR failed to decode a code for ${text.slice(0, 30)}`).not.toBeNull();
  return decoded!.data;
}

describe('qrMatrix (uqr) decodes back to the exact payload', () => {
  it('round-trips an ETA e-invoice TLV payload (base64)', () => {
    const tlv = 'ARb6x8Ln0r9Q2FkVfA2s8r0v1bXkD2x5YzEwMzEyMzQ1Njc4OTA=';
    expect(roundTrip(tlv)).toBe(tlv);
  });

  it('round-trips a GS1 pack string including the group separator', () => {
    const gs1 = '01062894350001771725010110ABC-123' + String.fromCharCode(29) + '91271031';
    expect(roundTrip(gs1)).toBe(gs1);
  });

  it('round-trips Arabic label text', () => {
    const text = 'فارما كور - دواء الصداع ٥٠٠ ملغ';
    expect(roundTrip(text)).toBe(text);
  });

  it('round-trips a long URL payload', () => {
    const url = 'https://invoices.eta.gov.eg/receipts/' + 'A'.repeat(400);
    expect(roundTrip(url)).toBe(url);
  });

  it('uses error-correction level M with a sensible module count', () => {
    const { data, size } = qrMatrix('hello');
    expect(size).toBe(23); // version 1 at M plus uqr's 1-module quiet border on every side
    expect(data[0].every((v) => !v)).toBe(true); // quiet border
    // finder patterns in three corners, just inside the border
    expect(data[1][1]).toBe(true);
    expect(data[1][size - 8]).toBe(true);
    expect(data[size - 8][1]).toBe(true);
  });
});

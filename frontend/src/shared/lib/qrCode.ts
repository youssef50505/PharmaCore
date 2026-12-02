import { encode } from 'uqr';

/**
 * QR codes for receipts and pack labels (the Egyptian e-invoice TLV payload, GS1 pack strings).
 * uqr encodes UTF-8 byte mode at error-correction level M - the same mode and level the `qrcode`
 * package produced - at a tenth of the bundle cost. Correctness is proven by decoding the
 * rendered matrix back to the exact payload in qrCode.test.ts.
 */
export interface QrOptions {
  /** Pixel width of the square image (default 128). */
  width?: number;
  /** Quiet-zone margin in modules (default 1, matching the previous renderer). */
  margin?: number;
}

export function qrMatrix(text: string): { data: boolean[][]; size: number } {
  const { data, size } = encode(text, { ecc: 'M' });
  return { data, size };
}

export async function qrToDataURL(text: string, options: QrOptions = {}): Promise<string> {
  const width = options.width ?? 128;
  const margin = options.margin ?? 1;
  const { data, size } = qrMatrix(text);
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = width;
  const ctx = canvas.getContext('2d');
  if (!ctx || typeof ctx.fillRect !== 'function') throw new Error('QR rendering needs a 2d canvas');
  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, width, width);
  const scale = width / (size + margin * 2);
  ctx.fillStyle = '#000000';
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      if (data[y][x]) {
        ctx.fillRect(Math.floor((x + margin) * scale), Math.floor((y + margin) * scale), Math.ceil(scale), Math.ceil(scale));
      }
    }
  }
  return canvas.toDataURL('image/png');
}

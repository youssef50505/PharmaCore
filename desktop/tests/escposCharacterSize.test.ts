import { describe, expect, it } from 'vitest';
import { EscPosBuilder } from '../src/hardware/escpos';
import { emulateEscPos } from '../src/hardware/escposEmulator';

// Epson ESC/POS reference, GS ! n: bits 0-2 = height magnification, bits 4-6 = width magnification.
// Double-width alone is n = 0x10, double-height alone is n = 0x01.
// https://download4.epson.biz/sec_pubs/pos/reference_en/escpos/gs_exclamation.html
const sizeByte = (opts: { width?: number; height?: number }) => {
  const bytes = new EscPosBuilder({ initialise: false }).style(opts).build();
  const at = bytes.indexOf(Buffer.from([0x1d, 0x21]));
  return bytes[at + 2];
};

describe('GS ! character size byte', () => {
  it('double width only is 0x10', () => {
    expect(sizeByte({ width: 2, height: 1 })).toBe(0x10);
  });
  it('double height only is 0x01', () => {
    expect(sizeByte({ width: 1, height: 2 })).toBe(0x01);
  });
  it('width 3 height 5 is 0x24', () => {
    expect(sizeByte({ width: 3, height: 5 })).toBe(0x24);
  });
  it('plain and 2x2 are 0x00 and 0x11', () => {
    expect(sizeByte({})).toBe(0x00);
    expect(sizeByte({ width: 2, height: 2 })).toBe(0x11);
  });
  it('the emulator reads a double-width line as scaleX 2, scaleY 1', () => {
    const bytes = new EscPosBuilder().style({ width: 2, height: 1 }).line('TOTAL').build();
    const line = emulateEscPos(bytes).lines[0];
    expect(line.scaleX).toBe(2);
    expect(line.scaleY).toBe(1);
  });
  it('a hand-written GS ! 0x10 stream is double width', () => {
    const bytes = Buffer.concat([Buffer.from([0x1d, 0x21, 0x10]), Buffer.from('A\n')]);
    const line = emulateEscPos(bytes).lines[0];
    expect(line.scaleX).toBe(2);
    expect(line.scaleY).toBe(1);
  });
});

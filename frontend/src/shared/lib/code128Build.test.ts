import { describe, expect, it } from 'vitest';
import JsBarcode from 'jsbarcode/src/JsBarcode.js';

// Guards the CODE128-only JsBarcode build (vite.config.ts): CODE128 still renders, other symbologies are gone.
describe('JsBarcode CODE128-only build', () => {
  it('renders a CODE128 barcode into an svg', () => {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    JsBarcode(svg, '6221031234567', { format: 'CODE128', displayValue: false });
    expect(svg.querySelectorAll('rect').length).toBeGreaterThan(10);
  });
  it('rejects a symbology the app does not ship', () => {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    expect(() => JsBarcode(svg, '5901234123457', { format: 'EAN13' })).toThrow();
  });
});

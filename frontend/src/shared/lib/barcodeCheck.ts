/**
 * GS1 mod-10 check digit validation for GTIN-length barcodes (EAN-8, UPC-A, EAN-13, GTIN-14).
 * Returns true/false for 8/12/13/14-digit numeric codes (the same lengths the e-invoice
 * accepts as GS1 GTIN item codes); returns null for anything else, so internal CODE-128
 * codes (letters, other lengths) are not flagged.
 */
export function hasValidGs1CheckDigit(code: string): boolean | null {
  if (!/^\d{8}$|^\d{12}$|^\d{13}$|^\d{14}$/.test(code)) return null;
  const digits = code.split('').map(Number);
  const check = digits.pop() as number;
  const sum = digits.reverse().reduce((acc, d, i) => acc + d * (i % 2 === 0 ? 3 : 1), 0);
  return (10 - (sum % 10)) % 10 === check;
}

/**
 * True when two codes are the same GTIN: equal strings, or numeric 8/12/13/14-digit codes that differ only by
 * leading zeros (EAN-13 vs GTIN-14 carton code vs UPC-A). The server's duplicate guard uses the same rule.
 */
export function sameBarcode(a: string, b: string): boolean {
  if (a === b) return true;
  const gtin = /^\d{8}$|^\d{12}$|^\d{13}$|^\d{14}$/;
  return gtin.test(a) && gtin.test(b) && a.replace(/^0+/, '') === b.replace(/^0+/, '');
}

/**
 * The Barcode Studio's internal QR label encodes a small JSON object ({"id", "barcode", "name", ...}).
 * A scanner types that text into the POS search box, so pull the medicine barcode back out of it.
 * Returns the raw input unchanged for anything that is not such a payload.
 */
export function unwrapInternalQr(raw: string): string {
  const s = raw.trim();
  if (!s.startsWith('{') || !s.endsWith('}')) return raw;
  try {
    const o = JSON.parse(s);
    if (o && typeof o === 'object' && typeof o.barcode === 'string' && o.barcode.trim()) return o.barcode.trim();
  } catch {
    /* not JSON: leave as typed */
  }
  return raw;
}

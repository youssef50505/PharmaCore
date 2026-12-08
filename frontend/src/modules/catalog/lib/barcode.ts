/**
 * An in-store EAN-13 for a medicine that has no barcode yet (#1737).
 *
 * The add-medicine form used to fill the field with `6221001` plus six random digits, which is a real GTIN prefix with
 * an invented check digit: measured over 1,000 draws, 90.6% were not valid EAN-13 at all, so a printed label did not
 * scan, and the 9.4% that did scan carried a code that may belong to another product.
 *
 * Two things make this one safe: the leading 2, which GS1 reserves for codes a shop mints for its own use, so it can
 * never collide with a manufacturer's GTIN, and a computed check digit, so the printed label scans.
 */
export function internalEan13(): string {
  let body = '2';
  for (let i = 0; i < 11; i++) body += Math.floor(Math.random() * 10).toString();
  let sum = 0;
  for (let i = 0; i < 12; i++) sum += Number(body[i]) * (i % 2 ? 3 : 1);
  return body + ((10 - (sum % 10)) % 10).toString();
}

/** The EAN-13 check digit of a twelve-digit body, so a caller can validate a code it was given. */
export function ean13CheckDigit(body: string): number {
  let sum = 0;
  for (let i = 0; i < 12; i++) sum += Number(body[i]) * (i % 2 ? 3 : 1);
  return (10 - (sum % 10)) % 10;
}

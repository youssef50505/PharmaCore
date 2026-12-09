/**
 * An in-store EAN-13 for a medicine that has no barcode of its own (#1737).
 *
 * The add-medicine form used to fill the barcode field with `6221001` plus six random digits - a real GTIN prefix with
 * an invented check digit. Measured over 1,000 draws, 90.6% were not valid EAN-13 at all, so a printed label did not
 * scan, and the 9.4% that did scan carried a number that may belong to another product. Worse, the field looked like
 * the pack's own barcode: a pack scanned at the till found nothing, a recall by the printed barcode found nothing, and
 * adding the same product twice produced two medicine rows because the two invented numbers differed.
 *
 * The form starts empty now, and a shop that needs a code for an unpackaged product asks for one. Two things make the
 * code safe: the leading 2, which GS1 reserves for the codes a shop mints for its own use, so it can never collide with
 * a manufacturer's GTIN, and a computed check digit, so the printed label scans.
 */
export function internalEan13(): string {
  let body = '2';
  for (let i = 0; i < 11; i++) body += Math.floor(Math.random() * 10).toString();
  return body + ean13CheckDigit(body).toString();
}

/** The EAN-13 check digit of a twelve-digit body, so a caller can validate a code it was given. */
export function ean13CheckDigit(body: string): number {
  let sum = 0;
  for (let i = 0; i < 12; i++) sum += Number(body[i]) * (i % 2 ? 3 : 1);
  return (10 - (sum % 10)) % 10;
}

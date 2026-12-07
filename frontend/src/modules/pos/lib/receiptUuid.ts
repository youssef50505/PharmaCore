/**
 * How the e-receipt UUID is broken for the paper (#1826 follow-up).
 *
 * ETA hands the receipt a 64-character hex key (`header.n must be 64 hex characters`, einvoice_validation.py) and the
 * slip has to carry it in full: an inspector and the pharmacy both find the sale by typing it. Printed as one string
 * the line runs off a 58mm roll and the thermal head cuts its ends, and left to `break-all` it breaks wherever the roll
 * happens to end, so the same number looked different on every printer.
 *
 * Four lines of exactly sixteen characters is the same break everywhere, and the equal length is what tells the reader
 * the break is deliberate.
 */
export const UUID_CHUNK = 16;
export const UUID_CHUNKS = 4;

const UUID64 = /^[0-9a-f]{64}$/i;

/**
 * The UUID as the four lines the paper prints, or the value untouched as a single line when it is not a 64-hex UUID.
 *
 * A tax receipt is not a place to guess: a value that is not the shape ETA issues is printed exactly as it arrived
 * (and wrapped by the paper's own `break-all`), never padded, never cut in the middle to fit the four-line shape.
 * Case is kept, so `join('')` always gives back the exact string the receipt was handed.
 */
export function uuidChunks(uuid: string): string[] {
  const value = String(uuid ?? '').trim();
  if (!UUID64.test(value)) return value ? [value] : [];
  return Array.from({ length: UUID_CHUNKS }, (_, i) => value.slice(i * UUID_CHUNK, (i + 1) * UUID_CHUNK));
}

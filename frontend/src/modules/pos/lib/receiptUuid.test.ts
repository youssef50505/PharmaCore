/**
 * How the e-receipt UUID is broken for the paper (#1826 follow-up).
 *
 * The slip used to print the UUID as 36 + 28 characters and let `break-all` finish the job wherever the roll ended,
 * so the same number broke in a different place on a 58mm and an 80mm printer and nothing said the break was
 * deliberate. Four lines of exactly sixteen characters is the same break on every printer, and the equal length is
 * what makes it read as a decision rather than an accident.
 *
 * No pixel measurement lives here on purpose: a margin moves with the font or the browser build, and a test that
 * fails for reasons of its own teaches people to ignore it. The paper is measured by hand; these hold the shape.
 */
import { describe, expect, it } from 'vitest';
import { uuidChunks } from './receiptUuid';

const UUID = '7eef7ad64529b78b9b988c93dcee1289d660ae39985abd3954c3f6f94d27d88a';

describe('the e-receipt UUID on the slip', () => {
  it('is four lines of exactly sixteen characters', () => {
    const lines = uuidChunks(UUID);
    expect(lines).toHaveLength(4);
    for (const line of lines) expect(line).toHaveLength(16);
  });

  it('prints the whole uuid, in order', () => {
    expect(uuidChunks(UUID).join('')).toBe(UUID);
  });

  it('adds no separator of its own', () => {
    for (const line of uuidChunks(UUID)) expect(line).toMatch(/^[0-9a-f]{16}$/);
  });

  it('keeps the case it was given, so the paper carries the number it was handed', () => {
    const upper = UUID.toUpperCase();
    expect(uuidChunks(upper).join('')).toBe(upper);
    for (const line of uuidChunks(upper)) expect(line).toHaveLength(16);
  });

  // A tax receipt is not a place to guess: anything that is not a 64-hex UUID prints as the one line it is. No
  // padding, no cut in the middle, nothing invented to make it fit the four-line shape.
  it('never pads or cuts a value that is not a 64-hex uuid', () => {
    const notUuids = [
      '7eef7ad64529b78b9b988c93dcee12', // 32 hex
      '7eef7ad6-4529-b78b-9b98-8c93dcee1289-d660-ae39', // dashed
      'INV-2026-0091',
      '7eef7ad64529b78b9b988c93dcee1289d660ae39985abd3954c3f6f94d27d88a0', // 65 hex
      '',
    ];
    for (const value of notUuids) expect(uuidChunks(value)).toEqual(value ? [value] : []);
  });
});

import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { DESKTOP_ERRORS, desktopFailure } from './desktopErrors';

const CODES = readFileSync('../desktop/src/shared/ipcCodes.ts', 'utf8');
const VALIDATORS = readFileSync('../desktop/src/ipc/validators.ts', 'utf8');

describe('desktop panel refusals', () => {
  it('has an Arabic and an English sentence for every code the main process can return', () => {
    const codes = [...CODES.matchAll(/^ {2}'([a-z0-9_]+)',$/gm)].map((m) => m[1]);
    expect(codes.length).toBeGreaterThan(5);
    expect(codes.filter((c) => !DESKTOP_ERRORS[c])).toEqual([]);
    for (const [code, [ar, en]] of Object.entries(DESKTOP_ERRORS)) {
      expect(ar, code).toMatch(/[\u0600-\u06FF]/);
      expect(en, code).toMatch(/[A-Za-z]/);
      expect(ar + en, code).not.toMatch(/\u2014/);
    }
  });

  it('keeps the two sides in step: every listed code is raised somewhere in the validators', () => {
    const codes = [...CODES.matchAll(/^ {2}'([a-z0-9_]+)',$/gm)].map((m) => m[1]);
    expect(codes.filter((c) => !VALIDATORS.includes(`'${c}'`))).toEqual([]);
  });

  it('has no copy for a code that does not exist', () => {
    const codes = new Set([...CODES.matchAll(/^ {2}'([a-z0-9_]+)',$/gm)].map((m) => m[1]));
    expect(Object.keys(DESKTOP_ERRORS).filter((c) => !codes.has(c))).toEqual([]);
  });

  it('answers null for a code it does not know, so the panel keeps its own generic line', () => {
    expect(desktopFailure('not_a_code')).toBeNull();
    expect(desktopFailure(undefined)).toBeNull();
    expect(desktopFailure('port_range')?.[0]).toMatch(/[\u0600-\u06FF]/);
  });
});

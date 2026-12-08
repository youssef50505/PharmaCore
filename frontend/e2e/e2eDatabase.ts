// One place for the database the e2e run uses, because two things depend on it agreeing: the API the config
// starts (playwright.config.ts) and the per-spec reset (e2e/fixtures.ts), which must refuse to wipe a database
// that is not the e2e one.

export const DEFAULT_E2E_DATABASE_URL = 'sqlite:////tmp/pharmacore-e2e.db';

export function e2eDatabaseUrl(): string {
  return process.env.E2E_DATABASE_URL || DEFAULT_E2E_DATABASE_URL;
}

/** A database the suite is allowed to wipe and reseed: the throwaway file whose name says e2e, never a pharmacy. */
export function isDemoDatabase(url: string): boolean {
  return /e2e/i.test(url);
}

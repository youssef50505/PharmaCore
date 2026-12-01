import fs from 'node:fs';
import path from 'node:path';
import { atomicWriteJson } from '../config/store';
import type { SetupDraft } from '../shared/types';

/**
 * Decides whether the first-run setup wizard runs, and remembers that it finished.
 *
 * The wizard is for a brand-new installation of the packaged app. It never runs for an installation that already
 * has settings or a database (an upgrade from an earlier version), so no running pharmacy is interrupted.
 */

export const SETUP_STATE_FILE = 'setup-state.json';

export interface SetupStateFile {
  version: 1;
  completed: boolean;
  completedAt?: string;
  /** Why the wizard is considered done. */
  reason?: 'wizard' | 'existing-install' | 'skipped';
  mode?: 'local' | 'lan';
  /** Non-secret wizard account fields, kept so closing the wizard mid-way does not lose them. Passwords are never stored. */
  draft?: SetupDraft;
}

const DRAFT_KEYS: ReadonlyArray<keyof SetupDraft> = [
  'pharmacyNameAr',
  'pharmacyNameEn',
  'branchNameAr',
  'branchNameEn',
  'ownerUsername',
  'ownerFullNameAr',
  'ownerFullNameEn',
];

/** Keep only the whitelisted non-secret fields, trimmed and length-capped; anything else (passwords, junk) is dropped. */
export function sanitizeSetupDraft(raw: unknown): SetupDraft | undefined {
  if (!raw || typeof raw !== 'object') return undefined;
  const out: SetupDraft = {};
  for (const key of DRAFT_KEYS) {
    const value = (raw as Record<string, unknown>)[key];
    if (typeof value !== 'string') continue;
    const trimmed = value.trim().slice(0, 200);
    if (trimmed) out[key] = trimmed;
  }
  return Object.keys(out).length > 0 ? out : undefined;
}

export interface WizardDecisionInput {
  isPackaged: boolean;
  env: NodeJS.ProcessEnv;
  state: SetupStateFile | null;
  configExists: boolean;
  databaseExists: boolean;
}

export type WizardDecision =
  | { run: true }
  | { run: false; markDone?: 'existing-install' | 'skipped' };

export function decideWizard(input: WizardDecisionInput): WizardDecision {
  const { env, state } = input;
  if (state?.completed) return { run: false };
  if (env.PHARMACORE_SKIP_SETUP_WIZARD === '1') return { run: false, markDone: 'skipped' };
  if (env.PHARMACORE_FORCE_SETUP_WIZARD === '1') return { run: true };
  // The wizard started on an earlier run and was not finished: offer it again.
  if (state && !state.completed) return { run: true };
  if (!input.isPackaged) return { run: false };
  if (input.configExists || input.databaseExists) return { run: false, markDone: 'existing-install' };
  return { run: true };
}

export class SetupStateStore {
  private readonly file: string;

  constructor(userDataDir: string) {
    this.file = path.join(userDataDir, SETUP_STATE_FILE);
  }

  load(): SetupStateFile | null {
    try {
      const raw = JSON.parse(fs.readFileSync(this.file, 'utf-8')) as Partial<SetupStateFile>;
      if (!raw || typeof raw !== 'object') return null;
      return {
        version: 1,
        completed: raw.completed === true,
        completedAt: typeof raw.completedAt === 'string' ? raw.completedAt : undefined,
        reason: raw.reason,
        mode: raw.mode === 'lan' ? 'lan' : raw.mode === 'local' ? 'local' : undefined,
        draft: sanitizeSetupDraft(raw.draft),
      };
    } catch {
      return null;
    }
  }

  markStarted(): void {
    if (this.load()) return;
    atomicWriteJson(this.file, { version: 1, completed: false } satisfies SetupStateFile);
  }

  markDone(reason: NonNullable<SetupStateFile['reason']>, mode?: 'local' | 'lan', now: Date = new Date()): void {
    // A fresh write without the draft: finishing the wizard clears it.
    atomicWriteJson(this.file, { version: 1, completed: true, completedAt: now.toISOString(), reason, mode } satisfies SetupStateFile);
  }

  /** Save the wizard's non-secret fields as the person types, so a closed wizard re-opens with them filled in. */
  saveDraft(raw: unknown): void {
    const current = this.load() ?? { version: 1 as const, completed: false };
    const draft = sanitizeSetupDraft(raw);
    const next: SetupStateFile = { ...current };
    if (draft) next.draft = draft;
    else delete next.draft;
    atomicWriteJson(this.file, next);
  }
}

import fs from 'node:fs';
import path from 'node:path';
import { SetupAdminInput } from '../shared/types';
import { ApiResponse, requestEngineJson } from './engineApi';

/** The file the engine writes its one-time setup code to, and prints on its console (#1975). Same name as
 * `TOKEN_FILENAME` in backend/app/modules/auth/setup_token.py. */
export const SETUP_TOKEN_FILENAME = '.setup_token';

/**
 * The code this machine's engine printed, or undefined when there is none.
 *
 * A missing file is a normal state, not an error: the engine deletes it the moment setup finishes, so a reinstall over
 * existing data has none, and a build that predates the code never made one. The request then goes without the header
 * and the engine's own answer decides - which is why this returns undefined instead of throwing.
 */
export function readSetupToken(dataDir: string): string | undefined {
  try {
    const code = fs.readFileSync(path.join(dataDir, SETUP_TOKEN_FILENAME), 'utf-8').trim();
    return code === '' ? undefined : code;
  } catch {
    return undefined;
  }
}

export type RequestFn = (
  baseUrl: string,
  method: 'GET' | 'POST' | 'PUT',
  pathName: string,
  options?: { body?: unknown; token?: string; setupToken?: string; timeoutMs?: number }
) => Promise<ApiResponse>;

export interface ProvisionBackupSettings {
  enabled: boolean;
  intervalHours: number;
  keep: number;
}

export interface ProvisionResult {
  ok: boolean;
  /** `already_set_up`: the database already has accounts, nothing was created. */
  code?: 'already_set_up' | 'invalid' | 'engine_error' | 'backup_setting_failed';
  error?: string;
}

function detailOf(res: ApiResponse): string {
  const body = res.json as { detail?: unknown } | null;
  if (body && typeof body.detail === 'string') return body.detail;
  if (body && Array.isArray(body.detail)) {
    return body.detail
      .map((d) => (d && typeof d === 'object' && 'msg' in d ? String((d as { msg: unknown }).msg) : ''))
      .filter(Boolean)
      .join('; ');
  }
  return `the engine answered ${res.status}`;
}

/**
 * Creates the pharmacy, the first branch and the owner account through the engine's own one-time setup endpoint,
 * then turns on the engine's scheduled backups (the go-live checklist looks for that setting). The password
 * is used for these calls only. It is not stored, logged, or kept after this function returns.
 */
export async function provisionOwner(
  apiUrl: string,
  admin: SetupAdminInput,
  backup: ProvisionBackupSettings,
  request: RequestFn = requestEngineJson,
  setupToken?: string
): Promise<ProvisionResult> {
  let state: ApiResponse;
  try {
    state = await request(apiUrl, 'GET', '/api/setup/state');
  } catch (err) {
    return { ok: false, code: 'engine_error', error: (err as Error).message };
  }
  if (state.status !== 200) return { ok: false, code: 'engine_error', error: detailOf(state) };
  if ((state.json as { needs_setup?: boolean } | null)?.needs_setup === false) return { ok: true, code: 'already_set_up' };

  let created: ApiResponse;
  try {
    created = await request(apiUrl, 'POST', '/api/setup/bootstrap', {
      // the engine refuses every first-run write until the code it printed is presented (#1975)
      setupToken,
      body: {
        pharmacy_name_ar: admin.pharmacyNameAr,
        pharmacy_name_en: admin.pharmacyNameEn,
        branch_name_ar: admin.branchNameAr,
        branch_name_en: admin.branchNameEn,
        owner_username: admin.ownerUsername,
        owner_full_name_ar: admin.ownerFullNameAr,
        owner_full_name_en: admin.ownerFullNameEn,
        owner_password: admin.ownerPassword,
      },
    });
  } catch (err) {
    return { ok: false, code: 'engine_error', error: (err as Error).message };
  }
  if (created.status === 409) return { ok: true, code: 'already_set_up' };
  if (created.status === 422) return { ok: false, code: 'invalid', error: detailOf(created) };
  if (created.status === 403 && (created.json as { code?: unknown } | null)?.code === 'setup_token_required') {
    // the file was missing or stale: say which door refused, not "the engine answered 403"
    return {
      ok: false,
      code: 'engine_error',
      error: `${detailOf(created)} Look for the setup code in the engine console of this PC, or in ${SETUP_TOKEN_FILENAME} in its data folder.`,
    };
  }
  if (created.status !== 200) return { ok: false, code: 'engine_error', error: detailOf(created) };

  try {
    const login = await request(apiUrl, 'POST', '/api/auth/login', {
      body: { username: admin.ownerUsername, password: admin.ownerPassword },
    });
    const token = (login.json as { access_token?: unknown } | null)?.access_token;
    if (login.status !== 200 || typeof token !== 'string') {
      return { ok: true, code: 'backup_setting_failed', error: 'The account was created, but scheduled backups could not be switched on in the engine.' };
    }
    const saved = await request(apiUrl, 'PUT', '/api/settings', {
      token,
      body: {
        settings: {
          backup_auto_enabled: backup.enabled ? 'true' : 'false',
          backup_interval_hours: String(backup.intervalHours),
          backup_keep_last: String(backup.keep),
        },
      },
    });
    if (saved.status !== 200) {
      return { ok: true, code: 'backup_setting_failed', error: detailOf(saved) };
    }
  } catch (err) {
    return { ok: true, code: 'backup_setting_failed', error: (err as Error).message };
  }
  return { ok: true };
}

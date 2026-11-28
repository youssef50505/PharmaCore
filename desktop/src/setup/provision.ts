import { SetupAdminInput } from '../shared/types';
import { ApiResponse, requestEngineJson } from './engineApi';

export type RequestFn = (
  baseUrl: string,
  method: 'GET' | 'POST' | 'PUT',
  pathName: string,
  options?: { body?: unknown; token?: string; timeoutMs?: number }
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
  request: RequestFn = requestEngineJson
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

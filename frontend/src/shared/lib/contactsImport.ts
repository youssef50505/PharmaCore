import { apiRequest } from '@/shared/api/api';

import { isOwnerRole } from '@/shared/lib/roles';
/** Customers / suppliers migration import: types and API calls.
 *  Backend contract mirrors the catalog import: preview writes nothing,
 *  apply sends the same file with the preview's SHA-256. */

export type ContactsImportKind = 'customers' | 'suppliers';

export interface ContactsImportItem {
  line: number;
  action: 'create' | 'existing' | 'error';
  name: string;
  message_en: string;
  message_ar: string;
}

export interface ContactsImportReport {
  kind: ContactsImportKind;
  file_sha256: string;
  rows_in_file: number;
  columns_used: string[];
  columns_ignored: string[];
  counts: { create?: number; existing?: number; error?: number };
  run_id: number | null;
  items: ContactsImportItem[];
  items_total: number;
  items_truncated: boolean;
}

export interface ContactsImportRun {
  id: number;
  kind: ContactsImportKind;
  filename: string;
  rows_total: number;
  created: number;
  skipped: number;
  existing: number;
  source_label: string;
  username: string;
  created_at: string | null;
}

export const IMPORT_ROLES = ['admin', 'pharmacist'];
export const canImportContacts = (role?: string | null): boolean =>
  isOwnerRole(role) || (!!role && IMPORT_ROLES.includes(role));  // the API lets an owner-role account through every 'admin' check

export const MAX_FILE_BYTES = 10 * 1024 * 1024;

export type FileCheck = 'ok' | 'empty' | 'too_big' | 'old_excel' | 'bad_type';

export function checkContactsFile(file: { name: string; size: number }): FileCheck {
  const name = file.name.toLowerCase();
  if (name.endsWith('.xls')) return 'old_excel';
  if (!(name.endsWith('.csv') || name.endsWith('.xlsx') || name.endsWith('.txt'))) return 'bad_type';
  if (file.size <= 0) return 'empty';
  if (file.size > MAX_FILE_BYTES) return 'too_big';
  return 'ok';
}

export const previewContactsImport = (kind: ContactsImportKind, file: File, signal?: AbortSignal) => {
  const fd = new FormData();
  fd.append('file', file);
  return apiRequest<ContactsImportReport>(`/api/contacts/import/${kind}/preview`, { method: 'POST', body: fd, signal });
};

export const applyContactsImport = (kind: ContactsImportKind, file: File, expectedSha256: string, sourceLabel: string) => {
  const fd = new FormData();
  fd.append('file', file);
  fd.append('expected_sha256', expectedSha256);
  fd.append('source_label', sourceLabel.trim().slice(0, 160));
  return apiRequest<ContactsImportReport>(`/api/contacts/import/${kind}/apply`, { method: 'POST', body: fd });
};

export const fetchContactsRuns = (kind: ContactsImportKind, signal?: AbortSignal) =>
  apiRequest<ContactsImportRun[]>(`/api/contacts/import/runs?kind=${kind}&limit=20`, { signal });

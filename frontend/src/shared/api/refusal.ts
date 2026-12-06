/**
 * The refusal code on an error, read from the response's own `code`.
 *
 * docs/architecture/api-overview.md is explicit that clients branch on `code`, never on `detail` wording, and the
 * error envelope always carries one. The message is only the fallback, for an error that arrived without a code:
 * the server writes `code: sentence` into its detail, so the prefix is the last machine-readable thing left in it.
 */
export function refusalCode(e: any): string {
  const direct = String(e?.code || '');
  if (direct) return direct;
  const m = String(e?.message || '').match(/^([a-z0-9_]+)\s*:/);
  return m ? m[1] : '';
}

/** True when the error is that refusal, by its code or by the code prefix on its message. */
export function isRefusal(e: any, code: string): boolean {
  return refusalCode(e) === code;
}

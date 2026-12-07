/**
 * The LAN version rule, in one place.
 *
 * A POS terminal and the server it sells against must run the same build: a cashier on an older client keeps
 * selling until the server rejects the first sale on a field it started requiring (#2221). The comparison is
 * exact - in this project a patch bump is a contract break, so there is no "close enough".
 */

export type VersionVerdict = 'ok' | 'mismatch' | 'unknown';

/**
 * Compares the version a server declares with the version of this build.
 * `unknown` means the server declared nothing usable: that is a refusal, never a pass - we cannot vouch for a
 * server we cannot identify.
 */
export function compareServerVersion(declared: string | undefined, clientVersion: string): VersionVerdict {
  const server = typeof declared === 'string' ? declared.trim() : '';
  const client = typeof clientVersion === 'string' ? clientVersion.trim() : '';
  if (!server || !client) return 'unknown';
  return server === client ? 'ok' : 'mismatch';
}

/**
 * The one Arabic sentence the counter sees. It names both numbers, or says plainly that the server declared none
 * (a server older than the check) - it never invents a version.
 *
 * "مسؤول النظام" is deliberate, not a slip for the product's usual "المدير": whoever can update a shared LAN
 * server is not always the pharmacy owner, and the sentence has to point at the person who can fix it. Do not
 * "correct" it to المدير - the wording is a decision, not a typo.
 */
export function versionMismatchMessage(serverVersion: string | null, clientVersion: string): string {
  const client = typeof clientVersion === 'string' && clientVersion.trim() ? clientVersion.trim() : '—';
  const server = typeof serverVersion === 'string' ? serverVersion.trim() : '';
  if (!server) {
    return `السيرفر مش معلن إصداره، فمش ممكن نتأكد إنه متوافق مع البرنامج (${client}). حدّث السيرفر أو كلّم مسؤول النظام.`;
  }
  return `السيرفر على إصدار ${server} والبرنامج على إصدار ${client}. حدّث البرنامج أو كلّم مسؤول النظام.`;
}

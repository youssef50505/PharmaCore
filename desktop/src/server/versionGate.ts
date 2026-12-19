/**
 * The LAN version rule, in one place.
 *
 * A POS terminal and the server it sells against must run compatible builds: a cashier on a client the server has
 * moved past keeps selling until the first sale is refused on a field the server started requiring (#2221, #2333).
 *
 * The rule is `major.minor`, not the whole string, and it refuses only on evidence of incompatibility:
 *
 *   ok        same major.minor and the same patch - nothing to say
 *   patch     same major.minor, another patch (or an `-rcN` build of it): allowed, and logged. The version lives in
 *             three independent literals (`backend/app/main.py`, `frontend/package.json`, `desktop/package.json`)
 *             that nothing forces to move together, so a patch gap is a release-bookkeeping fact, not a contract
 *             break. A gate that closes a pharmacy over a bump is a gate that closes pharmacies.
 *   mismatch  another major.minor: the API contract may have moved, so the counter must not sell
 *   unknown   the server declared no usable version: allowed and logged, never a refusal. Refusing on a missing
 *             fact closes a shop mid-day on no evidence - the installed v2.0.10 server does not report `version`
 *             at all, so "missing means block" would stop every terminal in the country on the first update.
 *
 *             THIS IS TEMPORARY. `unknown` passes because the shipped 2.0.10 server answers without `version`, and
 *             that is a fact about the field today, not a law of the gate. Flip it to a refusal - with its own
 *             sentence, different from "cannot reach the server" - once every server in the field returns a
 *             version. Tracked in #2440, which stays open until that is true. Whoever changes this line: the test
 *             "lets a till write through while the server declares no version" (desktop/tests/loopback.test.ts)
 *             exists to make the flip a decision, so it has to change with it.
 *
 * What makes `major.minor` safe is the rule in CONTRIBUTING.md: an API-contract change (a required field, a renamed
 * field, a changed response shape) bumps `minor`, never `patch`.
 */

export type VersionVerdict = 'ok' | 'patch' | 'mismatch' | 'unknown';

/** `2.0.11` / `2.0.11-rc3` / `v2.0.11` -> `2.0`. null when the string carries no readable number. */
export function majorMinor(version: string): string | null {
  const found = /^v?(\d+)\.(\d+)/.exec(typeof version === 'string' ? version.trim() : '');
  return found ? `${found[1]}.${found[2]}` : null;
}

/**
 * Compares the version a server declares with the version of this build.
 * `unknown` is a pass with a log line, not a refusal: see the header.
 */
export function compareServerVersion(declared: string | undefined, clientVersion: string): VersionVerdict {
  const server = typeof declared === 'string' ? declared.trim() : '';
  const client = typeof clientVersion === 'string' ? clientVersion.trim() : '';
  if (!server || !client) return 'unknown';
  const serverPair = majorMinor(server);
  const clientPair = majorMinor(client);
  if (!serverPair || !clientPair) return 'unknown';
  if (serverPair !== clientPair) return 'mismatch';
  return server === client ? 'ok' : 'patch';
}

/**
 * The one Arabic sentence the counter sees when a write is refused, and the line the terminal shows while it is
 * only a warning. It names both numbers and says who can fix it.
 *
 * `kind` is which of the till's documents is being refused. A sale is what the gate was written for, and its sentence
 * is unchanged. A return, a refund or a payment on a customer's account is money the other way, and it is refused by
 * the same gate (loopback.ts): telling that cashier "update so you can sell" would send them to fix the wrong thing
 * when what they are holding is a customer asking for their money back.
 *
 * "مسؤول النظام" is deliberate, not a slip for the product's usual "المدير": whoever can update a shared LAN
 * server is not always the pharmacy owner, and the sentence has to point at the person who can fix it. Do not
 * "correct" it to المدير - the wording is a decision, not a typo.
 */
export function versionMismatchMessage(serverVersion: string | null, clientVersion: string, kind: 'sale' | 'money' = 'sale'): string {
  const client = typeof clientVersion === 'string' && clientVersion.trim() ? clientVersion.trim() : '—';
  const server = typeof serverVersion === 'string' ? serverVersion.trim() : '';
  const sale = kind === 'sale';
  if (!server) {
    return `السيرفر مش معلن إصداره، فمش ممكن نتأكد إنه متوافق مع البرنامج (${client}). حدّث السيرفر أو كلّم مسؤول النظام.`;
  }
  const order = comparePairs(server, client);
  if (order === null) return `البرنامج والسيرفر على إصدارين مختلفين (${server} و${client}). كلّم مسؤول النظام.`;
  if (order > 0) {
    // the server is ahead: this terminal is what moves, and the administrator stays an option because the cashier
    // may not be the one who can update it
    return sale
      ? `السيرفر على إصدار ${server} والبرنامج على إصدار ${client}. حدّث البرنامج عشان تقدر تبيع، أو كلّم مسؤول النظام.`
      : `السيرفر على إصدار ${server} والبرنامج على إصدار ${client}. حدّث البرنامج عشان تقدر تسجّل مرتجع أو دفع، أو كلّم مسؤول النظام.`;
  }
  if (order < 0) {
    // the program is ahead of its server: the terminal is fine, and telling the cashier to update it would send
    // them to do nothing while the shop stays shut
    return sale
      ? `البرنامج على إصدار ${client} والسيرفر على إصدار ${server}. كلّم مسؤول النظام لتحديث السيرفر عشان تقدر تبيع.`
      : `البرنامج على إصدار ${client} والسيرفر على إصدار ${server}. كلّم مسؤول النظام لتحديث السيرفر عشان تقدر تسجّل مرتجع أو دفع.`;
  }
  return `البرنامج والسيرفر على إصدارين مختلفين (${server} و${client}). كلّم مسؤول النظام.`;
}

/**
 * The quiet line a terminal shows when it may keep selling but its build and the server's are not the same release:
 * a patch difference, or a server that declares no version at all.
 *
 * It is not the refusal sentence and must not read like one: nothing is blocked. But it is on the counter and not
 * only in the log, because a log line nobody reads is not a guard - the whole point of the pass is that somebody can
 * see the pair of numbers and act before the next update makes them incompatible. It names both sides so one support
 * call is enough.
 */
export function versionNoteMessage(serverVersion: string | null, clientVersion: string): { ar: string; en: string } {
  const client = typeof clientVersion === 'string' && clientVersion.trim() ? clientVersion.trim() : '—';
  const server = typeof serverVersion === 'string' ? serverVersion.trim() : '';
  if (!server) {
    return {
      ar: `السيرفر مش معلن إصداره، والتيرمنال ${client} — البيع شغال.`,
      en: `The server declares no version; this terminal is ${client}. Selling is allowed.`,
    };
  }
  return {
    ar: `السيرفر ${server}، والتيرمنال ${client} — البيع شغال، الفرق في رقم الـpatch.`,
    en: `Server ${server}, terminal ${client}. Selling is allowed; only the patch number differs.`,
  };
}

/** 1 when `a` is ahead of `b` on major.minor, -1 behind, 0 the same pair, null when either is unreadable. */
function comparePairs(a: string, b: string): number | null {
  const left = majorMinor(a);
  const right = majorMinor(b);
  if (!left || !right) return null;
  const [la, lb] = left.split('.').map(Number);
  const [ra, rb] = right.split('.').map(Number);
  return la - ra || lb - rb;
}

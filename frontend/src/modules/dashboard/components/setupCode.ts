/**
 * The one-time setup code (#1975).
 *
 * A fresh server has no account, so the first-run wizard is reachable by anything on the shop network until the
 * owner finishes it. The server prints a code in its own console and refuses every setup write without it; the wizard
 * asks the owner for that code and sends it in the `X-Setup-Token` header.
 *
 * sessionStorage, not localStorage: the code belongs to this tab's setup session, and it should not survive in the
 * browser of a shop machine after the setup is done (the server has already deleted it by then).
 */
const KEY = 'pharmacore_setup_code';

export function getSetupCode(): string {
  try {
    return sessionStorage.getItem(KEY) ?? '';
  } catch {
    return ''; // private mode or a locked-down browser: the wizard simply asks again
  }
}

export function setSetupCode(value: string): void {
  try {
    sessionStorage.setItem(KEY, value.trim());
  } catch {
    /* nothing to keep */
  }
}

export function setupHeaders(): Record<string, string> {
  const code = getSetupCode();
  return code ? { 'X-Setup-Token': code } : {};
}

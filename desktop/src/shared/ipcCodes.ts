/**
 * The refusals the main process can hand the renderer as a code plus parameters.
 *
 * A failure the operator can act on is not a sentence from the main process: it is a code the panel words in both
 * languages, so an Arabic-only reader is told what is wrong and what to do. The raw English stays in the log.
 * The panel's copy lives in frontend/src/modules/platform/lib/desktopErrors.ts, and its test reads this list, so a
 * code cannot exist on one side and be missing on the other.
 */
export const IPC_ERROR_CODES = [
  'port_range',
  'path_not_absolute',
  'path_has_parent',
  'server_address_invalid',
  'database_address_invalid',
  'update_address_not_https',
  'setup_password_short',
  'setup_username_charset',
  'setup_password_is_username',
] as const;

export type IpcErrorCode = (typeof IPC_ERROR_CODES)[number];
export type IpcErrorParams = Record<string, string | number>;

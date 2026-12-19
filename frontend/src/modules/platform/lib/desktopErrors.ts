/**
 * Desktop control-panel refusals, said in the reader's language: [Arabic, English] per code the Electron main process
 * returns (desktop/src/shared/ipcCodes.ts).
 *
 * The main process is the wrong place for the sentence: it answers a code plus its parameters, the panel picks the
 * wording, and the raw English stays in the log. A code with no line here falls back to the panel's generic message,
 * which is honest about failing but says nothing about the cause - the guard next to this file keeps that from
 * happening quietly.
 */
export const DESKTOP_ERRORS: Record<string, [string, string]> = {
  port_range: [
    'منفذ السيرفر لازم يكون رقم صحيح من 1025 لـ 65535. اختار منفذ فاضي زي 8000.',
    'The server port must be a whole number from 1025 to 65535. Pick a free one such as 8000.',
  ],
  path_not_absolute: [
    'المسار لازم يكون مسار كامل من أول القرص، زي D:\\PharmaCore\\backups.',
    'The path must be a full path from the drive, such as D:\\PharmaCore\\backups.',
  ],
  path_has_parent: [
    'المسار مينفعش يكون فيه .. اختار فولدر مباشر زي D:\\PharmaCore\\backups.',
    'The path must not contain .. Pick a direct folder such as D:\\PharmaCore\\backups.',
  ],
  server_address_invalid: [
    'عنوان سيرفر الشبكة مش صالح. اكتبه زي http://192.168.1.10:8000.',
    'That LAN server address is not valid. Write it like http://192.168.1.10:8000.',
  ],
  database_address_invalid: [
    'عنوان قاعدة البيانات لازم يبدأ بـ sqlite:/// أو postgresql://.',
    'The database address must start with sqlite:/// or postgresql://.',
  ],
  update_address_not_https: [
    'عنوان التحديثات لازم يبدأ بـ https://.',
    'The update address must start with https://.',
  ],
  setup_password_short: [
    'كلمة سر المالك لازم تكون 8 حروف على الأقل.',
    'The owner password must be at least 8 characters.',
  ],
  setup_username_charset: [
    'اسم المستخدم بحروف إنجليزية وأرقام ونقطة وشرطة وشرطة سفلية بس.',
    'The username may use letters, digits, dot, dash and underscore only.',
  ],
  setup_password_is_username: [
    'كلمة السر مينفعش تكون نفس اسم المستخدم.',
    'The password must not be the same as the username.',
  ],
};

/** The sentence for a code, or null when the panel has none (it then says its own generic line). */
export function desktopFailure(code: string | undefined): [string, string] | null {
  if (!code) return null;
  return DESKTOP_ERRORS[code] ?? null;
}

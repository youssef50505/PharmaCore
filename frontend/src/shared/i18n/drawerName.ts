import type { Lang } from '@/shared/i18n/i18n';

/**
 * A drawer's name, as the screen should say it.
 *
 * A branch that never added a drawer of its own gets one the server calls "Main", and that word then appeared inside
 * Arabic sentences ("درج: Main", "هيدخل درج: Main"). The stored name is the pharmacy's own data and is never rewritten:
 * only the one default value the product itself creates is read out in the screen's language. A drawer the pharmacy
 * named anything else - including one it chose to call "Main" in an English shop - keeps exactly what it typed.
 */
const DEFAULT_DRAWER = 'Main';

export function drawerName(name: string | null | undefined, lang: Lang): string {
  if (!name) return name ?? '';
  if (name === DEFAULT_DRAWER) return lang === 'ar' ? 'الدرج الرئيسي' : name;
  return name;
}

/**
 * The words for the three states, in one place, so a screen cannot invent a fourth way of saying "nothing here".
 * Screens pass what there is none of; the sentence is built here.
 */
import type { Lang } from '@/shared/i18n/i18n';

export const noData = (lang: Lang, what: { ar: string; en: string }) =>
  lang === 'ar' ? `لا توجد ${what.ar}` : `No ${what.en}`;

export const noPermission = (lang: Lang, what?: { ar: string; en: string }) =>
  lang === 'ar'
    ? `مالكش صلاحية تشوف ${what ? what.ar : 'الصفحة دي'}.`
    : `You do not have permission to see ${what ? what.en : 'this page'}.`;

export const loadFailed = (lang: Lang, what: { ar: string; en: string }) =>
  lang === 'ar' ? `تعذّر تحميل ${what.ar}` : `Could not load ${what.en}`;

export const retryLabel = (lang: Lang) => (lang === 'ar' ? 'جرّب تاني' : 'Try again');

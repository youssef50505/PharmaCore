/**
 * What the backup screen says when a check or a restore fails.
 *
 * The server answers a refused restore with a stable code (`backup_invalid`, `backup_not_found`, ...) and, under it,
 * the engine's own words - SQLite's integrity report, a `pg_restore` line, a filesystem message. The pharmacist
 * meets these screens on the worst day of the week, so the sentence has to say what happened and what to do next;
 * the raw text is kept on a second line for whoever supports the shop, never as the headline (#1719).
 */

export type BackupAction = 'check' | 'restore' | 'create';

type Copy = { ar: string; en: string };

const UNTOUCHED: Copy = {
  ar: 'قاعدة البيانات الحالية ماتغيرتش.',
  en: 'Your database was not changed.',
};

const COPY: Record<string, (a: BackupAction) => Copy> = {
  backup_not_found: () => ({
    ar: 'النسخة دي مش موجودة في مجلد النسخ. اعمل تحديث للقائمة أو اختار نسخة تانية.',
    en: 'That backup is not in the backup folder any more. Refresh the list or pick another one.',
  }),
  backup_invalid: (a) => ({
    ar: a === 'restore'
      ? 'الملف ده تالف ومش ممكن استرجاعه. جرّب نسخة تانية أو خُد نسخة جديدة من النظام.'
      : 'الملف ده تالف ومش هيفتح. جرّب نسخة تانية أو خُد نسخة جديدة من النظام.',
    en: a === 'restore'
      ? 'This backup file is damaged and cannot be restored. Try another copy or take a fresh backup.'
      : 'This backup file is damaged and will not open. Try another copy or take a fresh backup.',
  }),
  backup_client_too_old: () => ({
    ar: 'النسخة دي مكتوبة بإصدار أحدث من أداة الاسترجاع اللي على السيرفر، فالسيرفر مش قادر يقراها. ده عيب في إعداد السيرفر مش في الملف: ثبّت عميل PostgreSQL بنفس الإصدار أو أحدث، وبعدين جرّب تاني.',
    en: 'This backup was written by a newer PostgreSQL client than the restore tool on this server, so this server cannot read it. The file is fine; the server setup is not. Install a matching (or newer) PostgreSQL client here, then try again.',
  }),
  backup_unrestorable: () => ({
    ar: 'السيرفر مش هيقدر يسترجع النسخة دي لو اتاخدت، فمرفوضة. النسخ القديمة زي ما هي، ولو عايز تاخدها برضه اختار "آخدها برضه" وهتتسجل باسمك في سجل النشاط.',
    en: 'This server could not restore the snapshot it would write, so it was refused. Your existing backups are untouched; if you still want it, confirm "take it anyway" and the override is recorded under your name in the audit trail.',
  }),
  backup_engine_mismatch: () => ({
    ar: 'النسخة دي متاخدة من نوع قاعدة بيانات مختلف عن اللي السيرفر شغال عليه. استرجعها على سيرفر من نفس النوع.',
    en: 'That backup came from a different database engine than this server runs. Restore it on a server of the same kind.',
  }),
  pg_restore_missing: () => ({
    ar: 'السيرفر ده مش متسطّب عليه أداة الاسترجاع (pg_restore). اطلب من الدعم يظبطها وبعدين جرّب تاني.',
    en: 'This server does not have the restore tool (pg_restore) installed. Ask support to install it, then try again.',
  }),
  backup_failed: (a) => ({
    ar: a === 'restore'
      ? 'الاسترجاع وقف قبل ما يخلص. راجع قائمة النسخ الأول - فيه نسخة أمان محفوظة - وبعدين جرّب تاني.'
      : 'الفحص وقف قبل ما يخلص. جرّب تاني، ولو اتكرر جرّب نسخة تانية.',
    en: a === 'restore'
      ? 'The restore stopped before it finished. Check the backup list first - a safety copy is kept - then try again.'
      : 'The check stopped before it finished. Try again, and if it repeats try another copy.',
  }),
};

/** The sentence a person reads, with the engine's own line under it (trimmed to one line) when there is one. */
export function backupFailureText(err: unknown, lang: string, action: BackupAction): string {
  const ar = lang === 'ar';
  const e = err as { message?: unknown; code?: unknown } | null;
  const code = typeof e?.code === 'string' ? e.code : '';
  // one line, so a toast never grows to the height of a stack trace, but every line of the engine's report survives
  const raw = String(e?.message ?? '')
    .split('\n')
    .map((l) => l.trim())
    .filter(Boolean)
    .join(' | ');

  const known = code ? COPY[code]?.(action) : undefined;
  let sentence = known
    ? (ar ? known.ar : known.en)
    : (ar
      ? 'مقدرناش نكمّل العملية. جرّب تاني، ولو اتكرر ابعت التفاصيل دي للدعم.'
      : 'The action could not be completed. Try again, and if it repeats send these details to support.');

  // A restore that is refused before it starts leaves the live database alone; say it, because that is what the
  // person fears. `backup_failed` is the one code that can mean the copy was already being swapped in, so it never
  // carries that promise.
  const refusedBeforeTouching = ['backup_not_found', 'backup_invalid', 'backup_engine_mismatch', 'pg_restore_missing',
    'backup_client_too_old'];
  if (action === 'restore' && refusedBeforeTouching.includes(code)) sentence += ' ' + (ar ? UNTOUCHED.ar : UNTOUCHED.en);

  // The engine's own words: a second line, only when they add something the sentence does not already say.
  const detail = raw && !sentence.includes(raw) ? raw.slice(0, 160) : '';
  return detail ? `${sentence}\n${detail}` : sentence;
}

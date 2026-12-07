import { DesktopEngineFailure, EngineFailureKind } from '../shared/types';

/**
 * Turns "the engine did not start" into something a pharmacist can act on.
 * The input is what the desktop shell knows: our own message, the exit code, and the last lines the engine wrote.
 * The schema guard refusing to start (`SchemaOutOfDate`, see backend/app/core/schema_guard.py) shows up only as a
 * traceback in that output, so it is recognised from the text.
 */

/** Keeps the last `maxChars` characters of a process's output. */
export class TailBuffer {
  private text = '';

  constructor(private readonly maxChars = 16_000) {}

  push(chunk: Buffer | string): void {
    this.text += typeof chunk === 'string' ? chunk : chunk.toString('utf-8');
    if (this.text.length > this.maxChars * 2) this.text = this.text.slice(-this.maxChars);
  }

  clear(): void {
    this.text = '';
  }

  /** The last `lines` lines, newest last. */
  tail(lines = 40): string {
    const all = this.text.split(/\r?\n/);
    return all.slice(-lines).join('\n').trim();
  }
}

export interface FailureInput {
  /** The shell's own error message. */
  message: string;
  /** Output of the engine or the upgrade step. */
  logTail: string;
  phase: 'upgrade' | 'start' | 'running';
  exitCode?: number | null;
  backupDir: string;
  logFile: string;
  /** Set when the shell itself found the port taken, before starting anything. */
  portInUse?: boolean;
  /** Set when the shell found a packaged install with no frozen engine in it, before spawning anything. */
  installIncomplete?: boolean;
}

/** `0017_xyz` -> 17. Revisions are numbered, so a bigger number is a newer database. */
export function revisionNumber(revision: string): number | null {
  const m = /^(\d{1,6})/.exec(revision.trim());
  return m ? Number(m[1]) : null;
}

/** Reads the two revisions out of the schema guard's message and says whether the database is the newer one. */
export function databaseIsNewerThanApp(text: string): boolean {
  const m = /database revision\s+(\S+)\s+differs from the newest one,\s+(\S+?)[\s)]/i.exec(text);
  if (!m) return false;
  const have = revisionNumber(m[1]);
  const want = revisionNumber(m[2]);
  return have !== null && want !== null && have > want;
}

export function classifyFailureKind(input: FailureInput): EngineFailureKind {
  const text = `${input.logTail}\n${input.message}`;
  // Before anything the output might say: a packaged install that has no engine cannot be fixed by an interpreter,
  // and it is the one cause where "run the installer again" is the wrong advice.
  if (input.installIncomplete) return 'install_incomplete';
  if (input.portInUse || /address already in use|errno 98|errno 10048|only one usage of each socket|already in use by another program/i.test(text)) {
    return 'port_in_use';
  }
  if (/can't locate revision|can not locate revision|no such revision/i.test(text) || databaseIsNewerThanApp(text)) {
    return 'database_newer';
  }
  if (/SchemaOutOfDate|database schema is older than this version/i.test(text)) return 'schema_out_of_date';
  // safe_upgrade exits 1 both when the backup failed and when a migration stopped, and only the second one
  // leaves a backup behind. Telling them apart here is what keeps the screen's promise of a backup true.
  if (/STOP: the backup failed|the backup failed \(/i.test(text)) return 'backup_failed';
  if (input.phase === 'upgrade') return 'upgrade_blocked';
  if (/refusing to start|CONFIG ERROR/i.test(text)) return 'config_refused';
  if (/ENOENT|no such file or directory.*(python|pharmacore-engine)|failed to spawn|is not recognized|python was not found/i.test(text) && /spawn|python|engine/i.test(text)) {
    return 'engine_missing';
  }
  if (
    /unable to open database file|disk i\/o error|database is locked|database disk image is malformed|could not connect to server|connection refused|password authentication failed|OperationalError|database ".*" does not exist|no space left|disk is full/i.test(
      text
    )
  ) {
    return 'database_unreachable';
  }
  if (input.phase === 'running' || /exited unexpectedly|exceeded max automatic restarts|backend exited/i.test(text)) return 'crashed';
  return 'unknown';
}

interface Copy {
  title: { ar: string; en: string };
  summary: { ar: string; en: string };
  steps: { ar: string[]; en: string[] };
  canRunUpgrade: boolean;
  dataUntouched: boolean;
}

const COPY: Record<EngineFailureKind, Copy> = {
  schema_out_of_date: {
    title: { ar: 'قاعدة البيانات تحتاج ترقية', en: 'The database needs an upgrade' },
    summary: {
      ar: 'قاعدة البيانات أقدم من هذا الإصدار من البرنامج، فلم يبدأ المحرك حتى لا تتأثر بياناتك. لم يتغير أي شيء.',
      en: 'The database is older than this version of PharmaCore, so the engine did not start. Nothing was changed.',
    },
    steps: {
      ar: ['اضغط «ترقية آمنة». يأخذ البرنامج نسخة احتياطية أولاً ثم يحدّث القاعدة.', 'بعد النجاح يبدأ البرنامج تلقائياً.', 'إذا فشلت الترقية، افتح مجلد النسخ الاحتياطي وتواصل مع الدعم الفني.'],
      en: ['Press "Safe upgrade". PharmaCore takes a backup first, then updates the database.', 'When it finishes, the program starts by itself.', 'If the upgrade fails, open the backups folder and contact support.'],
    },
    canRunUpgrade: true,
    dataUntouched: true,
  },
  database_newer: {
    title: { ar: 'قاعدة البيانات أحدث من هذا الإصدار', en: 'The database is newer than this version' },
    summary: {
      ar: 'قاعدة البيانات حُدّثت بواسطة إصدار أحدث من البرنامج. تشغيل إصدار أقدم عليها قد يتلف البيانات، لذلك لم يبدأ المحرك.',
      en: 'The database was updated by a newer version of PharmaCore. Running an older version on it could damage the data, so the engine did not start.',
    },
    steps: {
      ar: ['ثبّت أحدث إصدار من PharmaCore على هذا الجهاز.', 'لا تحذف ملف قاعدة البيانات ولا تستبدله بنسخة قديمة إلا بعد استشارة الدعم.', 'مجلد النسخ الاحتياطي آمن ويمكن فتحه من الزر أدناه.'],
      en: ['Install the newest PharmaCore on this PC.', 'Do not delete the database file or replace it with an old copy without asking support.', 'The backups folder is safe and can be opened with the button below.'],
    },
    canRunUpgrade: false,
    dataUntouched: true,
  },
  upgrade_blocked: {
    title: { ar: 'لم تكتمل ترقية قاعدة البيانات', en: 'The database upgrade did not finish' },
    summary: {
      ar: 'توقفت الترقية قبل أن تكتمل، فلم يبدأ المحرك حفاظاً على بياناتك. لم تُحذف أي بيانات وتوجد نسخة احتياطية.',
      en: 'The upgrade stopped before it finished, so the engine was not started to protect your data. Nothing was deleted and a backup exists.',
    },
    steps: {
      ar: ['اضغط «ترقية آمنة» لإعادة المحاولة.', 'إذا تكرر الخطأ، افتح السجلات وأرسل التفاصيل التقنية للدعم.', 'النسخة الاحتياطية الأخيرة في مجلد النسخ الاحتياطي.'],
      en: ['Press "Safe upgrade" to try again.', 'If it happens again, open the logs and send the technical details to support.', 'The latest backup is in the backups folder.'],
    },
    canRunUpgrade: true,
    dataUntouched: true,
  },
  backup_failed: {
    title: { ar: 'لم تُؤخذ نسخة احتياطية، فلم تبدأ الترقية', en: 'No backup was taken, so the upgrade did not start' },
    summary: {
      ar: 'لم يستطع البرنامج كتابة نسخة احتياطية، فتوقف قبل أن يلمس قاعدة البيانات. لم يتغير أي شيء، ولا توجد نسخة احتياطية جديدة.',
      en: 'PharmaCore could not write a backup, so it stopped before touching the database. Nothing was changed and no new backup was taken.',
    },
    steps: {
      ar: ['فرّغ مساحة على الجهاز، أو اختر مجلد نسخ احتياطي آخر من الإعدادات.', 'ثم اضغط «ترقية آمنة» مرة أخرى.', 'ملف قاعدة البيانات سليم ولم يُحذف؛ لا تحذفه.'],
      en: ['Free some space on this PC, or choose another backup folder in Settings.', 'Then press "Safe upgrade" again.', 'The database file itself is untouched and still there; do not delete it.'],
    },
    canRunUpgrade: true,
    dataUntouched: true,
  },
  port_in_use: {
    title: { ar: 'المنفذ مشغول ببرنامج آخر', en: 'The port is used by another program' },
    summary: {
      ar: 'برنامج آخر أو نسخة قديمة من PharmaCore تستخدم المنفذ الذي يحتاجه المحرك.',
      en: 'Another program, or an older PharmaCore engine, is using the port the engine needs.',
    },
    steps: {
      ar: ['أغلق أي نسخة أخرى من PharmaCore ثم اضغط «إعادة المحاولة».', 'إذا لم تنجح، أعد تشغيل الجهاز.', 'أو غيّر منفذ المحرك من الإعدادات.'],
      en: ['Close any other PharmaCore window, then press "Try again".', 'If that does not help, restart the PC.', 'Or change the engine port in Settings.'],
    },
    canRunUpgrade: false,
    dataUntouched: true,
  },
  database_unreachable: {
    title: { ar: 'تعذر فتح قاعدة البيانات', en: 'The database could not be opened' },
    summary: {
      ar: 'لم يتمكن المحرك من الوصول إلى قاعدة البيانات. قد يكون القرص ممتلئاً أو الملف مقفولاً أو خادم PostgreSQL غير متاح.',
      en: 'The engine could not reach the database. The disk may be full, the file may be locked, or the PostgreSQL server may be down.',
    },
    steps: {
      ar: ['تأكد من وجود مساحة فارغة على القرص.', 'أغلق أي برنامج يفتح ملف قاعدة البيانات، ثم اضغط «إعادة المحاولة».', 'إذا كنت تستخدم PostgreSQL فتأكد أن الخادم يعمل.', 'لا تحذف ملف قاعدة البيانات. إذا استمرت المشكلة تواصل مع الدعم.'],
      en: ['Make sure the disk has free space.', 'Close any program that has the database file open, then press "Try again".', 'With PostgreSQL, check that the server is running.', 'Do not delete the database file. If it keeps failing, contact support.'],
    },
    canRunUpgrade: false,
    dataUntouched: true,
  },
  config_refused: {
    title: { ar: 'إعدادات التشغيل مرفوضة', en: 'The engine refused its settings' },
    summary: {
      ar: 'رفض المحرك البدء بسبب إعداد غير آمن أو ناقص. لم تتغير أي بيانات.',
      en: 'The engine refused to start because a setting is unsafe or missing. No data was changed.',
    },
    steps: {
      ar: ['افتح السجلات واقرأ سطر «CONFIG ERROR».', 'صحّح الإعداد المذكور ثم اضغط «إعادة المحاولة».'],
      en: ['Open the logs and read the "CONFIG ERROR" line.', 'Fix the setting it names, then press "Try again".'],
    },
    canRunUpgrade: false,
    dataUntouched: true,
  },
  install_incomplete: {
    title: { ar: 'التثبيت غير مكتمل', en: 'This installation is incomplete' },
    summary: {
      ar: 'البرنامج مثبّت على هذا الجهاز بدون محركه، فلم يبدأ. هذا ليس عطلاً في بياناتك: لم تُفتح قاعدة البيانات ولم يتغير شيء.',
      en: 'PharmaCore is installed on this PC without its engine, so it did not start. This is not a fault in your data: the database was not opened and nothing was changed.',
    },
    steps: {
      ar: [
        'احذف ملف التثبيت القديم ونزّل مثبّت PharmaCore مرة أخرى، ثم ثبّته فوق هذا التثبيت. بياناتك ونسخك الاحتياطية تُحفظ.',
        'إذا تكرر الأمر مع مثبّت جديد، فبرنامج الحماية منع ملف المحرك أثناء التثبيت: اسمح بمجلد البرنامج ثم أعد التثبيت.',
        'لا تحذف مجلد البيانات ولا قاعدة البيانات؛ لا علاقة لهما بهذه المشكلة.',
      ],
      en: [
        'Delete the installer file you have, download the PharmaCore installer again, and install it over this copy. Your data and backups are kept.',
        'If it happens again with a fresh installer, antivirus blocked the engine file during the install: allow the PharmaCore folder and install again.',
        'Do not delete the data folder or the database; they have nothing to do with this.',
      ],
    },
    canRunUpgrade: false,
    dataUntouched: true,
  },
  engine_missing: {
    title: { ar: 'ملفات المحرك غير موجودة', en: 'The engine files are missing' },
    summary: {
      ar: 'لم يجد البرنامج ملفات المحرك. قد يكون برنامج الحماية حذفها أو أن التثبيت لم يكتمل.',
      en: 'PharmaCore could not find the engine files. Antivirus may have removed them, or the install did not finish.',
    },
    steps: {
      ar: ['أعد تثبيت PharmaCore بنفس المثبّت. بياناتك لن تُحذف.', 'أضف مجلد البرنامج إلى المستثنيات في برنامج الحماية.'],
      en: ['Run the PharmaCore installer again. Your data is kept.', 'Add the PharmaCore folder to your antivirus exclusions.'],
    },
    canRunUpgrade: false,
    dataUntouched: true,
  },
  crashed: {
    title: { ar: 'توقف المحرك بشكل متكرر', en: 'The engine keeps stopping' },
    summary: {
      ar: 'توقف المحرك عدة مرات بعد التشغيل وأوقف البرنامج المحاولات التلقائية.',
      en: 'The engine stopped several times after starting, so the automatic restarts were stopped.',
    },
    steps: {
      ar: ['اضغط «إعادة المحاولة».', 'إذا تكرر ذلك، افتح السجلات وأرسل التفاصيل التقنية للدعم.', 'بياناتك محفوظة في قاعدة البيانات وفي النسخ الاحتياطية.'],
      en: ['Press "Try again".', 'If it repeats, open the logs and send the technical details to support.', 'Your data is in the database and in the backups.'],
    },
    canRunUpgrade: false,
    dataUntouched: false,
  },
  unknown: {
    title: { ar: 'تعذر تشغيل المحرك', en: 'The engine could not start' },
    summary: {
      ar: 'فشل تشغيل المحرك لسبب غير معروف. التفاصيل التقنية أدناه.',
      en: 'The engine failed to start for a reason PharmaCore does not recognise. The technical details are below.',
    },
    steps: {
      ar: ['اضغط «إعادة المحاولة».', 'إذا استمر الخطأ، افتح السجلات وأرسل التفاصيل التقنية للدعم.'],
      en: ['Press "Try again".', 'If the error stays, open the logs and send the technical details to support.'],
    },
    canRunUpgrade: false,
    dataUntouched: false,
  },
};

export function buildEngineFailure(input: FailureInput): DesktopEngineFailure {
  const kind = classifyFailureKind(input);
  const copy = COPY[kind];
  const technical = [input.message.trim(), input.exitCode !== undefined && input.exitCode !== null ? `exit code: ${input.exitCode}` : '', input.logTail.trim()]
    .filter(Boolean)
    .join('\n\n')
    .slice(-6000);
  return {
    kind,
    title: copy.title,
    summary: copy.summary,
    steps: copy.steps,
    technical,
    canRunUpgrade: copy.canRunUpgrade,
    dataUntouched: copy.dataUntouched,
    backupDir: input.backupDir,
    logFile: input.logFile,
  };
}

# مرجع متغيرات البيئة (Environment variables)

المتغيرات اللي بتغيّر سلوك السيرفر أو تطبيق الديسكتوب في التشغيل، بقيمها الافتراضية. القاعدة: سيب المتغير غير معرّف خالص بدل ما تحطه فاضي — القيمة الفاضية مش زي عدم التعريف. (فيه كمان متغيرات داخلية للاختبارات وأدوات الديسكتوب مش كلها هنا؛ القائمة الكاملة بأمر `grep -rn "PHARMACORE_" backend/app desktop/src`.)

| المتغير | الافتراضي | المعنى |
|---|---|---|
| `DATABASE_URL` | SQLite في `backend/data/pharmacore.db` | رابط قاعدة البيانات. للإنتاج: `postgresql://user:password@host:5432/pharmacore`. |
| `PHARMACORE_DATA_DIR` | `backend/data` | مسار حفظ قاعدة البيانات وملف `.secret_key` (يستخدمه تطبيق الديسكتوب للحفظ داخل `userData`). |
| `PHARMACORE_BACKUP_DIR` | `backend/backups` | مسار حفظ النسخ الاحتياطية (يستخدمه تطبيق الديسكتوب للحفظ خارج مجلد التثبيت). |
| `PHARMACORE_SQLITE_SYNCHRONOUS` | `FULL` | مستوى الـ fsync في SQLite (وضع WAL). `FULL` يعني أي بيعة اتأكدت ما بتضيعش لو الكهرباء قطعت. `NORMAL` أسرع بس ممكن يضيع آخر كام عملية عند قطع الكهرباء. استخدمه بس لو القرص بطيء جدا. |
| `PHARMACORE_DEMO_DATA` | `0` | الافتراضي `0`: فرع واحد وحساب مالك بس بدون بيانات تجريبية. حطها `1` للتجربة بس. |
| `PHARMACORE_ADMIN_PASSWORD` | فاضي | كلمة سر حساب المالك `admin` عند أول تشغيل (تهيئة headless). لو سبتها فاضية: مفيش حساب بيتعمل خالص، والقاعدة تفضل فاضية لحد ما تفتح التطبيق وتكمّل معالج الإعداد الأول (`GET /api/setup/state` ثم `POST /api/setup/bootstrap`). مفيش كلمة سر عشوائية بتتطبع في اللوج. |
| `PHARMACORE_SECRET_KEY` | مفتاح تطوير ثابت | مفتاح توقيع الجلسات (JWT). **لازم** قيمة عشوائية طويلة في الإنتاج: `python -c "import secrets;print(secrets.token_urlsafe(48))"`. تغييره بيلغي كل الجلسات المفتوحة. |
| `PHARMACORE_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | origins المتصفح المسموح لها تنادي الـ API، مفصولة بفواصل. مع HTTPS: `https://pharmacy.example.com`. |
| `PHARMACORE_LOG_FORMAT` | `text` | `json` = سطر JSON واحد لكل رسالة في اللوج (ts, level, logger, message, request_id, exception) عشان Loki أو Datadog أو CloudWatch. `PHARMACORE_LOG_LEVEL` بيتحكم في المستوى زي الأول. |
| `PHARMACORE_STRICT_CONFIG` | `0` | `1` = السيرفر يرفض يشتغل لو الإعداد مش آمن (سر ضعيف، ديمو شغال، كلمة سر مالك ضعيفة، لوج DEBUG). طبّق `docs/production-checklist.md` الأول وبعدين فعّلها. |
| `PHARMACORE_API_DOCS` | تلقائي | صفحات `/docs` و`/redoc` و`/openapi.json` (قايمة بكل الـ endpoints). `1` تشغّلها، `0` توقفها. لو مش متحدد: شغالة في التطوير ومقفولة لما `PHARMACORE_STRICT_CONFIG=1` (الإنتاج). |
| `PHARMACORE_BACKUP_KEY` | فاضي (بدون تشفير) | لو متعيّن: النسخ الاحتياطية بتتشفّر، والاسترجاع مستحيل بدونها. خزّنها في مكان آمن خارج السيرفر. |
| `PHARMACORE_DB_CONNECT_TIMEOUT` / `_POOL_TIMEOUT` / `_POOL_RECYCLE` / `_POOL_SIZE` / `_MAX_OVERFLOW` | `10` / `30` / `1800` / `10` / `20` | PostgreSQL فقط. ثواني الاتصال، ثواني الانتظار على الـ pool، عمر الاتصال، حجم الـ pool، والزيادة المسموحة. الأسماء الكاملة: `PHARMACORE_DB_CONNECT_TIMEOUT` وهكذا. شوف [resilience-review.md](reviews/resilience-review.md).
| `PHARMACORE_DB_STARTUP_WAIT_SECONDS` | `60` | قد إيه السيرفر يستنى قاعدة البيانات عند الإقلاع قبل ما يعتبر إنها واقعة ويعلن outage. |
| `PHARMACORE_HOUSEKEEPING_SECONDS` | `3600` | كل قد إيه بتشتغل أعمال التنظيف الدوري (مسح صفوف throttle القديمة وغيرها). `0` يقفلها. |
| `PHARMACORE_DIAGNOSTICS_INBOX_DIR` | فاضي (مقفول) | مجلد استقبال حزم التشخيص اللي العملاء يرفعوها. لما يتظبط، الاستقبال للأدمن بس (توكن أدمن، 401/403 لغيره) وبحد أقصى ١٠٠ ملف / ١٠٠ ميجا وبيشيل الأقدم الأول (شوف [diagnostics-bundle](operations/diagnostics-bundle.md)). |
| `PHARMACORE_ETA_ENV` / `PHARMACORE_ETA_INTERVAL_SECONDS` / `PHARMACORE_ETA_CLIENT_ID` / `_CLIENT_SECRET` / `_PRESHARED_KEY` / `_SIGNER_COMMAND` | `preprod` / `60` / فاضي | الفاتورة الإلكترونية ETA: البيئة، كل قد إيه الـ worker يبعت، وبيانات الاعتماد اللي المالك بيجيبها. التفاصيل في [eta-ereceipt](compliance/eta-ereceipt.md). |
| `PHARMACORE_LICENSE_MACHINE_ID_OVERRIDE` | بصمة الجهاز | تجاوز بصمة الجهاز اللي الترخيص بيتقفل عليها (جهاز بديل أو اختبار). شوف [licensing](licensing.md). |
| `PHARMACORE_TZ` | `Africa/Cairo` | منطقة التوقيت اللي بتتخزن بيها كل الأوقات وبتتحسب بيها حدود اليوم (شيفتات، إقفال يومي، تقارير). اسم IANA. شوف [timezone.md](architecture/timezone.md). |
| `PHARMACORE_LOG_LEVEL` | `INFO` | مستوى اللوج: `DEBUG` أو `INFO` أو `WARNING` أو `ERROR`. |
| `PHARMACORE_SESSION_SWEEP_SECONDS` | `60` | كل قد إيه (بالثواني) يتقفل السيشن الخامل على الأجهزة المشتركة. |
| `PHARMACORE_SLOW_MS` | `2000` | أي طلب بياخد أكتر من الرقم ده (مللي ثانية) بيتسجل في اللوج كتحذير، ومعاه `request_id` والمسار. شوف `docs/performance-review.md`. |
| `PHARMACORE_EXPORT_BURST` / `PHARMACORE_EXPORT_WINDOW_SEC` | `10` / `60` | حارس التصدير: أقصى عدد تصديرات يبدأها مستخدم واحد في النافذة الزمنية، وطول النافذة بالثواني. الزيادة بترجع 429 مع `Retry-After`، ولو فيه تصدير شغال لنفس المستخدم بترجع 409. |
| `PHARMACORE_SENTRY_DSN` | فاضي (مقفول) | تقارير الأخطاء لـ Sentry، للباك إند ولتطبيق الديسكتوب (نفس المتغير للاتنين). لو فاضي: مفيش أي حاجة بتتبعت، والمكتبة نفسها مش بتتحمّل. شوف [monitoring-sentry.md](monitoring-sentry.md). |
| `PHARMACORE_SENTRY_ENVIRONMENT` | `production` | لافتة بتظهر جنب كل تقرير خطأ (مثلاً `pilot` أو اسم الصيدلية). مالهاش تأثير لو `PHARMACORE_SENTRY_DSN` مش متعيّن. |
| `PHARMACORE_LICENSE_MODE` / `_GRACE_DAYS` / `_FILE` / `_PUBLIC_KEY` | `off` / `14` / `<data dir>/pharmacore.license` / مفتاح البناء | الترخيص الـ offline. `enforce` يفعّله، وبعد الانتهاء + أيام السماح البرنامج للقراءة فقط. شوف [licensing.md](licensing.md). |

## متغيرات تطبيق الديسكتوب (Electron)

| المتغير | الافتراضي | المعنى |
|---|---|---|
| `PHARMACORE_UPDATE_FEED_URL` | `https://github.com/youssef50505/PharmaCore/releases/latest/download` | مصدر التحديث اللي التطبيق بيسأل عليه لو مفيش رابط محفوظ في إعداد الجهاز (`desktop/src/updater/autoUpdater.ts`). |
| `PHARMACORE_PRINTER_NAME` | الطابعة الافتراضية في ويندوز | اسم الطابعة المستخدمة في الطبع الصامت (80mm/58mm). |
| `PHARMACORE_SKIP_SETUP_WIZARD` / `PHARMACORE_FORCE_SETUP_WIZARD` | غير متعيّن | `1` يتخطى معالج الإعداد الأول / `1` يفرضه حتى لو الجهاز متظبط. |
| `PHARMACORE_SELFHEAL_RELOAD` | `1` (شغال) | `0` يقفل إعادة تحميل النافذة الذاتية لما تسيب جهاز غير مستخدم. |
| `PHARMACORE_MEMTRACE` / `PHARMACORE_MEMTRACE_SECONDS` | غير متعيّن / `300` | تتبع ذاكرة اختياري لصيد التسريبات: مسار ملف اللقطات وكل قد إيه. |

## متغيرات خاصة بـ docker-compose (مش بيقراها الباك إند)

| المتغير | الافتراضي | المعنى |
|---|---|---|
| `POSTGRES_PASSWORD` | مطلوب | كلمة سر قاعدة PostgreSQL. حروف وأرقام بس، لأنها بتدخل في رابط الاتصال. |
| `WEB_PORT` | `8080` | بورت الواجهة على الجهاز. |
| `DOMAIN` | — | الدومين لبروفايل HTTPS (Caddy). |
| `WEB_CONCURRENCY` | `1` | عدد workers للـ API. زوّدها بس مع PostgreSQL، وخليها 1 مع SQLite. |

## للاختبارات بس (مش للإنتاج)

| المتغير | المعنى |
|---|---|
| `PHARMACORE_TEST_PG` | رابط PostgreSQL scratch لتفعيل اختبارات الدخان (`tests/test_smoke_postgres.py`، `tests/test_backup_postgres.py`). شوف docs/TESTING.md. |
| `E2E_DATABASE_URL` | قاعدة بيانات اختبارات Playwright. |

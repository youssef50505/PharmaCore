# النشر بـ Docker (PostgreSQL + HTTPS)

الهدف: تشغيل PharmaCore على سيرفر أو جهاز في الصيدلية بأمر واحد، بقاعدة PostgreSQL مش SQLite.

> **حالة التحقق:** الـ API اتجرب فعلا على PostgreSQL 14 (تسجيل دخول، مبيعات، مرتجع، شفت، مصروفات، مالية)، وشغل النماذج والترحيلات والاستعلامات اتأكد محليا على PostgreSQL 16 (نفس إصدار صورة الـ compose). السويت الكامل على 16 بيتشغل في job `postgres-smoke` في الـ CI. ملفات Docker بتتبني في كل تشغيل CI (job `compose-smoke` في `ci.yml`): بيبني الـ stack بتاع `docker-compose.yml` ويشغّل `deploy/smoke.sh` عليه. الـ job ده بقى شرط إجباري في حماية الفرع، وبيبوت بـ `PHARMACORE_STRICT_CONFIG=1` (نفس الجارد اللي الإنتاج بيشتغل بيه)، وبروفايل HTTPS (Caddy) مش جزء من الاختبار ده. جرّب الـ stack على جهاز فيه Docker قبل أول عميل.

## الخطوات

```bash
git clone https://github.com/youssef50505/PharmaCore.git && cd PharmaCore
cp .env.example .env
```

افتح `.env` وفعّل وعبّي على الأقل:

```
POSTGRES_PASSWORD=كلمة-سر-قوية-بدون-رموز-خاصة   # حروف وأرقام بس لأنها بتدخل في رابط الاتصال
PHARMACORE_SECRET_KEY=نص-عشوائي-طويل            # python -c "import secrets;print(secrets.token_urlsafe(48))"
PHARMACORE_ADMIN_PASSWORD=كلمة-سر-المالك
```

```bash
docker compose up -d --build        # http://localhost:8080
docker compose logs api | head -30  # لو سبت PHARMACORE_ADMIN_PASSWORD فاضي، اللوج بيقول افتح التطبيق لتكمّل معالج الإعداد الأول (مفيش كلمة سر بتتطبع)
./deploy/smoke.sh http://localhost:8080   # تحقق سريع: health + واجهة + دخول admin — لازم يطبع SMOKE-OK
# آخر خطوة في السكربت هي يوم كتابة (deploy/write_day.py): فتح درج، استلام مخزون، بيع، مرتجع، تقفيل درج وتصدير
# التقفيل. ده بيكتب بيانات حقيقية في القاعدة، فعلى صيدلية شغالة شغّله بـ SMOKE_WRITE_DAY=0
# وبعدها كمّل docs/operations/first-run-checklist.md قبل أول يوم شغل
```

الافتراضي `PHARMACORE_DEMO_DATA=0`: من غير بيانات تجريبية. لو ظبطت `PHARMACORE_ADMIN_PASSWORD`، أول تشغيل بيعمل فرع واحد وحساب مالك `admin` بالكلمة دي (تهيئة headless). لو سبتها فاضية، القاعدة بتفضل فاضية وأول ما تفتح التطبيق بيمشي معالج الإعداد الأول: اسم الصيدلية والفرع، حساب المالك، العملة والضريبة وساعات العمل (`/api/setup/bootstrap`، مرة واحدة وبعدها 409). للتجربة حط `PHARMACORE_DEMO_DATA=1`.

## HTTPS

1. وجّه دومين (سجل A) للسيرفر وافتح البورتات 80 و443.
2. في `.env`: `DOMAIN=pharmacy.example.com` و `PHARMACORE_CORS_ORIGINS=https://pharmacy.example.com`.
3. `docker compose --profile https up -d --build`. Caddy بيجيب شهادة Let's Encrypt لوحده ويجددها، وبيبعت `Strict-Transport-Security: max-age=31536000` من `deploy/Caddyfile` (من غير `includeSubDomains`؛ زوّدها لما كل الـ subdomains تبقى HTTPS). `Content-Security-Policy` لسه خطوة يدوية على الـ proxy، نقطة بداية في `docs/operations/first-run-checklist.md`.

عنوان الـ IP اللي بيتسجل في سجل التدقيق وبيتحسب عليه حد محاولات الـ PIN مش ممكن يتزوّر من هيدر. التفاصيل ولو حطيت Cloudflare أو load balancer قدام: docs/security/client-ip.md.

## البيانات والنسخ الاحتياطي

- قاعدة البيانات في volume اسمه `pgdata`، والنسخ في `backups`، وبيانات التطبيق (مفتاح التوقيع المحلي وغيره) في `appdata`. ما تمسحش الـ volumes.
- زرار «نسخ احتياطي» جوه التطبيق بيشتغل على الاتنين: SQLite (نسخة من الملف) وPostgreSQL (`pg_dump` بصيغة custom — متغطى باختبار `tests/test_backup_postgres.py` واختبار الدخان `tests/test_smoke_postgres.py`). صورة الـ API فيها `postgresql-client-16` من مستودع PostgreSQL الرسمي (لازم نفس رقم إصدار صورة قاعدة البيانات `postgres:16`، واختبار `tests/test_deploy_files.py` بيراقب ده). لو غيّرت إصدار قاعدة البيانات غيّر `ARG PG_MAJOR` في `backend/Dockerfile` معاه.
- وبرضه خد نسخة خارجية دورية من القاعدة نفسها:

```bash
docker compose exec -T db pg_dump -U pharmacore -Fc pharmacore > backup_$(date +%F).dump
# استرجاع
docker compose exec -T db pg_restore -U pharmacore -d pharmacore --clean --if-exists < backup_2026-11-27.dump
```

جدولها يوميا بـ cron على السيرفر، وانسخ الملف خارج السيرفر.

## تحديث نسخة جديدة

```bash
git pull
docker compose stop api                                                  # الترقية بتقفل جداول المبيعات لحظتها
docker compose run --rm api python -m app.modules.platform.safe_upgrade   # نسخة احتياطية أولا ثم ترحيلات Alembic
docker compose up -d --build
```

تعديلات الجداول بقت بـ Alembic (`backend/migrations`، شوف docs/migrations.md). أمر `safe_upgrade` بياخد نسخة احتياطية قبل أي ترحيل، وبيقف من غير ما يغير حاجة لو الترحيل فشل، وقاعدة قديمة من قبل Alembic بتتعلّم baseline الأول. شغّله قبل `up` في كل تحديث (الاختبار `tests/test_safe_upgrade.py`). الـ API **مش** بيشغّل migrations لوحده عند الإقلاع.

**الـapi لازم يكون واقف:** الترقية بتغيّر أعمدة فلوس في `sales` و`sale_items` بـ`ALTER TABLE` (قفل `ACCESS EXCLUSIVE`). لو التطبيق لسه بيبيع، الترحيل بيتعلق ويعمل deadlock ويتفشل (اتجرب على داتابيز 200 ألف فاتورة). المدة المتوقعة: **~73 ثانية** لأطول خطوة، **~84 ثانية** للترقية كاملة من إصدار قديم على داتابيز 285MB، وأقل من ثانيتين على داتابيز صغيرة. `safe_upgrade` بقى بيحط `lock_timeout` ويعيد المحاولة، ولو الصيدلية فضلت شغالة بيقول للمالك إن الترقية محتاجة التطبيق يقف دقيقتين. الجدول الكامل في docs/migrations.md.

**الرجوع بعد ترقية = استرجاع النسخة الاحتياطية، مش `alembic downgrade`** (27 ترحيل بيشيلوا أعمدة، و0085 بيرفض الرجوع لو فيه دواء معفى من الضريبة). التفاصيل والأسباب في docs/migrations.md.

## ملاحظات

- الـ API بيشتغل worker واحد افتراضيا (`WEB_CONCURRENCY=1`). زوّدها بس مع PostgreSQL.
- الـ healthcheck: `GET /api/health` بيرجع 200 لو قاعدة البيانات شغالة و503 لو لا.


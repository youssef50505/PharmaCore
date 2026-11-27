# جاهزية الإنتاج (Production readiness)

الهدف: نوصل لنسخة نقدر نبيعها لصيدلية حقيقية في مصر ونتنافس بيها. الملف ده قايمة مرتبة بالأولوية. **P0** = لازم قبل أول عميل. **P1** = قبل ما نوسّع. **P2** = ميزة تنافسية.
الحالة: ✅ اتعمل، 🔧 PR جاهز أو شغال، ⬜ لسه، 👤 محتاج قرار أو إجراء من المالك.

## ما اتجرب فعلا (verified)

- الـ API اشتغل على **PostgreSQL 14 حقيقي**: بدء التشغيل والـ seed، تسجيل دخول، أدوية، عملاء، موردين، المالية، فتح شفت، بيع، مرتجع، تسجيل مصروف من الدرج، قفل شفت. من غير أي خطأ في الـ log.
- **اتكسر على PostgreSQL:** زرار النسخ الاحتياطي (`POST /api/security/backup`) بيرجع 404 "SQLite database file not found". النسخ والاسترجاع الحاليين شغالين على ملف SQLite بس.
- `GET /api/health` بيفحص قاعدة البيانات فعلا (200 أو 503). كويس لمراقبة الـ uptime.
- مفيش Docker على الجهاز اللي اتجرب عليه، فملفات Docker في الـ PR لسه ما اتبنتش.

## P0: قبل أول عميل

| # | البند | الحالة | الخطوة |
| - | - | - | - |
| P0-1 | **نشر بـ Docker Compose**: PostgreSQL + API + nginx + HTTPS تلقائي (Caddy) | 🔧 | `docker-compose.yml`, `backend/Dockerfile`, `frontend/Dockerfile`, [docs/deployment-docker.md](../deployment-docker.md). لازم يتبني ويتجرب على جهاز فيه Docker، وبعدين نضيف job في CI. |
| P0-2 | **أسرار وإعدادات**: المفتاح السري وكلمة سر المالك من البيئة، compose بيرفض يشتغل من غير `PHARMACORE_SECRET_KEY` و `POSTGRES_PASSWORD` | 🔧 | تحذير عالي في الـ log لو البيانات التجريبية شغالة على قاعدة غير SQLite (⬜). |
| P0-3 | **نسخ احتياطي على PostgreSQL**: `pg_dump -Fc` / `pg_restore` بدل نسخ ملف SQLite، وبنفس الشاشة | ⬜ | تعديل `backend/app/backups.py` والـ endpoints تحت `/api/security/`. الملف تابع لوكيل الأمان والنسخ، ننسق معاه. الصورة فيها `pg_dump` جاهز. لحد ما يخلص: أمر `pg_dump` اليدوي في docs/deployment-docker.md. |
| P0-4 | **Migrations (Alembic)**: دلوقتي التعديلات على الجداول `ALTER TABLE` جوه `main.py` | 🔧 | baseline اتضاف ([migrations.md](../migrations.md)) واتجرب على SQLite وPostgreSQL. لسه: نحول الإقلاع لـ `alembic upgrade head` ونشيل `ALTER TABLE` القديم، واختبار ترقية من نسخة قديمة. |
| P0-5 | **CI على PostgreSQL**: كل الاختبارات على SQLite، فأي حاجة تخص PostgreSQL (أقفال `FOR UPDATE`، أنواع، ALTER) مش متغطية | 🔧 | job `postgres-smoke` اتضاف: بيشغل السويت الكامل على `postgres:16` وبعده `scripts/pg_smoke.py` (دخول، بيع، مرتجع، شفت، مالية). لسه ما اشتغلش ولا مرة لأن Actions متوقف بالفوترة ([ci-recovery.md](ci-recovery.md)). |
| P0-6 | **GitHub Actions متوقف بسبب الفوترة** | 👤 | المالك: Settings > Billing and plans. التفاصيل في [ci-recovery.md](ci-recovery.md). |
| P0-7 | **حماية فرع main** | 👤 | المالك: يطلب PR و CI أخضر (backend, frontend, frontend-tests, e2e, postgres-smoke) قبل الدمج. مفيش عندنا صلاحية admin. |
| P0-8 | **Float إلى Numeric للفلوس** | ✅ | اتنفذ في `0011_money_numeric` و`0012_money_numeric_rest` (كل أعمدة الفلوس)، شوف [migrations.md](../migrations.md). سجل الموافقة على القرار مش جوه الريبو. |
| P0-9 | **استرجاع تجريبي (restore drill)** قبل التسليم: نسخة، مسح، استرجاع، مقارنة الأرقام | 🟨 | الخطوات مكتوبة في docs/restore-drill.md. لسه محتاجة تتنفذ مرة قبل أول عميل. |
| P0-10 | **ترخيص (LICENSE)** | 👤 | المالك يختار. لمنتج تجاري خاص عادة "all rights reserved". ملف الخطوط DejaVu محتاج NOTICE. |

## P1: قبل التوسع

| # | البند | الحالة | الملاحظة |
| - | - | - | - |
| P1-1 | **مراقبة**: uptime على `/api/health`، تنبيه لو 503، وlog منظم (request id، مستخدم، زمن الطلب) | ⬜ | خدمة uptime مجانية تكفي في الأول. Sentry اختياري. |
| P1-2 | **نسخ خارج السيرفر**: رفع النسخة اليومية لتخزين سحابي (S3 / Drive) مع تشفير | ⬜ | cron + rclone. نسخة على نفس السيرفر مش نسخة. |
| P1-3 | **استيراد الأدوية CSV**: الـ endpoint موجود (`POST /api/medicines/import/csv`) | ⬜ | تدقيق: قالب جاهز يتحمل من الشاشة، تقرير أخطاء لكل صف، معاينة قبل الحفظ، اختبار بملف 5000 صنف. المنطقة تابعة لزميل الأدوية، ننسق. |
| P1-2b | **إعادة ضبط بيانات التجربة** للـ onboarding: زرار للمالك يمسح البيانات التجريبية ويبدأ فرع نضيف | ⬜ | لازم يطلب تأكيد بكلمة السر ويتسجل في الـ audit. |
| P1-4 | **أداء**: lazy routes (شغال مع swarm2-9)، فهارس، pagination للقوائم الكبيرة، اختبار حمل 20 مستخدم | 🔧 | الاختبار الحالي بيكشف أي dependency بتبلوك الـ event loop. |
| P1-5 | **الأمان** (ننسق مع وكيل الأمان): rate limit على الدخول موجود، لسه: رؤوس الأمان (موجودة في nginx)، سياسة كلمات السر، قفل الجلسات، فحص تبعيات (`pip-audit`, `npm audit`) أسبوعي، Dependabot | ⬜ | |
| P1-6 | **دليل تركيب/تشغيل للصيدلي**: تثبيت على جهاز الصيدلية (Docker Desktop) أو استضافة سحابية، خطوات بالصور | ⬜ | بديل للمستخدم غير التقني: استضافة مُدارة بسعر شهري. |
| P1-7 | **أجهزة**: طباعة إيصال حراري 80mm، قارئ باركود، درج كاش (فتح عبر الطابعة) | ⬜ | إيصال الشفت موجود بتصميم 80mm تقريبا. نختبر على طابعة حقيقية. |
| P1-8 | **تغطية اختبارات المسارات الحرجة** على PostgreSQL والـ e2e للبيع والشفت والمرتجع | ⬜ | |
| P1-9 | **حدود التشغيل المتزامن**: worker واحد افتراضيا لأن `WRITE_LOCK` داخل process واحد | ⬜ | مع PostgreSQL نعتمد على `SELECT FOR UPDATE` بس قبل ما نرفع الـ workers. |

## P2: ميزة تنافسية

- **الفاتورة/الإيصال الإلكتروني (ETA)**: قرار المالك مفتوح، شوف تحت.
- بدائل الدواء بالمادة الفعالة وقت البيع (موجود بحث بالمادة الفعالة، مفيش شاشة "بدائل" واضحة في بحث سريع).
- قاعدة أدوية وأسعار جاهزة ومحدثة (سعر الجمهور الرسمي).
- التأمين والتعاقدات (شركات تأمين، نسب تحمل).
- سجل المخدرات والأدوية المراقبة وتدقيق الروشتة حسب هيئة الدواء.
- تطبيق موبايل/وضع بدون نت للبيع مع مزامنة لاحقة.
- واتساب للعملاء (تذكير تجديد الدواء، فاتورة).
- لوحة تحكم متعددة الفروع للمالك على الموبايل.

## خطة Float إلى Numeric (اتنفذت في 0011 و0012)

النص تحت محفوظ كسجل للخطة زي ما اتكتبت قبل التنفيذ. الفرق الوحيد عن الخطة: الموديلات استخدمت `asdecimal=False` (الفلوس بتتخزن `NUMERIC` دقيق لكن القيمة في بايثون تفضل float) عشان الـ routers والـ schemas والـ API ما يتغيروش، بدل `asdecimal=True` + تحويل `float()` عند الإخراج.

الوضع قبل التنفيذ: 41 عمود `Float` في `models.py` بيشيلوا فلوس أو كميات مالية. المنطق في المالية والشفت بيحسب بـ `Decimal` ويقرّب قبل ما يكتب، فالخطر الحالي صغير، لكن التجميع بالـ SQL على Float ممكن يطلّع فروق قروش.

أعمدة الفلوس: `Medicine` / `MedicineBatch` (`purchase_price`, `selling_price`), `Sale` (`subtotal`, `discount_amount`, `tax_amount`, `total_amount`, `total_cost`, `amount_paid`, `change_amount`, `wallet_fee`), `SaleItem` (`unit_price`, `unit_cost`, `discount_amount`, `line_total`), `PurchaseOrder` (`total_amount`, `paid_amount`), `PurchaseOrderItem.unit_cost`, `StockMovement.unit_cost`, `Supplier.balance_due`, `SupplierPayment.amount`, `SupplierCreditNote` (`amount`, `applied_amount`), `Customer.debt_balance`, `Expense.amount`, `Shift` / `ShiftHandover` (`opening_cash`, `expected_cash`, `counted_cash`, `difference`), `EmployeeAdvance.amount`, `AdvanceInstallment.amount`, `User.salary`. أعمدة مش فلوس (`Leave.hours`, `overtime_*`, `LoginThrottle.last_failure`) تفضل زي ما هي.

الخطوات:
1. موافقة المالك (القرار ده بيغير شكل الجداول).
2. P0-4 الأول: Alembic جاهز.
3. Revision واحد بيحوّل كل عمود فلوس لـ `Numeric(14, 2)` (الأسعار `Numeric(14, 4)` لو احتجنا). على PostgreSQL: `ALTER COLUMN ... TYPE NUMERIC(14,2) USING ROUND(col::numeric, 2)`. على SQLite: إعادة بناء الجدول (batch mode).
4. الموديلات تستخدم `Numeric(asdecimal=True)`، والـ schemas ترجع أرقام JSON بدون تغيير شكل الـ API (تحويل `float()` عند الإخراج) عشان الواجهة ما تتأثرش.
5. اختبار: مقارنة إجماليات قبل وبعد على بيانات الـ seed، ونسخة احتياطية قبل الترحيل.
6. الـ PR يتفتح كـ draft ولا يتدمج قبل رد المالك.

## قرار ETA (الفاتورة الإلكترونية) والمنافسين

المصادر (فتحتها بحث ويب، مش تحقق قانوني): [ETA: شروط الانضمام للفاتورة والإيصال الإلكتروني](https://eta.gov.eg/ar/node/1381)، [PharmaSync: الفاتورة الإلكترونية للصيدليات](https://pharmasync.app/ar/blog/pharmacy-electronic-invoice-eta/)، [PharmaSync features](https://pharmasync.app/en/features/)، [NAMRA](https://www.getnamra.com/pharmacy-software)، [PharmacyPlus](https://pharmacyplus.tech/)، [Managely](https://managely.cloud/ar/erp-for-pharmacies-in-egypt)، [Softwiro: how to choose](https://softwiro.com/blog/choosing-pharmacy-software-egypt.html).

اللي المنافسين بيعلنوه: إرسال إيصال البيع والمرتجع لمصلحة الضرائب (بعد كل عملية أو آخر اليوم، مع أكواد GS1/EGS للأصناف)، قاعدة أدوية وأسعار محدثة، بدائل بالمادة الفعالة، التأمين، سجل المخدرات وتدقيق الروشتة، تعدد الفروع، وتجربة مجانية 14 يوم.

الفجوة عندنا: لا يوجد تكامل ETA، ولا قاعدة أسعار رسمية، ولا تأمين، ولا سجل مخدرات. عندنا مزايا واضحة: شفت بدرج أعمى مع إيصال قفل، أدوار وصلاحيات لكل موظف، سجل تدقيق، وضع الجهاز المشترك، حضور وانصراف وأجور.

**قرار المالك المطلوب:** هل نبني تكامل ETA (يشمل التسجيل كنظام ERP عند المصلحة، شهادة التوقيع، أكواد الأصناف) قبل أول عميل، أم بعده؟ الأغلب إن العميل الحقيقي هيسأل عنه. الوقت والتكلفة محتاجين تحقق من متطلبات المصلحة الحالية قبل الالتزام بموعد.

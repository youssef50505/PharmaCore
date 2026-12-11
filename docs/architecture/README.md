# المعمارية في صفحة واحدة (Architecture in one page)

اقرا الصفحة دي الأول قبل أي ملف تاني في `docs/`. الهدف: تعرف الطبقات، حدود كل واحدة، وفين يتحط كل نوع كود.

النظام بيتشحن في صورتين، وبنفس الكود: تطبيق ويندوز (Electron + محرك FastAPI مدموج)، أو سيرفر (Docker + PostgreSQL). الواجهة والـ API هما نفس الحاجة في الحالتين.

```
desktop/  (Electron shell + sidecar)   --IPC / loopback-->  frontend/ (React SPA)
frontend/ (React SPA)                  --REST /api + JWT-->  backend/app (FastAPI)
backend/app                            --SQLAlchemy------>   SQLite WAL (جهاز واحد) / PostgreSQL 16 (شبكة أو سيرفر)
```

## 1. الطبقات وحدودها

| الطبقة | مكانها | مسؤولة عن | ممنوع فيها |
| --- | --- | --- | --- |
| تطبيق الديسكتوب | `desktop/src/` (`window`, `security`, `server`, `setup`, `hardware`, `ipc`, `lifecycle`, `backup`, `sidecar`, `updater`, `config`, `logging`, `diagnostics`, `monitoring`) | النافذة، تشغيل المحرك، الطابعة والدرج والماسح، النسخ المحلي، التحديث | أي قاعدة عمل أو حساب فلوس |
| الواجهة: التجميع | `frontend/src/app/` | الراوتر، الـ layout، حراس الصفحات | استدعاء API مباشرة |
| الواجهة: المشترك | `frontend/src/shared/` (`api`, `i18n`, `ui`, `state`, `lib`, `hooks`, `types`) | عميل الـ HTTP، الترجمة ar/en، مكوّنات التصميم | أي import من `modules/` أو `app/` |
| الواجهة: النطاقات | `frontend/src/modules/<domain>/` (14 نطاق) | صفحة أو مجموعة صفحات: `pages`, `components`, `lib` | deep import من نطاق تاني |
| الـ API: النواة | `backend/app/core/` (`config`, `security`, `database`, `errors`, `clock`, `permissions`, `logging`, `schema_guard`) | الإعدادات، JWT، الجلسات، الساعة، الصلاحيات، الأخطاء | أي import من `modules/` |
| الـ API: المشترك | `backend/app/shared/` (`services`, `pagination`, `search`, `dedupe`, `fonts`) | حسابات `Decimal` للفلوس، الترقيم، البحث | أي import من `modules/` أو `api/` |
| الـ API: البيانات | `backend/app/models/` و `backend/app/schemas/` | جداول SQLAlchemy و Pydantic v2 | منطق عمل أو استعلامات |
| الـ API: النطاقات | `backend/app/modules/<domain>/` (12 نطاق: `analytics`, `auth`, `catalog`, `contacts`, `customers`, `eptts`, `finance`, `hr`, `inventory`, `platform`, `pos`, `purchasing`) | `api/` رقيقة (تتحقق، تتأكد من الصلاحية، تنادي المنطق، تشكّل الرد) والقواعد في ملفات `*_service.py` جنبها | منطق جوه الراوتر، أو وصول لتفاصيل نطاق تاني |
| الـ API: الربط | `backend/app/api/` (`router_registry.py` + `core.py` و`operations.py`) | مكان واحد بيسجل كل راوتر، بالترتيب | منطق عمل |
| الـ API: الإقلاع | `backend/app/main.py` | إنشاء التطبيق، CORS والهيدرز، حراس الإقلاع | تعريف جداول أو أعمدة |
| قاعدة البيانات | `backend/migrations/versions/` (Alembic، `0001..0100`) | كل تغيير على جدول موجود | تعديل الجداول عند الإقلاع |
| الاختبارات | `backend/tests/`، وجنب الكود في `frontend/` و`desktop/` | إثبات السلوك | الاعتماد على بيانات أو ترتيب تشغيل |
| التشغيل والنشر | `scripts/`، `backend/scripts/`، `deploy/`، `docker-compose.yml`، `.github/workflows/` | الفحص المحلي، النسخ، النشر، الـ CI | أسرار |

الحدود دي متحروسة مش مكتوبة بس: `backend/tests/test_architecture_layout.py` بيفشل لو `core/` أو `shared/` أو `models/` أو `schemas/` استوردوا `app.modules` (في استثناء واحد موثّق للـ JWT hooks)، وبيفشل كمان لو ظهر ملف بايثون في `app/` غير `main.py` أو رجع مجلد `app/routers/` القديم.

## 2. كل نوع كود يتحط فين

| نوع الكود | المكان |
| --- | --- |
| قاعدة عمل (بيع، مرتجع، مخزون، مرتب) | `backend/app/modules/<domain>/*_service.py` — القواعد هنا، والراوتر بيناديها |
| حساب فلوس | أعمدة `Numeric` (`Money` = 14,2 و`Price` = 14,4 في `backend/app/models/base.py`) + مساعدات `Decimal` في `backend/app/shared/services.py` |
| endpoint جديد | `modules/<domain>/api/` ثم تسجيله في `backend/app/api/router_registry.py` |
| صلاحية أو دور | `backend/app/core/permissions.py` بس — ممنوع `if role == ...` في راوتر |
| جدول أو عمود جديد | model + revision في `backend/migrations/versions/` + schema |
| نص بيشوفه المستخدم | `frontend/src/shared/i18n` بالعربي والإنجليزي مع بعض |
| استدعاء API من الواجهة | `frontend/src/modules/<m>/lib/` عبر `frontend/src/shared/api/api.ts` |
| طابعة أو درج كاش أو ماسح | `desktop/src/hardware/` وبيتستخدم من الـ renderer عن طريق `desktop/src/ipc/` |
| سكربت صيانة أو فحص | `backend/scripts/` (بيشتغل من `backend/`) أو `scripts/` (من جذر الريبو) |
| ملف نشر أو صورة | `deploy/` و`docker-compose.yml` و`backend/Dockerfile` و`frontend/Dockerfile` |
| فحص في الـ CI | `.github/workflows/` — خريطة الـ pipelines في [devops.md](../devops.md) |

## 3. مسار الطلب

1. المستخدم بيعمل حاجة في الواجهة، فالصفحة (`modules/<m>/pages`) بتنادي دالة في `modules/<m>/lib`، والدالة بتنادي `shared/api`.
2. الـ API بيستقبل الطلب: `main.py` (middleware، request id، تسجيل) ثم الراوتر في `modules/<domain>/api`.
3. الراوتر بيتحقق من الهوية والصلاحية (`core/security.py` و`core/permissions.py`)، ويحسب عزل الفرع، وبعدين بينادي منطق النطاق.
4. المنطق بيقرا ويكتب في `models/` عن طريق جلسة SQLAlchemy في `core/database.py`، وكل وقت بياخده من `core/clock.py` (مش من ساعة الجهاز).
5. الرد بيرجع schema، والأخطاء بتخرج من `core/errors.py` برسالة عربية وإنجليزية مكتوبة عندنا.

## 4. اقرا بعد كده

- [نظرة المعمارية بالتفصيل](overview.md): قواعد الطبقات، وchecklists لإضافة نطاق جديد.
- [خريطة الباك إند](../../backend/app/ARCHITECTURE_MAP.md)، [خريطة الواجهة](../../frontend/src/ARCHITECTURE_MAP.md)، [خريطة الديسكتوب](../../desktop/src/ARCHITECTURE_MAP.md).
- [الـ API واحد واحد](api-overview.md)، [الترحيلات](../migrations.md)، [التشغيل المحلي](../setup-local.md)، [متغيرات البيئة](../env-vars.md).
- [فهرس الوثائق](../README.md).

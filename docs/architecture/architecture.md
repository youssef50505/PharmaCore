# المعمارية (Architecture)

نظرة على شكل النظام: إيه اللي بيشتغل فين، وإزاي الطلب بيمشي من الشاشة لحد قاعدة البيانات.

## الصورة العامة

PharmaCore نظام Full-stack من جزأين:

| الجزء | التقنية | المكان |
| --- | --- | --- |
| Backend API | FastAPI + SQLAlchemy (Python 3.13) | `backend/` |
| Frontend UI | React 19 + TypeScript + Vite + Tailwind CSS 4 | `frontend/` |
| قاعدة البيانات | SQLite افتراضيا، وجاهز لـ PostgreSQL عن طريق `DATABASE_URL` | `backend/data/pharmacore.db` |

الاتنين بيتكلموا عن طريق REST API تحت `/api/...` والمصادقة بـ JWT (Bearer token).

## شكل المشروع

```
backend/
  app/
    main.py         نقطة الدخول: إنشاء التطبيق، CORS، الـ routers، الترحيلات التلقائية
    database.py     الاتصال بقاعدة البيانات، إعدادات SQLite، قفل الكتابة WRITE_LOCK
    models.py       الجداول (SQLAlchemy models)
    schemas.py      Pydantic schemas للطلبات
    permissions.py  قواعد الأدوار والصلاحيات في مكان واحد
    security.py     JWT، تشفير كلمات السر، تهدئة تسجيل الدخول، branch_scope
    services.py     منطق مشترك: فلوس (Decimal)، FEFO، PDF/Excel، ترقيم تسلسلي
    sessions.py     جلسات الجهاز المشترك: فتح/قفل/تبديل، كنس الخمول، مرآة الحضور
    settings_rules.py  التحقق من قيم الإعدادات قبل الحفظ (422 للقيم الغلط)
    seed.py         البيانات الأولية (تجريبية أو بداية حقيقية)
    routers/        (26 ملف، 157 مسار؛ الخريطة الكاملة في docs/api-overview.md)
      core.py       تسجيل الدخول، الـ dashboard، الأدوية، المبيعات (POS)
      operations.py المخزون، الصلاحيات، الموردون، المشتريات، العملاء، السائقون
      finance_api.py    المالية والمصروفات
      users.py      الموظفون وصلاحياتهم
      attendance.py الحضور والانصراف
      branches.py   الفروع وتحويلات المخزون بينها
      reports.py    التقارير القياسية وتصديرها
      notifications.py  التنبيهات وقواعدها
      backup_api.py النسخ الاحتياطي والاسترجاع
      audit.py      سجل التدقيق
      settings_api.py   إعدادات الصيدلية والتحقق منها
      shifts.py     الشيفتات ودرج الكاش وطلبات الدفع
      attendance_report.py  تقرير الحضور وكشوف المرتبات (PDF/Excel)
      advances.py   السلف والأقساط
      leaves.py     الإجازات
      rota.py       جدول الورديات ومنع التداخل
      returns.py    المرتجعات
      report_extras.py  تقارير إضافية (حركة الأصناف، تصدير الأرباح والخسائر)
      daily_closing.py  تقفيل اليوم وتصديره
      owner_kpi.py  مؤشرات المالك والموجز اليومي
      sessions_api.py / quick_switch.py / session_hours.py  الجلسات والتبديل السريع وساعات العمل
      setup.py      معالج الإعداد الأول
      system_status.py  صحة النظام والتشخيصات
      data_export.py    تصدير كل البيانات
  tests/            اختبارات pytest (كل ملف بيشتغل بقاعدة بيانات مؤقتة لوحده)
  index.py          مدخل Vercel للـ backend
frontend/
  src/
    App.tsx         التنقل بين الصفحات (القايمة بتتبني من صلاحيات الدور)
    api.ts          عميل الـ API (بيلحق الـ token في كل طلب)
    i18n.ts         الترجمة عربي/إنجليزي (RTL/LTR)
    pages/          صفحة لكل موديول
    components/     Layout، تسجيل الدخول، تغيير كلمة السر
.github/workflows/ci.yml   CI: ruff + اختبارات الـ backend + build وتيستات الواجهة + e2e + دخان على PostgreSQL
```

## رحلة الطلب (Request flow)

1. الواجهة بتبعت الطلب من `api.ts` مع `Authorization: Bearer <token>`.
2. `branch_scope` (في `security.py`) بيتطبق على كل الـ routers:
   - لو المستخدم مش admin، أي `branch_id` في الـ query أو الـ body غير فرعه بيرجع 403.
   - طلبات GET اللي من غير `branch_id` بتتقيد تلقائيا على فرعه (يعني "كل الفروع" للـ admin بس).
3. الـ endpoint نفسه بيتحقق من الدور بـ `require_roles(...)` أو `require_purchase_access`.
4. المنطق المشترك في `services.py`، والكتابة في قاعدة البيانات عن طريق `models.py`.

## الفلوس (Money)

كل الحسابات المالية بتعدي على `Decimal` عن طريق `services.D()` وبتتقرب لخانتين عشريتين بـ `money_round()` قبل التخزين، عشان أخطاء الفاصلة العائمة (float) ما تبوظش الحسابات.

## قاعدة البيانات

- SQLite افتراضيا مع إعدادات: `foreign_keys=ON`، `journal_mode=WAL`، `busy_timeout=15000`.
- `WRITE_LOCK` قفل على مستوى العملية للأقسام الذرية مع SQLite (مع PostgreSQL بيتم الاعتماد على `SELECT FOR UPDATE`).
- عند كل تشغيل: `Base.metadata.create_all` بينشئ الجداول الناقصة، و`assert_schema_current()` بيرفض قاعدة قديمة (ناقصها أعمدة أو revision أقدم) من غير ما يغير فيها، والترقية بتتم بـ `python -m app.modules.platform.safe_upgrade` (Alembic، `0017_close_manual_alters`)، وبعدين `seed_database()` بيزرع البيانات الأولية لو القاعدة فاضية.

## FEFO والمخزون

`services.py` فيه منطق FEFO (First Expired, First Out): البيع بيسحب من أقرب تشغيلة (batch) للانتهاء، والتشغيلات المنتهية بتتمنع من البيع. الوحدات (علبة/شريط/قرص) محسوبة بـ `strips_per_box` و `tablets_per_strip`.

## الـ Audit Trail

كل الأحداث المهمة (بيع، مرتجع، فتح/قفل شيفت، دفع مورد، نسخ احتياطي...) بتتسجل في جدول `audit_logs` مع المستخدم والـ IP والخطورة (severity)، وبتظهر في صفحة Security للـ admin.

## الـ Frontend

- القايمة الجانبية بتتبني من قائمة الصفحات اللي بيرجعها السيرفر عند تسجيل الدخول (`ROLE_PAGES` في `permissions.py`)، يعني كل دور بيشوف صفحاته بس.
- لغتين: عربي (RTL) وإنجليزي (LTR) من `i18n.ts`، والعملة جنيه مصري (EGP).
- الرسوم البيانية بـ Recharts، والباركود بـ JsBarcode و QRCode.

## الـ CI

GitHub Actions (`.github/workflows/ci.yml`) بيشتغل على كل PR وكل push على main:
- job اسمه `backend`: بيثبت الاعتماديات ويشغل كل ملف في `backend/tests/test_*.py` لوحده (كل ملف بيستخدم قاعدة بيانات مؤقتة خاصة).
- job اسمه `frontend`: `npm ci` وبعدين `npm run build` (TypeScript + Vite build).
- job اسمه `frontend-tests`: `npm run test` (Vitest + Testing Library على Node 22).
- job اسمه `e2e`: اختبارات Playwright ضد backend حقيقي وبيانات تجريبية (`npm run test:e2e`).
- كل jobs الـ frontend على Node 22.

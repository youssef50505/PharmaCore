# النشر على Vercel (Deployment)

## الشكل الحالي

فيه مشروعين على Vercel:

| المشروع | بيقدم إيه | المصدر |
| --- | --- | --- |
| `pharmacore-web` | الـ Frontend | `frontend/` (فيه `vercel.json` بيحول `/api/*` لـ `https://pharmacore-api-self.vercel.app`) |
| `pharmacore-api` | الـ Backend | `backend/` (`index.py` مدخل serverless، region `fra1`) |

## حالة النشر

السبب اللي كان بيوقف النشر اتصلح: Vercel كان بيرفض ينشر commits كاتبها بريد مش تابع لفريق Vercel ("Deployment was blocked")، وكانت الـ commits بتتكتب باسم `agent@instinct.com`. من 2026-11-28 كل commit على الريبو بيتكتب باسم المالك `Youssef Hassan <yhsn50505@gmail.com>`، و`main-validation.yml` بيفشل أي push فيه كاتب تاني (شوف AGENTS.md، "Commit identity"). يعني شرط عضوية الفريق بقى متحقق من ناحية الكاتب.

اللي لسه محتاج تأكيد من حساب Vercel نفسه (مش من الريبو): إن المشروعين لسه مربوطين بالريبو، وإن آخر نشر على main نجح. لو ظهرت رسالة blocked تاني، الحل في إعدادات الفريق/المشروع: اسمح بالنشر لكاتب الـ commits، أو اقفل شرط عضوية الفريق للنشر.

## ملاحظة قاعدة البيانات على serverless

SQLite على Vercel serverless بيتخزن في مساحة مؤقتة و**بيتمسح مع كل إعادة تشغيل**. للاستخدام الحقيقي لازم `DATABASE_URL` يشاور على PostgreSQL مستضاف (زي Vercel Postgres أو Neon أو Supabase)، مع باقي متغيرات الإنتاج المذكورة في `docs/security-production.md`.

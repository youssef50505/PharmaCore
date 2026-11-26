# النشر على Vercel (Deployment)

## الشكل الحالي

فيه مشروعين على Vercel:

| المشروع | بيقدم إيه | المصدر |
| --- | --- | --- |
| `pharmacore-web` | الـ Frontend | `frontend/` (فيه `vercel.json` بيحول `/api/*` لـ `https://pharmacore-api-self.vercel.app`) |
| `pharmacore-api` | الـ Backend | `backend/` (`index.py` مدخل serverless، region `fra1`) |

## ملاحظة مهمة: النشر محظور حاليا (Blocked deploys)

الـ commits اللي كاتبها "Instinct Agent" (`agent@instinct.com`) Vercel بيرفض ينشرها برسالة "Deployment was blocked"، لأن الكاتب ده مش عضو في فريق Vercel. عشان كده كل الـ commits على main باين عليها علامة X حمراء في GitHub، مع إن الـ CI نفسه (اختبارات backend وfrontend) أخضر.

آخر نشر ناجح كان على commit من كاتب هو صاحب الريبو (PR رقم 14).

### الحل (من حساب المالك في Vercel)

أي واحد من دول:

1. في إعدادات الفريق أو المشروع في Vercel (Git settings)، اسمح بالنشر من كاتب الـ commits ده أو ضيف حساب GitHub المرتبط بيه للفريق.
2. أو اقفل شرط عضوية الفريق للنشر من إعدادات المشروع.
3. بديل مؤقت: المالك يعمل الـ merge بنفسه من زرار Merge في GitHub؛ الدمجات باسمه بتتنشر عادي، بس الـ commits الداخلية بتفضل باسم الكاتب الأصلي.

لحد ما ده يتظبط، النشر التلقائي لـ main **مش شغال** والموقع المنشور قديم عن الكود.

## ملاحظة قاعدة البيانات على serverless

SQLite على Vercel serverless بيتخزن في مساحة مؤقتة و**بيتمسح مع كل إعادة تشغيل**. للاستخدام الحقيقي لازم `DATABASE_URL` يشاور على PostgreSQL مستضاف (زي Vercel Postgres أو Neon أو Supabase)، مع باقي متغيرات الإنتاج المذكورة في `docs/security-production.md`.

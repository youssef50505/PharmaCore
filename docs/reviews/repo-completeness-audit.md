# فحص اكتمال الريبو (Repo completeness audit)

الهدف: هل نسخة نضيفة من الريبو بتشتغل من غير أي ملف موجود على جهاز حد؟ الفحص اتعمل على clone جديد
من `main` (بدون أي ملف محلي، بدون `node_modules`، بدون `.env`)، والأوامر اللي اتشغلت هي نفسها المكتوبة
في README.

## النتيجة باختصار

| البند | النتيجة |
| --- | --- |
| clone + التثبيت من README | تمام |
| `npm ci` + `npm run build` (tsc + vite) | تمام، 185 حزمة، 0 ثغرات، build في أقل من ثانية |
| venv + `requirements.txt` + `requirements-dev.txt` | تمام على Python 3.11 |
| `alembic upgrade head` على قاعدة فاضية | 3 ترحيلات، 36 جدول |
| تشغيل الـ API على قاعدة فاضية + بيانات ديمو | `/api/health` تمام، دخول `admin/admin123` بيرجع 200 |
| اختبارات الباك إند (ملف في process، زي CI) | 110 ملف، 110 نجحوا، 0 فشل |
| لينكات المستندات | 0 لينك مكسور (كل `docs/*.md` + README + CONTRIBUTING) |
| سكريبتات مذكورة في المستندات/CI/`verify.sh` | كلها موجودة |
| imports وملفات الواجهة المحلية | 0 import ناقص، مفاتيح الترجمة كلها متعرّفة |
| Docker و compose | كل `COPY` و`build` وvolume بيشاور على ملفات موجودة |
| `.env.example` مقابل متغيرات الكود | كامل بعد #392 (ما عدا متغيرات الاختبارات، موثقة في `docs/env-vars.md`) |
| أسرار في الريبو | مفيش توكنات ولا مفاتيح |
| ملفات بيتجاهلها `.gitignore` والكود محتاجها | مفيش: `backend/data` و`backend/backups` بيتعملوا وقت التشغيل في `database.py` |

## اللي كان ناقص واتصلح

- **`frontend/node_modules` كان متسجل كـ symlink** لمسار مطلق على جهاز المطوّر (`/home/sandbox/...`)،
  فأي clone جديد بياخد لينك مكسور. اتشال في #389 والـ `.gitignore` بقى بيغطيه كملف أو مجلد.
- **`test-results/.last-run.json` كان متسجل** (أثر من تشغيل Playwright فاشل). اتشال في #392، ومجلد
  `test-results/` في الجذر بقى متجاهل (قبل كده كان `frontend/test-results/` بس).
- **`.env.example` كان ناقص متغيرات الكود بيقراها فعلاً**: `PHARMACORE_LOG_FORMAT`،
  `PHARMACORE_STRICT_CONFIG`، وخمس إعدادات pool لـ PostgreSQL. اتضافوا في #392 بقيمهم الافتراضية
  الحقيقية من `database.py` و`logging_setup.py`، مع سطر بيوجّه لـ `docs/env-vars.md`.

## لسه ناقص (قرار المالك)

- **مفيش ملف `LICENSE`** في الريبو. الريبو private دلوقتي، فمفيش أثر عملي، لكن لو هيبقى public أو
  حد خارج الفريق هيقرا الكود، لازم المالك يختار الترخيص (مثلاً MIT أو proprietary). مش هنضيف ترخيص
  من عندنا لأن ده قرار ملكية.
- **مفيش `.nvmrc` ولا `engines` في `frontend/package.json`**. README بيقول Node 20.19+ أو 22.12+ (ده اللي Vite 8 بيطلبه) والـ CI بيستخدم 22،
  ودي كفاية دلوقتي؛ الملف بيسهّل على أي حد بيشتغل محلي إنه يقع على نفس النسخة.

## قيود الفحص (مش عيوب في الريبو)

- صندوق الفحص عنده Python 3.10، والمشروع بيطلب 3.11+ (fastapi 0.165). الفحص اتعمل بـ Python 3.11.18
  مستقل، فالنتائج سليمة.
- مرآة PyPI في صندوق الفحص متأخرة (أقصى fastapi عندها 0.162.5)، فاتنزّل `fastapi 0.165.0` و
  `starlette 1.7.0` من PyPI مباشرة. التثبيت من `requirements.txt` على إنترنت عادي بيمشي عادي،
  وكل الـ 17 pin موجودين على PyPI.

## إزاي تعيد الفحص

```bash
git clone https://github.com/kerolosmichelle/PharmaCore.git /tmp/fresh && cd /tmp/fresh
python3.11 -m venv backend/.venv && backend/.venv/bin/pip install -r backend/requirements.txt -r backend/requirements-dev.txt
cd frontend && npm ci && npm run build && cd ..
cd backend
DATABASE_URL=sqlite:////tmp/fresh.db .venv/bin/python -m alembic upgrade head
for f in tests/test_*.py; do .venv/bin/python -m pytest "$f" -q || exit 1; done
```

النسخة اللي اتفحصت: `main` عند 786da59 (وقبلها #389 و#392 اللي صلّحوا أول بندين فوق).

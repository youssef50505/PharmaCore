# التشغيل المحلي وطريقة Git (Local Setup & Git Flow)

## المتطلبات

- Python 3.12 أو أحدث (ده أرضية الـ CI؛ 3.13 هو اللي بيتشحن في صورة الدوكر)
- Node.js 20.19 أو أحدث (أو 22.12+) — ده اللي Vite 8 بيطلبه
- Git

## أول مرة: نزّل المشروع (clone)

```bash
git clone https://github.com/youssef50505/PharmaCore.git
cd PharmaCore
```

ده بينزل نسخة كاملة من الكود على جهازك. الريبو عام (public) ومترخّص GPL-3.0، فمش محتاج حساب. لو الريبو رجع private هيطلب حساب GitHub عنده صلاحية.

## التشغيل

### الطريقة السريعة (Windows)

دبل كليك على `start.bat` وهو بيفتح الاتنين.

### الطريقة اليدوية (terminalين)

```bash
# Terminal 1: الـ Backend على http://127.0.0.1:8000
cd backend
pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# Terminal 2: الـ Frontend على http://localhost:5173
cd frontend
npm ci
npm run dev
```

أول تشغيل بينشئ قاعدة البيانات. البيانات التجريبية **مش** بتتحمّل تلقائيا: الافتراضي `PHARMACORE_DEMO_DATA=0`، والقاعدة تفضل فاضية لحد ما تكمّل معالج الإعداد الأول في الواجهة. عشان تحمّل بيانات التجربة وحساباتها (الجدول تحت) شغّل الـ API بـ `PHARMACORE_DEMO_DATA=1` — و`start.bat` و`make dev-backend` بيعملوا كده لوحدهم.

البيانات التجريبية بتتحمّل بس على قاعدة فاضية. لو القاعدة فيها بيانات أصلا (فرع موجود، أو معالج الإعداد الأول اشتغل، أو شغّلت قبل كده بـ `PHARMACORE_ADMIN_PASSWORD`)، التشغيل بـ `PHARMACORE_DEMO_DATA=1` مش بيزرع حاجة: السجل بيقول `demo_data=ignored-existing-data` وبيطبع سطر بيوضح الفرع اللي منع الزرع. عشان تحمّل البيانات التجريبية: ادخل كمالك واستخدم «استعادة بيانات الديمو» (`POST /api/admin/reset-demo-data`) — بتمسح القاعدة وتزرعها من جديد، فمتعملهاش على صيدلية فيها بيانات حقيقية — أو ابدأ بقاعدة فاضية.

لو `PHARMACORE_DEMO_DATA` مش مضبوطة أو `0` (الافتراضي) ومفيش `PHARMACORE_ADMIN_PASSWORD`: القاعدة بتفضل فاضية وأول ما تفتح التطبيق هيقابلك **معالج الإعداد الأول** — اسم الصيدلية والفرع، حساب المالك، العملة والضريبة وساعات العمل. بيشتغل مرة واحدة وبعدين بيتقفل (409).

### قبل ما تفتح النظام لموظفين حقيقيين

```bash
cd backend
python scripts/go_live_check.py
```

أمر قراءة فقط بيطلّع PASS/FAIL أو SKIP لكل بند أمني وإعدادي: إعدادات strict، باسوردات افتراضية معروفة، داتا ديمو، النسخ المجدولة، سلامة البيانات. exit code 1 لو فيه FAIL، فممكن يشتغل من cron أو سكريبت نشر. التفاصيل في `docs/operations/go-live-readiness.md`.

## حسابات التجربة (Demo mode)

موجودة بس لما `PHARMACORE_DEMO_DATA=1`:

| الدور | المستخدم | كلمة السر |
| --- | --- | --- |
| المالك (admin) | `admin` | `admin123` |
| مدير شيفت (shift_manager) | `shift` | `shift123` |
| صيدلي (pharmacist) | `pharmacist` | `pharma123` |
| مساعد (assistant) | `assistant` | `assist123` |
| مساعد/كاشير (assistant، المستخدم `cashier`) | `cashier` | `cash123` |
| مخزون (inventory_manager) | `inventory` | `inv123` |
| ديليفري (delivery) | `delivery` | `deliver123` |

## تشغيل الاختبارات

```bash
cd backend
pip install -r requirements-dev.txt
python -m pytest tests -q      # السويت كله في process واحد زي الـ CI، أو: ./scripts/verify.sh من جذر الريبو
```

لو ملف لوحده بيعدي والسويت كله لأ، يبقى الملف سايب حالة وراه: صلّحه (قاعدة خاصة بيه أو تصفير في `conftest.py`)، مش ترجع تشغل ملف-لكل-process.

الواجهة: `cd frontend && npm run build && npm run test`.

## طريقة الشغل بـ Git (الأساسيات)

الفكرة: `main` هو الكود المستقر. أي تعديل بيتم على branch لوحده، وبعدين بيتدمج في `main` عن طريق Pull Request (PR) بعد ما الـ CI يعدي.

```bash
# 1) هات آخر نسخة من main قبل ما تبدأ أي شغل
git checkout main
git pull origin main

# 2) اعمل branch جديد لشغلك (اسم يوصف التعديل)
git checkout -b feat/my-change

# 3) اشتغل، وبعدين سجّل التعديلات
git add -A
git commit -m "وصف قصير للتعديل"

# 4) ارفع الـ branch على GitHub
git push -u origin feat/my-change

# 5) افتح Pull Request من GitHub (هيقترح عليك الرابط بعد الـ push)
#    لما الـ CI يبقى أخضر، دمّج الـ PR (Merge)

# 6) بعد الدمج، ارجع حدّث main على جهازك
git checkout main
git pull origin main
```

### أوامر هتستخدمها كتير

| الأمر | بيعمل إيه |
| --- | --- |
| `git status` | يوريك الملفات المتعدلة |
| `git pull origin main` | يجيب آخر تعديلات main من GitHub |
| `git log --oneline -10` | آخر 10 commits |
| `git branch -a` | كل الـ branches (المحلية والبعيدة) |
| `git checkout -b اسم` | branch جديد وينقلك عليه |
| `git merge origin/main` | يدمج آخر main في الـ branch بتاعك (لما يحصل تعارض اطلب مساعدة) |

### قواعد الريبو ده

- ممنوع الـ push المباشر على `main`؛ الشغل كله PRs صغيرة.
- الـ CI (لينت ruff + اختبارات backend + build وتيستات الواجهة + e2e + الدخان على PostgreSQL) لازم يبقى أخضر قبل الدمج.
- ممنوع force push.
- حدّث الـ branch بتاعك من main باستمرار (`git pull origin main` وانت عليه) عشان تقلل التعارضات.

## تحديث لنسخة جديدة (Windows / Linux)

شغّل سكريبت التحديث من فولدر المشروع وهو بيعمل كل الخطوات بالترتيب الصحيح:

```bash
# Linux
./scripts/update.sh

# Windows (cmd)
scripts\update.bat
```

السكريبت بيعمل: `git pull` للكود، تحديث مكتبات الباك إند والفرونت إند، وبعدين `safe_upgrade` اللي **بياخد نسخة احتياطية من قاعدة البيانات تلقائيا قبل أي ترحيل** — لو الترحيل فشل القاعدة متتلمسش والنسخة موجودة في `backend/backups/`. لو أي خطوة فشلت السكريبت بيقف فورا. بعد ما يخلص، اقفل التطبيق وشغّله تاني عشان يشتغل بالنسخة الجديدة. السكريبت بيستخدم `backend/.venv` تلقائيا (على Linux و Windows)، ولو مش موجود بيجرّب `backend/venv` ثم `venv` على Linux.

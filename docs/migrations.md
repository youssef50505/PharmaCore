# تعديلات قاعدة البيانات (Alembic)

الوضع الحالي: التطبيق بيعمل الجداول عند التشغيل (`create_all`) وبيضيف الأعمدة الناقصة بـ `ALTER TABLE` جوه `main.py`. Alembic اتضاف كـ **baseline** بس، من غير ما يغير طريقة التشغيل. أي تعديل جديد على الجداول يتكتب كـ revision.

## أوامر (من فولدر `backend`)

```bash
python -m alembic current                 # الإصدار الحالي لقاعدة البيانات
python -m alembic upgrade head            # قاعدة فاضية: بيعمل كل الجداول
python -m alembic stamp head              # قاعدة موجودة قبل Alembic: بيعلّم عليها بس، من غير تغيير
python -m alembic revision -m "add x to y"   # revision جديد (بتكتبه بإيدك)
```

الاتصال بقاعدة البيانات بييجي من نفس `DATABASE_URL` اللي بيستخدمها التطبيق.

## قواعد

1. عدّل الـ model، وبعدين اكتب revision فيه `op.add_column` / `op.alter_column` (على SQLite الـ batch mode شغال تلقائيا).
2. كل revision لازم يتجرب على قاعدة فاضية وعلى نسخة من قاعدة قديمة. خد نسخة احتياطية قبل ما تطبقه على بيانات حقيقية.
3. الـ revision اللي بيغير نوع عمود فلوس (Float إلى Numeric) محتاج موافقة المالك، شوف [production-readiness.md](production-readiness.md).
4. لحد ما نحول التشغيل لـ `alembic upgrade head` عند الإقلاع، الكود القديم في `main.py` بيفضل شغال. أي عمود جديد يتضاف في الاتنين لحد ساعتها.
5. الـ baseline مفيهوش downgrade. الرجوع بنسخة احتياطية.

الاختبار: `backend/tests/test_migrations.py` (رأس واحد، والترقية بتعمل كل الجداول).

## 0003 قفل شهر الرواتب (`payroll_month_locks`)

جدول جديد بس، مفيش بيانات موجودة بتتغير. الرجوع: `python -m alembic downgrade 0002_widen_users_weekly_off` بيمسح الجدول (الأقفال بتروح والمكافآت ترجع تتعدل). اتجرب على Postgres جديدة وعلى نسخة فيها بيانات (7 مستخدمين قبل وبعد الترقية والرجوع).
API (للمالك بس): `POST /api/payroll/lock` (شهر خلص بس، وإلا 409 `month_not_finished`)، `POST /api/payroll/unlock` (سبب مكتوب إجباري)، `GET /api/payroll/locks`. تعديل مكافأة في شهر مقفول بيرجع 409 `payroll_month_locked`. الفتح والقفل في سجل التدقيق.

## 0004 شيفت واحد مفتوح لكل فرع، ومنع تداخل خانات الجدول (`0004_one_open_shift_rota_guard`)

حمايات على مستوى قاعدة البيانات ورا فحوصات التطبيق (الـ advisory lock و `WRITE_LOCK` بيفضلوا خط الدفاع الأول):

1. **شيفت واحد مفتوح لكل فرع**: unique index جزئي `uq_shifts_one_open_per_branch` على `shifts(branch_id) WHERE status = 'open'`. شغال على PostgreSQL و SQLite. لو طلبين فتحوا شيفت في نفس اللحظة الخسران بياخد 409 (الـ handler بتاع `IntegrityError`).
2. **منع تداخل خانات جدول الموظف** (PostgreSQL 14+ بس): exclusion constraint `ex_rota_no_overlap_per_user` على `rota_entries`. الأسبوع بيلف (خانة الأحد بالليل بتتقاطع مع الاثنين الصبح) بنفس قاعدة `_overlaps` في `rota.py`. اتجرب بـ 250 زوج عشوائي ضد الكود. **على SQLite وعلى PostgreSQL الأقدم من 14 فحص التطبيق (`_check_overlap`) هو الحماية الوحيدة**، والـ migration بتتخطى الـ constraint من غير خطأ. مفيش `btree_gist` مطلوبة: كل موظف ليه نطاق أرقام لوحده.

### قبل التطبيق على بيانات حقيقية
1. خد نسخة احتياطية (من صفحة الأمان، أو `pg_dump`).
2. `python -m alembic upgrade head` من فولدر `backend`.
3. لو فيه بيانات قديمة بتكسر قاعدة، **الـ migration بتقف قبل ما تغير أي حاجة** وبتطبع الصفوف (`branch N has 2 open shifts ...` أو `rota slots A and B of user U overlap`). مفيش حاجة بتتمسح. صلّح الصفوف يدوي (اقفل الشيفت الزيادة، أو عدّل/امسح الخانة) وشغّل الأمر تاني. `alembic_version` بيفضل على 0003 لحد ما تنجح.
4. التطبيق وحده (`create_all`) بيضيف الحمايات للقواعد الجديدة بس. القواعد الموجودة لازم تعدي على الـ migration.

### الرجوع (rollback)
`python -m alembic downgrade 0003_payroll_month_locks` بيمسح الـ index والـ constraint بس. البيانات ما بتتغيرش. أو استرجاع النسخة الاحتياطية.

### اللي اتجرب
- PostgreSQL 16 جديدة: الـ schema فيه الحمايتين، والـ upgrade بعد stamp آمن (idempotent).
- نسخة (`CREATE DATABASE ... TEMPLATE`) من قاعدة قديمة فيها بيانات الديمو وشيفت مفتوح وخانات جدول: الـ upgrade ثم الـ downgrade، عدد الصفوف في الـ 36 جدول متطابق قبل وبعد.
- بيانات تكسر القاعدة: الـ migration وقفت برسالة واضحة، الصفوف والـ `alembic_version` زي ما هم، وبعد التصليح اشتغلت.
- SQLite: نفس سيناريو الشيفتين المفتوحين، والـ upgrade والـ downgrade.
- الاختبارات: `backend/tests/test_db_guards.py` و `test_migrations.py` (رأس واحد `0004_one_open_shift_rota_guard`). كل revision id لازم يكون 32 حرف أو أقل (عمود `alembic_version.version_num`)، وده اتكشف فعلا على PostgreSQL.

## 0005 حماية قاعدة البيانات (مكافأة واحدة للموظف في الشهر + مفاتيح عدم التكرار)

بيضيف حاجتين: فهرس unique `uq_payroll_bonus_user_month` على `payroll_bonuses` (موظف + شهر)، وجدول `idempotency_keys` (مفتاح لكل مستخدم، صلاحية 24 ساعة).
لو فيه مكافآت مكررة (نفس الموظف ونفس الشهر) في القاعدة، الـ migration بيوقف برسالة واضحة فيها المكررات ومش بيمسح ولا بيغير حاجة. صحّح التكرار بإيدك وشغّله تاني.
الرجوع: `python -m alembic downgrade 0004_one_open_shift_rota_guard` بيمسح الفهرس والجدول بس (البيانات نفسها ما بتتأثرش). خد نسخة احتياطية قبل الترقية على بيانات حقيقية.
API: الـ header `Idempotency-Key` اختياري على POST للمدفوعات والمشتريات والاستلام والسلف والمصروفات وcash-out. نفس المفتاح ونفس الطلب بيرجّع الرد المحفوظ (`Idempotent-Replayed: true`)، نفس المفتاح بطلب مختلف 422، وطلب متزامن بنفس المفتاح 409. المكافأة المكررة بترجع 409. الواجهة بتبعت مفتاح جديد مع كل submit؛ أي كود إعادة محاولة لازم يعيد استخدام نفس الـ headers.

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

## 0004 حماية قاعدة البيانات (مكافأة واحدة للموظف في الشهر + مفاتيح عدم التكرار)

بيضيف حاجتين: فهرس unique `uq_payroll_bonus_user_month` على `payroll_bonuses` (موظف + شهر)، وجدول `idempotency_keys` (مفتاح لكل مستخدم، صلاحية 24 ساعة).
لو فيه مكافآت مكررة (نفس الموظف ونفس الشهر) في القاعدة، الـ migration بيوقف برسالة واضحة فيها المكررات ومش بيمسح ولا بيغير حاجة. صحّح التكرار بإيدك وشغّله تاني.
الرجوع: `python -m alembic downgrade 0003_payroll_month_locks` بيمسح الفهرس والجدول بس (البيانات نفسها ما بتتأثرش). خد نسخة احتياطية قبل الترقية على بيانات حقيقية.
API: الـ header `Idempotency-Key` اختياري على POST للمدفوعات والمشتريات والاستلام والسلف والمصروفات وcash-out. نفس المفتاح ونفس الطلب بيرجّع الرد المحفوظ (`Idempotent-Replayed: true`)، نفس المفتاح بطلب مختلف 422، وطلب متزامن بنفس المفتاح 409. المكافأة المكررة بترجع 409. الواجهة بتبعت مفتاح جديد مع كل submit؛ أي كود إعادة محاولة لازم يعيد استخدام نفس الـ headers.

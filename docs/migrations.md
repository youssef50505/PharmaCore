# تعديلات قاعدة البيانات (Alembic)

الوضع الحالي: التطبيق بيعمل الجداول الجديدة عند التشغيل (`create_all`) **ومبيغيرش أي جدول موجود**. كل `ALTER` اليدوي اللي كان في `main.py` اتقفل في `0017_close_manual_alters`. أي تعديل جديد على الجداول يتكتب كـ revision.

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
3. تحويل أعمدة الفلوس من Float إلى Numeric اتنفذ في `0011_money_numeric` و`0012_money_numeric_rest` (شوف تحت). سجل الموافقة على التحويل مش جوه الريبو، وأي تعديل جديد على أعمدة الفلوس محتاج موافقة المالك زي الأول.
4. `main.py` مبقاش بيضيف أعمدة ولا فهارس. عند الإقلاع `app/core/schema_guard.py` بيفحص بس: لو قاعدة موجودة ناقصها عمود من الـ models، أو الـ revision فيها مختلف عن الأحدث، التطبيق **بيرفض يشتغل** برسالة واضحة بدل ما يفشل في أول استعلام. الحل: نسخة احتياطية ثم `python -m app.modules.platform.safe_upgrade` (الديسكتوب بيعملها لوحده قبل التشغيل). أي عمود جديد = model + revision، في مكان واحد.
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
`python -m alembic downgrade 0004_one_open_shift_rota_guard` بيمسح الـ index والـ constraint بس. البيانات ما بتتغيرش. أو استرجاع النسخة الاحتياطية.

### اللي اتجرب
- PostgreSQL 16 جديدة: الـ schema فيه الحمايتين، والـ upgrade بعد stamp آمن (idempotent).
- نسخة (`CREATE DATABASE ... TEMPLATE`) من قاعدة قديمة فيها بيانات الديمو وشيفت مفتوح وخانات جدول: الـ upgrade ثم الـ downgrade، عدد الصفوف في الـ 36 جدول متطابق قبل وبعد.
- بيانات تكسر القاعدة: الـ migration وقفت برسالة واضحة، الصفوف والـ `alembic_version` زي ما هم، وبعد التصليح اشتغلت.
- SQLite: نفس سيناريو الشيفتين المفتوحين، والـ upgrade والـ downgrade.
- الاختبارات: `backend/tests/test_db_guards.py` و `test_migrations.py` (رأس واحد `0004_one_open_shift_rota_guard`). كل revision id لازم يكون 32 حرف أو أقل (عمود `alembic_version.version_num`)، وده اتكشف فعلا على PostgreSQL.

## 0007 فرع دفعة المورد النقدية (`0007_supplier_payment_branch`)

قبل كده دفعة المورد النقدية ماكانش ليها فرع، فكانت بتنقص درج **كل** الفروع وتقفيلة اليوم. دلوقتي `supplier_payments.branch_id` (nullable، فيه index) بيحدد الدرج اللي الفلوس خرجت منه.

### قبل التطبيق على بيانات حقيقية
- خد نسخة احتياطية الأول (`python -m app.modules.platform.safe_upgrade` بياخدها لوحده).
- الـ migration بتنسخ الفرع من فرع اللي دفع (`users.branch_id`). لو في دفعة اللي دفعها ملوش فرع، **بتقف قبل أي تغيير** وتطبع أرقام الدفعات، وتغيّر فرع المستخدم وتعيد التشغيل.
- الصفوف القديمة اللي فرعها فاضي (لو اتضافت قبل الـ backfill) بتفضل بتتحسب في كل الفروع لحد ما تتعبّى.

### الرجوع (rollback)
`python -m alembic downgrade 0006_register_missing_fks` بيمسح العمود والـ index. المبالغ والدفعات ما بتتأثرش.

### اللي اتجرب
اختبارات `tests/test_migration_0007.py` على SQLite، وعلى PostgreSQL 16 حقيقي: الإيقاف مع عدم تغيير أي حاجة، الـ backfill، الرجوع ثم الترقية تاني.

## تطبيق الـ migrations في النشر (الطريقة الآمنة)

**التطبيق مش بيشغل Alembic لوحده عند الإقلاع** (لا الـ Docker `CMD` ولا `docker-compose.yml`)، عشان الـ migration ممكن تقف على بيانات قديمة، وعشان أكتر من worker مفروض ما يشغلوش migration مع بعض. التطبيق (`create_all`) بيعمل الجداول الجديدة بس. أي تعديل على جدول موجود (زي 0004) لازم يتطبق بالأمر ده، **مع كل تحديث**:

```bash
# Docker: وقّف الـapi الأول، الترقية بتغيّر جداول مبيعات ومخزون وبتقفلها لحظتها
docker compose stop api
docker compose run --rm api python -m app.modules.platform.safe_upgrade --check   # بيقول فين قاعدة البيانات، ومبيغيرش حاجة
docker compose run --rm api python -m app.modules.platform.safe_upgrade           # نسخة احتياطية ثم upgrade
docker compose up -d --build

# من غير Docker (من فولدر backend)
python -m app.modules.platform.safe_upgrade
```

**المدة المتوقعة (مقيسة على PostgreSQL 16، داتابيز 285MB: 200 ألف فاتورة، 400 ألف سطر، 50 ألف دواء، 100 ألف تشغيلة):**

| الخطوة | الوقت |
| --- | --- |
| `0012_money_numeric_rest` (تحويل أعمدة الفلوس Float→Numeric) | **73 ثانية** |
| `0080_customer_phone_key` | 4.9 ثانية |
| `0067_ledger_base_units` | 1.2 ثانية |
| الباقي (90 revision) | كل واحدة أقل من 0.5 ثانية |
| **المجموع من 0009 لآخر revision** | **~84 ثانية** |
| داتابيز صغيرة (داتا الديمو: 60 فاتورة) | أقل من ثانيتين |

**ليه الـapi لازم يقف:** `0012` بيعمل `ALTER TABLE ... TYPE numeric` على `sales` و`sale_items`، وده بياخد قفل `ACCESS EXCLUSIVE` على الجدول. لو التطبيق لسه شغال وبيع دخل في نفس اللحظة، الترحيل بيتعلق وبعدين **يعمل deadlock ويتفشل** (اتجرب فعلاً: `deadlock detected` بين `ALTER TABLE sale_items` و`UPDATE sale_items`، والترقية رجعت من أولها). عشان كده `safe_upgrade` بقى بيحط `lock_timeout = 10s` ويعيد المحاولة 3 مرات بدل ما يستنى للابد، ولو الصيدلية فضلت شغالة بيقول للمالك بالمصري: «الترقية محتاجة التطبيق يقف دقيقتين».

اللي بيعمله `backend/app/modules/platform/safe_upgrade.py`:
1. لو قاعدة البيانات محدّثة: يقول كده ويخرج (مفيش نسخة احتياطية).
2. قاعدة موجودة وفيها بيانات: **بياخد نسخة احتياطية الأول** في `backups` (نفس نسخة زرار «نسخ احتياطي»، متشفرة لو `PHARMACORE_BACKUP_KEY` متظبط). لو النسخة فشلت بيقف ومبيغيرش حاجة.
3. قاعدة اتعملت بالتطبيق نفسه وعمرها ما اتعلّمت بـ Alembic (حالة أي نشر قديم، وصفحة صحة النظام بتقول لها `not_tracked` يعني "مفيش حاجة معلقة" وده مش حقيقي): بتتعلّم على `0001_baseline` الأول. الـ revisions اللي بعد الـ baseline بتتأكد من الموجود قبل ما تضيف، فده آمن على قاعدة موجودة.
4. بيشغل `alembic upgrade head`. على PostgreSQL الترقية كلها في transaction واحدة. لو revision وقفت (بيانات تكسر قاعدة جديدة) بيطبع الصفوف ويخرج بكود 1 من غير ما يمسح حاجة، والنسخة الاحتياطية هي الرجوع.
5. كود الخروج 0 = اتحدّث أو كان محدّث، 1 = وقف.

## الرجوع بعد ترقية: استرجاع نسخة، مش downgrade

`alembic downgrade` بيرجّع **الـschema** بس، ومش أمان على داتابيز صيدلية شغالة، لثلاث أسباب مقيسة:

1. **27 revision بتشيل عمود في الـupgrade** (زي `0067_ledger_base_units` اللي بيحوّل حركة المخزون للوحدة الأساسية وبيشيل `units_per_box`). الـdowngrade بيرجّع العمود فاضي أو بـdefault، فالبيانات اللي كانت فيه بتضيع.
2. **`0085_line_tax_treatment` بيرفض الرجوع** طالما فيه دواء أو سطر بضريبة غير ضريبة المحل:
   `RuntimeError: Refusing to drop the VAT treatment columns: 20 row(s) carry a treatment that is not the shop rate` — أي صيدلية استخدمت دواء معفى مش هتقدر تنزل تحت 0085 خالص.
3. **`0080_customer_phone_key`** بيرجّع unique index على `customers.phone`، والترقية نفسها سمحت إن أسرة تشترك في رقم واحد؛ فوجود عميلين بنفس الرقم بيمنع الرجوع.

يعني: **الرجوع الآمن = استرجاع النسخة الاحتياطية اللي `safe_upgrade` بياخدها قبل الترقية** (من صفحة الأمان، أو `pg_restore` لملف `.dump`). الـdowngrade يبقى للتحقيقات والتطوير على قاعدة تجريبية بس. الـbaseline (0001) نفسه بيرفض الرجوع: `The baseline cannot be downgraded. Restore a backup instead.`

تنبيه: صفحة صحة النظام (`/api/admin/system-status`) بتقول `pending` لو القاعدة معلّمة ومتأخرة. بعد أول تشغيل للأمر القاعدة بتبقى معلّمة، وبعدها أي revision جديدة بتظهر هناك.

## 0005 حماية قاعدة البيانات (مكافأة واحدة للموظف في الشهر + مفاتيح عدم التكرار)

بيضيف حاجتين: فهرس unique `uq_payroll_bonus_user_month` على `payroll_bonuses` (موظف + شهر)، وجدول `idempotency_keys` (مفتاح لكل مستخدم، صلاحية 24 ساعة).
لو فيه مكافآت مكررة (نفس الموظف ونفس الشهر) في القاعدة، الـ migration بيوقف برسالة واضحة فيها المكررات ومش بيمسح ولا بيغير حاجة. صحّح التكرار بإيدك وشغّله تاني.
الرجوع: `python -m alembic downgrade 0005_bonus_unique_idempotency` بيمسح الفهرس والجدول بس (البيانات نفسها ما بتتأثرش). خد نسخة احتياطية قبل الترقية على بيانات حقيقية.
API: الـ header `Idempotency-Key` اختياري على POST للمدفوعات والمشتريات والاستلام والسلف والمصروفات وcash-out. نفس المفتاح ونفس الطلب بيرجّع الرد المحفوظ (`Idempotent-Replayed: true`)، نفس المفتاح بطلب مختلف 422، وطلب متزامن بنفس المفتاح 409. المكافأة المكررة بترجع 409. الواجهة بتبعت مفتاح جديد مع كل submit؛ أي كود إعادة محاولة لازم يعيد استخدام نفس الـ headers.

## 0009 فهارس البحث (pg_trgm) للأدوية والعملاء

بيعمل extension `pg_trgm` و9 فهارس GIN: الأدوية (الاسم العربي والإنجليزي، البراند، المادة الفعالة، الباركود) والعملاء (الاسمين، التليفون، العنوان). مبيغيرش ولا بيمسح أي بيانات. على SQLite مبيعمل حاجة.
لو السيرفر مفيهوش `pg_trgm` (أو حساب التطبيق مش مسموح له ينشئ extension) الترحيل بيكمّل عادي وبينشئ فهارس btree عادية على نفس الأعمدة، والبحث بيفضل صح وبقى أبطأ على الجداول الكبيرة بس، واللوج بيطلع تحذير بيقول ثبّت postgresql-contrib. يتشغل مرتين من غير مشكلة، ولو الحزمة اتثبتت بعدين الفهرسة العادية بتتشال وبيتبني الـ trigram.
لازم قاعدة البيانات تكون بـ collation يدعم UTF-8 (مثل `C.UTF-8` أو `en_US.UTF-8`)؛ في `C` العادي pg_trgm بيتجاهل الحروف العربية والبحث بيشتغل لكن من غير الفهرس.
الرجوع: `python -m alembic downgrade 0008_cash_out_expense_fk` بيمسح الفهارس بس (الـ extension بيفضل). بناء الفهارس على جداول كبيرة ياخد وقت وبيقفل الكتابة على الجدول لحظتها: خد نسخة احتياطية واعمل الترقية وقت هادي.


## 0011_money_numeric: الفلوس Float إلى Numeric

- 21 عمود فلوس في جداول المرتبات والمالية فقط (`users.salary`، `salary_history`، `shifts`، `shift_handovers`، `employee_advances`، `advance_installments`، `payroll_bonuses`، `expenses`، `cash_out_requests`، `suppliers`، `purchase_orders`، `supplier_payments`، `supplier_credit_notes`): كلها `NUMERIC(14,2)`. جداول الأدوية والمخزون والبيع والعملاء كانت لسه Float وقت 0011 (فريق تاني، شوف [teammate-handoff.md](teammate-handoff.md)) واتحولت بعد كده في 0012. الأعمدة اللي مش فلوس (`leaves.hours`, `overtime_*`, `login_throttle.last_failure`) فضلت Float.
- في الموديلات `Money` و`Price` بـ `asdecimal=False`: الكود وشكل الـ API زي ما هما (أرقام float)، والتخزين والتجميع في SQL بقى دقيق.
- الـ revision بيقرّب القيم لدقة العمود قبل التحويل (فقط ضوضاء زي `12.299999999999999` بتبقى `12.3`)، ويرفض التشغيل لو في قيمة أكبر من المسموح.

**قبل التطبيق على بيانات حقيقية (بالترتيب):**
1. نسخة احتياطية: PostgreSQL `pg_dump -Fc "$DB" > before-0011.dump`، أو من صفحة النسخ الاحتياطي.
2. جرّبه على نسخة: `pg_restore` في قاعدة مؤقتة، وبعدين `python scripts/money_totals.py > before.json` و`python -m alembic upgrade head` و`python scripts/money_totals.py > after.json` و`diff before.json after.json` (لازم يطلع فاضي).
3. التطبيق: `python -m alembic upgrade head` (على قاعدة اتعملت قبل Alembic: `stamp 0010_revoked_tokens` الأول).

**الرجوع (Rollback):** `python -m alembic downgrade 0010_revoked_tokens` بيرجّع الأعمدة Float والقيم زي ما هي (التقريب مش بيرجع، وده مقبول لأنه ضوضاء). ولو في شك: `pg_restore` من نسخة الخطوة 1.

اتجرب: SQLite وPostgreSQL (seed ديمو): الإجماليات قبل وبعد متطابقة، والـ downgrade متطابق مع الأصل، وقاعدة PostgreSQL فاضية بتتبني من الصفر على `head`.

## 0012_money_numeric_rest: باقي أعمدة الفلوس إلى Numeric

- 22 عمود: `medicines` و`medicine_batches` (سعر الشراء والبيع)، `stock_movements.unit_cost`، `purchase_order_items.unit_cost`، `customers.debt_balance`، `sales` (8 أعمدة)، `sale_items` (4)، `sale_returns.refund_amount`، `sale_return_items` (2). الإجماليات `NUMERIC(14,2)` وأسعار الوحدة والتكلفة `NUMERIC(14,4)`. بعد 0011 و0012 مفيش عمود فلوس Float.
- نفس طريقة 0011: بيقرّب لدقة العمود الأول (ضوضاء فقط زي `7.699999999999999` بتبقى `7.7`)، ويرفض التشغيل من غير ما يغير حاجة لو في قيمة أكبر من المسموح.
- قبل بيانات حقيقية: نسخة احتياطية (`pg_dump -Fc "$DB" > before-0012.dump`)، جرّبه على نسخة، وقارن `python scripts/money_totals.py` قبل وبعد (لازم يتطابق).
- الرجوع: `python -m alembic downgrade 0011_money_numeric` (القيم زي ما هي) أو `pg_restore` من النسخة.
- اتجرب: SQLite وPostgreSQL 14 (ديمو، 43 عمود): الإجماليات متطابقة، الرجوع متطابق، الترقية تاني OK، ونسخة `pg_dump`/`pg_restore` متطابقة.

## 0017 قفل الـ ALTER اليدوي (`0017_close_manual_alters`)

بيعمل مرة واحدة كل اللي `main.py` كان بيعمله عند كل تشغيل: الأعمدة الناقصة (51 عمود في 13 جدول) بنفس أنواع الـ models (أعمدة الفلوس `NUMERIC` مش `FLOAT`)، الـ 12 index، الـ unique index لمفتاح الفاتورة ومكافأة الموظف، تحويل `24 Capsules` لعدد حبوب في الشريط (أول مرة بس، لما العمود يتضاف)، ودمج الأدوار القديمة (`cashier` وغيره) في `previous_role`.

- كل خطوة idempotent: اللي موجود صح بيتساب، فتشغيله مرتين أو على قاعدة جديدة مبيغيرش حاجة. مفيش حاجة بتتمسح.
- لو في مكافأتين لنفس (موظف، شهر) بيقف **قبل أي تغيير** برسالة `duplicate`. صلّحهم وشغّل تاني.
- الرجوع: `downgrade 0016_catalog_import` مبيعملش حاجة عن قصد (الأعمدة لازمة للتطبيق ومسحها يضيع بيانات). عكس دمج الأدوار: `UPDATE users SET role = previous_role, previous_role = NULL WHERE previous_role IN ('cashier', 'shift_manager', 'inventory_manager');`
- الاختبار: `backend/tests/test_migration_close_manual_alters.py` (قاعدة قديمة تتحول لشكل الـ models والبيانات تفضل، تشغيل مرتين، قاعدة حديثة متتغيرش، رفض التكرار، وفحص الإقلاع).

## 0022 لقطة الرواتب عند القفل (`payroll_snapshots`)

جدول جديد فقط، لا بيانات اتغيرت ولا اتحذفت. عند قفل شهر بيتخزن صف كل موظف (الساعات والمرتب والمكافأة وخصم السلف) وتقرير الحضور وقسايم المرتب لشهر مقفول بيقروا منه (`locked: true`)، و`live=true` بيحسب من جديد للمقارنة. قفل تاني بعد فك القفل بيكتب نسخة جديدة والقديمة تفضل. شهور اتقفلت قبل الترحيل ملهاش لقطة وتفضل تعرض الأرقام الحية. التراجع: `alembic downgrade 0021_movement_customer_indexes` بيحذف الجدول والأقفال تفضل.

# نظرة على الـ API (API Overview)

كل الـ endpoints تحت `/api`. المصادقة بـ JWT Bearer token من `POST /api/auth/login`. شكل الأخطاء الموحّد وأكوادها في آخر الصفحة. الردود خطأ: 401 (مش مسجل)، 403 (ممنوع للدور أو الفرع)، 409 (تعارض منطقي زي سبب الفرق في الشيفت).

الصلاحيات المختصرة: "أي مستخدم" = أي حساب مسجل دخوله. غير كده مذكور صراحة. اعزل الفروع بيتطبق تلقائيا على أي حد مش `admin` (شوف `docs/security-production.md`).

## المصادقة والنواة (`backend/app/api/core.py` و`operations.py` فيهم الـ routers، والقائمة الكاملة في `backend/app/api/router_registry.py`، والمنطق في `backend/app/modules/*/`)

| Method & Path | الوصف | الصلاحية |
| --- | --- | --- |
| `POST /api/auth/login` | تسجيل الدخول، بيرجع token + الدور + الصفحات المسموحة | عام (مع throttle) |
| `POST /api/auth/change-password` | تغيير كلمة السر | أي مستخدم |
| `GET /api/auth/me` | بيانات المستخدم الحالي وصلاحياته | أي مستخدم |
| `GET /api/dashboard/summary` | ملخص الـ dashboard (الربح للمالك بس). `best_sellers` لفترة الرسم البياني المختارة (14 يوم / 6 أسابيع / 6 شهور) صافي من المرتجعات، والوحدات بأصغر وحدة (`unit`: tablet أو box). `branch_id` غير موجود يرجع 404 `branch_not_found` | أي مستخدم |
| `GET /api/medicines` | قائمة الأدوية، صفحة واحدة: `limit` (افتراضي 100، أقصى 500) و`offset`، وعدد النتائج الكلي في هيدر `X-Total-Count` | أي مستخدم |
| `POST /api/medicines` | إضافة دواء | admin, pharmacist, inventory_manager |
| `PUT /api/medicines/{id}` | تعديل دواء | admin, pharmacist, inventory_manager |
| `DELETE /api/medicines/{id}` | حذف دواء | admin, inventory_manager |
| `GET /api/medicines/barcode/{barcode}` | بحث بالباركود | أي مستخدم |
| `GET /api/medicines/export/csv` | تصدير CSV | أي مستخدم |
| `POST /api/medicines/import/csv` | استيراد CSV | admin, pharmacist, inventory_manager |
| `POST /api/medicines/batches` | إضافة تشغيلة (batch) | admin, pharmacist, inventory_manager |
| `GET /api/medicines/{id}/history` | حركة الدواء | أي مستخدم |
| `GET/PUT/DELETE /api/medicines/{id}/image` | صورة الدواء | قراءة: أي مستخدم، تعديل/حذف: admin, pharmacist, inventory_manager |
| `POST /api/sales` | بيع جديد (FEFO، خصومات بحدود الدور، idempotency) — يتطلب شيفت مفتوح للفرع | أي مستخدم مع شيفت مفتوح |
| `GET /api/sales` | قائمة المبيعات | أي مستخدم |
| `GET /api/sales/line-price` | سعر الوحدة اللي هيتحصّل فعلاً لبند معيّن (نفس تخصيص FEFO ونفس تقريب السيرفر) — الكاشير بياخد السعر منه بدل ما يحسب بنفسه | admin, pharmacist, cashier, shift_manager |
| `POST /api/sales/{id}/refund` | مرتجع للفاتورة كلها (الطريقة القديمة) — **مفيش جسم جزئي**: أي مفتاح غير `reason` بيترفض 422 بالاسم، والـ`reason` بيتسجل في الـaudit؛ المرتجع الجزئي مكانه `/returns` | admin, pharmacist |
| `POST /api/sales/{sale_id}/returns` | مرتجع جزئي: كميات لكل بند مع معاينة المبلغ قبل التأكيد | admin, pharmacist, cashier |
| `POST /api/sales/{sale_id}/return-preview` | تقسيم المرتجع قبل تسجيله بنفس حساب التسجيل (حصة التأمين، إلغاء المديونية، الصافي للعميل) — قراءة فقط، مفيش كتابة | admin, pharmacist, cashier |
| `POST /api/returns` | مرتجع بدون ربط بفاتورة: الكمية والقيمة لا تتجاوزان صافي المبيعات السابقة لنفس الدواء والفرع؛ والمبالغ فوق حد اعتماد الدرج تتطلب تنفيذ المالك | admin, pharmacist, cashier |
| `GET /api/returns` | قائمة المرتجعات | admin, pharmacist, cashier |
| `GET /api/sales/{id}/receipt/pdf` | إيصال PDF | أي مستخدم |
| `POST /api/held-invoices` | تعليق فاتورة (سلة محفوظة عند الكاشير): لا تحجز مخزون ولا تلمس الدرج أو الدفاتر، والسعر يتحقق تاني عند الاستكمال | admin, pharmacist, cashier, shift_manager |
| `GET /api/held-invoices` | الفواتير المعلقة: فرع المستخدم، والمالك بيشوف كل الفروع. فلتر `branch_id` و`shift_id` | أي مستخدم |
| `POST /api/held-invoices/{id}/resume` | استكمال فاتورة معلقة: ترجع السلة بأسعار النهارده مع بيان السطور اللي سعرها اتغيّر | admin, pharmacist, cashier, shift_manager |
| `POST /api/held-invoices/{id}/discard` | إلغاء فاتورة معلقة مع سبب إلزامي، والسبب بيتسجل في سجل التدقيق | admin, pharmacist, cashier, shift_manager |

## العمليات (`api/operations.py`)

| Method & Path | الوصف | الصلاحية |
| --- | --- | --- |
| `GET /api/inventory/overview` | نظرة المخزون والتقييم | أي مستخدم (التقييم بالتكلفة للمالك بس) |
| `POST /api/inventory/adjust` | تسوية/تالف | admin, pharmacist, inventory_manager |
| `POST /api/inventory/stocktake` | جرد فعلي | admin, pharmacist, inventory_manager |
| `GET /api/expirations` | الصلاحيات (منتهي/حرج/تحذير/آمن). فلاتر: `branch_id`، `days` (0–3650)، `limit` (أقصى 1000) و`offset`، والعدد الكلي في هيدر `X-Total-Count`. مع `limit`/`offset` الـ `buckets` بتحمل الصفحة المرجّعة بس، لكن الـ `counts` بتغطي كل المجموعة المفلترة زي `X-Total-Count` بالظبط. `buckets.disposed_or_returned` موجود في الشكل لكن عمليًا فاضي (التشغيلات المعدمة/المرتجعة كميتها صفر فبتتفلتر) | أي مستخدم مُمنح الصفحة |
| `POST /api/expirations/{batch_id}/action` | إتلاف أو رجوع للمورد (`action=dispose|return_supplier`، `reason` اختياري). الإتلاف بيسجّل مصروف damage_loss؛ الرجوع للمورد بيصدر إشعار دائن بكامل قيمة التشغيلة (زي `POST /api/suppliers/{id}/returns`) — بيتخصم من الرصيد بحد المتبقي علينا والزيادة بتفضل كريديت غير مخصص | admin, pharmacist, inventory_manager |
| `GET /api/suppliers` | قائمة الموردين (`include_inactive=true` للمدير ومدير المخزون بس). كل صف فيه `etag` | أي مستخدم مُمنح صفحة الموردين |
| `POST /api/suppliers` | إضافة مورد (نفس الاسم إنجليزي وعربي لمورد موجود يرجّع 409 `supplier_name_taken`). بيرجّع صف المورد بالـ `etag` زي القائمة والتعديل | admin, inventory_manager |
| `PUT /api/suppliers/{id}` | تعديل مورد (`If-Match` بالـ `etag`). الحقل إما يتساب برا الطلب أو يتبعت بقيمة، و`null` صريح بيرجّع 422. إعادة التسمية لاسم مورد موجود يرجّع 409 `supplier_name_taken` | admin, inventory_manager |
| `POST /api/suppliers/{id}/deactivate` | إيقاف مورد (مرفوض لو عليه رصيد) | admin, inventory_manager |
| `POST /api/suppliers/{id}/reactivate` | إعادة تفعيل مورد | admin, inventory_manager |
| `GET /api/suppliers/{id}/payments` | سجل دفعات المورد | أي مستخدم مُمنح صفحة الموردين |
| `GET /api/suppliers/{id}/statement` | كشف حساب مورد (مشتريات/دفعات/رصيد) | أي مستخدم مُمنح صفحة الموردين |
| `GET /api/suppliers/{id}/price-history` | تاريخ أسعار المورد (`medicine_id` اختياري، آخر 300 سطر) | أي مستخدم مُمنح صفحة الموردين |
| `GET /api/purchases/payables-aging` | مستحقات الموردين بالتأخير (فلوس الموردين للمالك بس) | admin |
| `POST /api/suppliers/payments` | تسجيل دفعة لمورد (فلوس الموردين للمالك بس). `payment_method` لحد 40 حرف و`reference_no` لحد 80 و`notes` لحد 255، وغير كده 422 | admin |
| `GET /api/purchases` | أوامر الشراء، الأحدث الأول، صفحة واحدة: `limit` (افتراضي 200، من 1 لـ 1000) و`offset` و`branch_id` و`status` (قائمة بفواصل زي `pending,partial`)، والعدد الكلي في هيدر `X-Total-Count` | أي مستخدم مُمنح صفحة الموردين |
| `POST /api/purchases/{id}/approve` | موافقة المالك على أمر شراء فوق حد الموافقة (`po_approval_limit`) قبل الاستلام | admin |
| `POST /api/purchases` | إنشاء أمر شراء | can_purchase (شوف الأدوار) |
| `POST /api/purchases/{id}/receive` | استلام أمر شراء كتشغيلات FEFO | can_purchase |
| `POST /api/purchases/{id}/cancel` | إلغاء أمر شراء | admin, inventory_manager |
| `GET/PUT /api/suppliers/{id}/prices`، `DELETE /api/suppliers/{id}/prices/{medicine_id}` | قائمة أسعار المورد | admin, pharmacist, inventory_manager |
| `GET /api/purchases/price-compare?medicine_id=` | مقارنة أسعار الموردين لدواء | admin, pharmacist, inventory_manager |
| `GET/POST/PUT /api/customers...` | العملاء والمرضى (الملاحظات السرية محمية بالدور) | أي مستخدم |
| `GET/POST/PUT /api/drivers...` | السائقون | أي مستخدم |

`can_purchase` = admin, shift_manager, pharmacist, inventory_manager، والـ assistant لو إعداد `assistant_can_purchase` شغال.

## الإدارة (`modules/finance/api/finance_api.py`، `modules/hr/api/`، `modules/inventory/api/branches.py`، `modules/analytics/api/reports.py`، `modules/platform/api/`)

| Method & Path | الوصف | الصلاحية |
| --- | --- | --- |
| `GET /api/finance/summary` | P&L: إيراد، COGS، مصروفات، صافي ربح، مرتبات، حركة كاش | admin |
| `POST/PUT/DELETE /api/finance/expenses...` | تسجيل/تعديل/حذف مصروف (مع audit) | admin |
| `GET /api/users` | قائمة الموظفين | admin, shift_manager |
| `PUT /api/users/{id}/permissions` | صلاحيات إضافية/ممنوعة لموظف | حق manage_staff |
| `GET /api/reports/employee-sales` | تقرير مبيعات الموظفين | حق view_staff |
| `POST /api/users` | إضافة موظف | admin |
| `PUT /api/users/{id}` | تعديل/تعطيل موظف | admin |
| `GET /api/attendance` | سجل الحضور | أي مستخدم (المحتوى حسب الدور) |
| `GET /api/attendance/me` | حضوري أنا | أي مستخدم |
| `POST /api/attendance/toggle` | check-in / check-out | أي مستخدم |
| `GET /api/attendance/report` | تقرير حضور شهري: ساعات، تأخير، انصراف مبكر، غياب (`month=YYYY-MM`، سماحية `grace` بالدقائق) | أي مستخدم (المالك: كل الفروع، مدير الشيفت: فرعه) |
| `GET /api/reports/analytics` | تقارير تحليلية | admin, pharmacist, inventory_manager |
| `GET /api/reports/export` | تصدير PDF/Excel | admin, pharmacist, inventory_manager |
| `GET /api/notifications` + قراءة | التنبيهات | أي مستخدم |
| `GET /api/branches` | قائمة الفروع | أي مستخدم |
| `POST /api/branches` | إضافة فرع | admin |
| `GET/POST /api/branches/transfers` | تحويلات مخزون بين الفروع (FEFO) | عرض: أي مستخدم، إنشاء: admin, inventory_manager, pharmacist |
| `GET /api/security/audit-logs` | سجل التدقيق (فلاتر: `group`, `username`, نص، فترة، خطورة، `before_id`) | admin |
| `GET/POST /api/security/backups...` | النسخ الاحتياطي والاسترجاع والتحميل | admin |
| `GET /api/settings` | إعدادات الصيدلية | أي مستخدم |
| `PUT /api/settings` | تعديل الإعدادات | admin |

## الجلسات والجهاز المشترك (sessions + auth)

شغالة بس لما `shared_device_mode` يكون مفعّل. التفاصيل الكاملة في `docs/shared-device-sessions-contract.md` والمرجع `docs/architecture/shared-device-mode.md`.

| Method & Path | الوصف | الصلاحية |
| --- | --- | --- |
| `POST /api/auth/login` | الدخول بيفتح جلسة شغل وبيرجع `session` مع الـ token | عام (مع throttle) |
| `POST /api/auth/logout` | قفل الجلسة الحالية (انصراف) | أي مستخدم |
| `POST /api/auth/switch` | تبديل سريع لمستخدم تاني على نفس الجهاز (PIN/كلمة سر + rate limit) | عام على الجهاز |
| `PUT /api/auth/pin` + `DELETE /api/auth/pin/{user_id}` | تعيين/حذف الـ PIN | المستخدم نفسه / المالك |
| `GET /api/auth/switch-roster` | قائمة المستخدمين اللي يتبدلوا على الجهاز | عام على الجهاز |
| `POST /api/sessions/heartbeat` | تحديث آخر نشاط (كل ~30 ثانية من الواجهة) | أي مستخدم |
| `POST /api/sessions/lock` + `/unlock` | قفل/فتح الجلسة (الخمول أو يدوي) | أي مستخدم |
| `GET /api/sessions/current` | مين شغال دلوقتي (المحتوى حسب الدور) | أي مستخدم |
| `GET /api/sessions` | سجل الجلسات بالساعات (المالك الكل، مدير الشيفت فرعه، الباقي نفسه بس) | أي مستخدم |
| `POST /api/sessions/{id}/correct` | تصحيح نهاية جلسة منسية بوقت محدد (متسجل في الـ audit) | admin, shift_manager |

## الشيفتات (shifts.py)

شوف `docs/architecture/shifts-and-drawer.md` للتفاصيل الكاملة.

| Method & Path | الوصف | الصلاحية |
| --- | --- | --- |
| `GET /api/shifts/current` | الشيفت المفتوح | أي مستخدم (الأرقام حسب الدور) |
| `POST /api/shifts/open` | فتح | admin, shift_manager, pharmacist |
| `POST /api/shifts/{id}/close` | قفل (blind) | admin, shift_manager, pharmacist |
| `GET /api/shifts` | السجل | أي مستخدم |
| `POST /api/shifts/{id}/reopen` | إعادة فتح بسبب مكتوب. 409 `period_closed` لو الوردية اتفتحت في شهر مقفول في الدفاتر (والتصحيح على وردية الشهر ده بيترفض بنفس الكود) | admin بس |
| `GET /api/registers` | دروج الكاش في الفرع، وكل درج والشيفت المفتوح عليه | أي مستخدم |
| `POST /api/registers` | إضافة درج كاش للفرع (اسم) | admin بس |

## صحة النظام

| Method & Path | الوصف |
| --- | --- |
| `GET /api/health` | فحص حالة بسيط من غير مصادقة |

## إضافات لاحقة (#42 - #80)

| Method & Path | الوصف | الصلاحية |
| --- | --- | --- |
| `POST/GET/DELETE /api/leaves` | سجل الإجازات | حق `view_staff` / `manage_staff` |
| `PUT /api/attendance/{id}` | تصحيح حضور/انصراف مسجل (مع audit) | `manage_staff` |
| `GET /api/attendance/daily` / `review` | ساعات كل شخص يوميا، ومراجعة تسجيلات الخروج المنسية | حسب الدور |
| `GET /api/reports/branch-comparison` | مقارنة الفروع | admin |
| `GET /api/reports/analytics` | بيقبل `date_from` و `date_to` ويرجع مقارنة بالفترة السابقة | admin, pharmacist, inventory_manager |
| `GET /api/reports/export` | `report_type` بقى فيه `attendance`, `purchases`, `daily_profit`, `payables_aging`، و `lang=ar|en` | حسب النوع |
| `POST /api/suppliers/{id}/returns` | مرتجع لمورد بإشعار دائن. `reason` مطلوب وبيتقص، ومسافات بس بترجّع 422 (فلوس الموردين للمالك بس) | admin |
| `GET /api/suppliers/{id}/returnable-batches` | التشغيلات اللي ينفع ترجع للمورد | admin, inventory_manager |
| `POST /api/shifts/{id}/handover` | تسليم الدرج (blind) | المسؤول عن الشيفت |
| `PUT /api/auth/pin` / `GET /api/auth/switch-roster` / `POST /api/auth/switch` | PIN وتبديل المستخدم السريع | أي مستخدم |
| `POST /api/security/restore/{filename}` | لازم body فيه `confirm` باسم الملف | admin |

## إضافات (#81 - #155)

| Method & Path | الوصف | الصلاحية |
| --- | --- | --- |
| `POST /api/auth/logout` | إنهاء جلسة العمل | أي مستخدم |
| `/api/sessions/{heartbeat,lock,unlock,current,close}` و `GET /api/sessions` | جلسات العمل (وضع الجهاز المشترك) | أي مستخدم |
| `GET /api/attendance/on-now` | مين شغال دلوقتي | `view_staff` |
| `GET /api/reports/expiry-by-branch` | قيمة المنتهي والقريب من الانتهاء لكل فرع | admin, inventory_manager |
| `GET /api/security/audit-logs/export` | تصدير سجل التدقيق CSV/Excel (وفلتر `branch_id`, `session_id`) | admin |
| `GET/PUT /api/notifications/preferences` | كتم أنواع تنبيهات لنفسك | أي مستخدم |
| `/api/advances` | سلف الموظفين وأقساطها | admin |
| `POST /api/advances` | سلفة جديدة: `user_id, amount, advance_date, installments, note, payment_method` (كاش أو تحويل بنكي، الافتراضي كاش). بتتسجل في الدفاتر يوم تاريخها: مدين 1300 سلف الموظفين ودائن الخزنة أو البنك. 409 `period_closed` لو الشهر ده مقفول | admin |
| `report_type=notifications` في `/api/reports/export` | تصدير سجل التنبيهات | حسب الدور والفرع |

ملاحظات: أخطاء 401 ممكن تكون `session_locked` (الشاشة مقفولة، ما تمسحش الـ token) أو `session_closed`. كتابة من شاشة مستخدم قديم بترجع 409 `active_user_mismatch`.

## إضافات (#157 - #207)

| Method & Path | الوصف | الصلاحية |
| --- | --- | --- |
| `GET /api/security/role-matrix` | مصفوفة الأدوار والصفحات والقدرات من القواعد الحية | admin |
| `POST /api/advances/settle` | تسوية أقساط السلف بعد المرتبات (`period`)؛ في شهر مقفل يُسترد حتى حد الأجر + البونص فقط وينتقل الباقي إلى نهاية الجدول (#447) | admin |
| `GET/POST /api/rota`، `PUT/DELETE /api/rota/{id}` | جدول المناوبات الأسبوعي (تداخل = 409) | admin |
| `GET /api/rota/mine` | مناوباتي | أي مستخدم |
| `GET /api/branches/transfers` | بيرجع تحويلات فرع المستخدم بس لغير المالك | أي مستخدم |
| `GET /api/health` | بيفحص قاعدة البيانات فعلا | عام |

أخطاء 422 بترجع `detail` نص عربي و`errors` (الحقل، النوع، الرسالة). ومن #326: هيدر `Accept-Language: ar|en` بيختار لغة `detail` في راوترات المالك لكل طلب (الواجهة بتبعته حسب لغة التطبيق) — التفاصيل في `docs/architecture/backend-i18n-handoff.md`.

## إضافات (#208 - #254)

| Method & Path | الوصف | الصلاحية |
| --- | --- | --- |
| `GET /api/setup/state` / `POST /api/setup/bootstrap` | معالج الإعداد الأول (مرة واحدة على قاعدة فاضية) | عام |
| `POST /api/admin/reset-demo-data` | استعادة بيانات الديمو (403 لو الديمو مقفول) | admin |
| `PUT /api/payroll/bonus` | بونص شهري يدوي | admin |
| `GET /api/payroll/payslips` | قسيمة مرتب PDF أو `fmt=xlsx` | admin |
| `GET /api/users/{id}/salary-history` | تاريخ المرتب | admin |
| `POST /api/rota/copy` / `POST /api/rota/sync-weekly-off` / `GET /api/rota/compare` | نسخ الجدول، مزامنة يوم الراحة، الجدول مقابل الفعلي | admin |
| `POST /api/shifts/{id}/cash-out`, `GET .../cash-out-requests` | مصروف من الدرج وطلبات الموافقة | أي دور شغال |
| `POST /api/cash-out-requests/{id}/approve` / `reject`، `DELETE /api/cash-out-requests/{id}` | موافقة/رفض/إلغاء | admin، والطالب يلغي طلبه |
| `GET /api/shifts/{id}/summary` | ملخص قفل A4 (شيفت مقفول) | admin |
| `GET /api/finance/daily-closing` (+ `/export`) | إقفال اليوم | admin |
| `GET /api/reports/profit-loss` (+ `/export`) | أرباح وخسائر شهرية | admin |
| `GET /api/reports/vat?month=&branch_id=` | تقرير ضريبة القيمة المضافة الشهري (مبيعات خاضعة، ضريبة محصلة، ضريبة مرتجعات يوم المرتجع، الصافي، صف لكل يوم). ضريبة المشتريات غير مسجلة | admin |
| `GET /api/ledger/accounts` | دليل الحسابات الثابت (كود، اسم عربي وإنجليزي، نوع) | admin |
| `GET /api/ledger/journal?date_from=&date_to=&branch_id=` | قيود يومية متوازنة مشتقة من المبيعات والمرتجعات واستلام البضاعة ودفعات الموردين وإشعارات الدائن والمصروفات (قراءة فقط، كل قيد يذكر مصدره) | admin |
| `GET /api/ledger/trial-balance?date_from=&date_to=&branch_id=` | ميزان المراجعة: مدين ودائن لكل حساب، `balanced`، `net_income`. الأرصدة الافتتاحية تدخل من `/api/ledger/opening-balances` (`opening_balances_recorded`, `opening_as_of`; `opening_included` is true when they fall inside the period and the view is shop-wide) | admin |
| `GET /api/ledger/opening-balances` | الأرصدة الافتتاحية المعمول بها (`recorded=false` لو لم تُدخل) | admin |
| `PUT /api/ledger/opening-balances` | المالك يدخل ما كان عند الصيدلية يوم البداية: `as_of, cash, bank, inventory, receivables, insurance_receivables, payables, note`. كل حفظ نسخة جديدة والقديمة تبقى | admin |
| `GET/POST /api/ledger/opening-balances/parties` | الرصيد الافتتاحي لكل مورد (اللي علينا) ولكل عميل (اللي علينا). POST: `as_of`, `suppliers:[{id,amount}]`, `customers:[{id,amount}]`, `already_in_balance` (لدين اتكتب بإيد على كارت العميل قبل كده). بيتكرر بأمان: نفس المبلغ بيتخطى، مبلغ مختلف 409 `opening_already_recorded` ومفيش حاجة بتتحفظ. بيزوّد رصيد المورد/العميل وإجمالي 2000/1100 فالمطابقة تقفل | admin |
| `POST /api/ledger/opening-balances/parties/correct` | تعديل رصيد افتتاحي متسجل: `kind, party_id, amount, reason` (السبب مطلوب). بيتسجل في سجل المراجعة كتحذير بالمبلغ القديم والجديد | admin |
| `GET /api/ledger/balance-sheet?as_of=` | الميزانية في يوم (الافتراضي اليوم) للمحل كله: أصول، التزامات (الموردين وضريبة القيمة المضافة)، حقوق ملكية (افتتاحي + ربح منذ البداية)، `balanced`. `opening_balances_recorded` بيقول إن الرصيد الافتتاحي داخل في الميزانية دي، و`opening_as_of` تاريخه، و`before_opening` بيقول إن اليوم المطلوب قبل تاريخ الافتتاح: ساعتها الميزانية بتعرض القيود لحد اليوم ده وبتستثني الرصيد الافتتاحي، و`warnings` بتقولها بالنص | admin |
| `GET /api/ledger/statutory-dues` | اللي لسه مستحق للتأمينات والضرائب: 2200 التأمينات المحتجزة من الموظف، 2210 الضريبة المحتجزة، 2220 حصة الشركة، وإجمالي، وآخر التوريدات | admin |
| `POST /api/ledger/statutory-dues/settlements` | توريد للهيئة: `amount, authority, insurance_amount, tax_amount, employer_amount, payment_method, reference_no, notes, branch_id, paid_on`. الجهة بتتحدد بواحدة من تلات طرق: (١) التلاتة `*_amount` متعطيين → بيتقفل كل حساب بحصته بالظبط، ومجموعهم لازم يساوي `amount` وإلا 409 `settlement_split_mismatch`؛ (٢) `amount` لوحده ومعاه `authority` (`insurance` أو `tax` أو `employer`) → المبلغ كله على الحساب ده (2200 أو 2210 أو 2220) وما بيلمسش التانيين؛ (٣) `amount` لوحده من غير جهة → لو جهة واحدة عليها مستحق المبلغ بيروح لها، ولو أكتر من جهة عليها مستحق → 409 `settlement_split_required` ومعاه المستحق على كل جهة. ومش أكتر من اللي الحساب لسه مدين بيه، والدفتر بيسجل مدين للحسابات دي ودائن للخزنة أو البنك في يوم حركة الفلوس، فمش بيتحمّل على الربح والخسارة تاني. 409 `period_closed` لو الشهر مقفول، 400 `settlement_exceeds_balance` لو المبلغ أكبر من مستحق الجهة، 400 `no_statutory_dues` لو مفيش حاجة متبقية عليها | admin |
| `GET /api/ledger/cash-flow?date_from=&date_to=&branch_id=` | حركة الخزنة والبنك في الفترة: سطر لكل مصدر (مبيعات، مرتجعات، دفعات موردين، مصروفات، افتتاحي)، الرصيد الافتتاحي والختامي (`opening_known=false` مع فلتر فرع) | admin |
| `GET /api/ledger/reconciliation?as_of=` | مطابقة الدفتر مع السجلات: رصيد الموردين في الدفتر مقابل مجموع مستحقات الموردين (`receivables` للعملاء و`insurance` للشركات بنفس الشكل؛ `payables.difference`, `matches`) وهل الميزانية متوازنة | admin |
| `GET /api/ledger/periods` | الشهور المقفولة محاسبيًا (الأحدث أول) مع أرقام الشهر وقت القفل | admin |
| `POST /api/ledger/periods/{month}/close` | قفل شهر انتهى (`YYYY-MM`): المصروفات المؤرخة فيه تتجمد (409 `period_closed`). 409 `month_not_finished` قبل ما الشهر يخلص، و409 `period_already_closed`، و409 `period_close_open_shift` لو في وردية لسه مفتوحة من الشهر ده أو قبله | admin |
| `POST /api/ledger/periods/{month}/reopen` | فتح شهر مقفول، السبب مطلوب (400 `period_reopen_reason_required`)، 404 `period_not_closed`، ويتسجل في سجل المراجعة | admin |
| `GET /api/kpi/owner` | مؤشرات المالك | admin |
| `PATCH /api/branches/{id}` / `GET /api/branches/{id}/overview` | تعديل/إيقاف فرع، ونظرة عامة. التعديل بيقبل `If-Match` ويرجع 412 لو الفرع اتغيّر من حد تاني (`docs/architecture/concurrency-lost-updates.md`) | admin |

## إضافات (#255 - )

| Method & Path | الوصف | الصلاحية |
| --- | --- | --- |
| `GET /api/kpi/owner-digest` | موجز المالك اليومي/الأسبوعي: مبيعات ومقارنة، فرق الدرج، نواقص، صلاحيات، موافقات معلقة (`period=daily|weekly`) | admin |
| `GET /api/admin/system-status` | صحة النظام: حجم القاعدة، آخر نسخة احتياطية، أخطاء آخر 24 ساعة، حالة الـ migrations | admin |
| `GET /api/admin/diagnostics` | ملف JSON واحد للدعم الفني: إصدارات، إعدادات من غير أسرار، آخر نسخة احتياطية، آخر أخطاء السيرفر، ملخص فحص سلامة البيانات (docs/operations/diagnostics-bundle.md) | admin |
| `GET /api/admin/first-day` | قايمة تجهيز أول يوم للمالك (كلمة السر، مفتاح التشفير، نسخة احتياطية، فحص الاسترجاع، الفروع، الموظفين). قراءة فقط (docs/operations/go-live-readiness.md) | admin |
| `GET /api/admin/data-integrity` | فحص سلامة البيانات (قراءة فقط): يرجّع أعداد وأمثلة IDs للصفوف المشبوهة | admin |
| `GET /api/admin/export/full` | تصدير كل البيانات ZIP (CSV + manifest)، الاستيراد بسكريبت `backend/scripts/import_export_zip.py` | admin |
| `GET /api/payroll/locks` | الشهور المقفولة (شهر، وقت القفل، مين قفله، ملاحظة) | admin |
| `GET /api/payroll/run?month=` | صافي مرتب كل موظف من اللقطة المثبتة وقت القفل وهل اتدفع. 409 `payroll_month_not_locked` لو الشهر مش مقفول | admin |
| `POST /api/payroll/run` | دفع مرتبات شهر مقفول: `month, payment_method`. مصروف `salaries` لكل موظف مؤرخ آخر يوم في الشهر (الربح والخسارة والدفتر بيشوفوه)، والدفتر بيسجل الأجر كله: مدين 6100 بالإجمالي، دائن الخزنة أو البنك بالصافي، ودائن 2200 تأمينات و2210 ضرائب و1300 سلف باللي اتخصم. وبيستحق كمان حصة الشركة في التأمينات: مدين 6150 ودائن 2220، من نسبة الموظف أو نسبة الإعدادات، واللي مش متحدد له نسبة بيظهر في `insurance_employer_missing`. بيتكرر بأمان (اللي اتدفع بيتخطى). 409 `period_closed` لو الشهر مقفول في الدفاتر | admin |
| `POST /api/payroll/lock` | قفل شهر رواتب خلص: 409 `month_not_finished` للشهر الحالي أو اللي جاي، و409 `payroll_month_locked` لو مقفول قبله | admin |
| `POST /api/payroll/unlock` | فتح شهر مقفول بسبب مكتوب إجباري (422 `reason_required`، و404 `not_locked`) | admin |

## إضافات لم تكن موثّقة (راجعتها مقابل الكود)

الجدول ده بيغطي المسارات الموجودة في الـ OpenAPI وما كانتش مذكورة فوق. الصلاحية مأخوذة من الكود نفسه (`backend/app/routers/`).

| Method & Path | الوصف | الصلاحية |
| --- | --- | --- |
| `GET /api/advances/balances` | المتبقي على كل موظف عليه سلفة نشطة | admin |
| `POST /api/advances/{advance_id}/cancel` | إلغاء سلفة | admin |
| `POST /api/advances/{advance_id}/skip` | تأجيل قسط | admin |
| `GET /api/attendance/review` | الجلسات اللي النظام قفلها كنسيان تسجيل خروج، لتصحيحها | حق view_staff |
| `POST /api/cash-out-requests/{request_id}/reject` | رفض طلب دفعة من الدرج (المالك بس يقرر) | admin |
| `GET /api/shifts/{shift_id}/cash-out-requests` | طلبات الدفع من درج الشيفت | أي مستخدم |
| `DELETE /api/shifts/{shift_id}/cash-out/{expense_id}` | إلغاء دفعة درج والشيفت لسه مفتوح | اللي سجّلها أو المالك |
| `PUT /api/customers/{customer_id}` | تعديل عميل (`If-Match`؛ رصيد الدين للمالك والصيدلي بس) | أي مستخدم (الدين: admin, pharmacist) |
| `GET /api/customers/{customer_id}/purchases` | مشتريات عميل | أي مستخدم |
| `PUT /api/drivers/{driver_id}` | تعديل سائق | admin, pharmacist |
| `POST /api/drivers/sync` | تحديث السائقين من موظفي التوصيل (القائمة GET لا تكتب) | أي مستخدم |
| `GET /api/finance/expenses` | كل مصروفات الفترة (نفس فلاتر الملخص، الأحدث أولاً)؛ الملخص بيرجّع أحدث 100 + `expenses_count`، وتصدير CSV بيستخدم ده | حق finance |
| `PUT/DELETE /api/finance/expenses/{expense_id}` | تعديل/حذف مصروف (`If-Match` على التعديل) | حق finance |
| `GET /api/finance/daily-closing/export` | تصدير تقفيل اليوم (محكوم بحد التصدير) | admin |
| `DELETE /api/leaves/{leave_id}` | حذف إجازة | حق manage_staff |
| `POST /api/notifications/read-all` و `POST /api/notifications/{notif_id}/read` | تعليم التنبيهات كمقروءة | أي مستخدم |
| `POST /api/notifications/scan` | تشغيل قواعد التنبيه دلوقتي (نواقص، صلاحية، مستحقات، فرق درج) | admin, pharmacist, inventory_manager |
| `GET /api/reports/product-movement` | الأكتر مبيعا والراكد في آخر N يوم (`days`، `limit`، `branch_id`) | admin, pharmacist, inventory_manager |
| `GET /api/reports/profit-loss/export` | تصدير الأرباح والخسائر PDF/Excel (محكوم بحد التصدير) | نفس صلاحية التقرير نفسه |
| `POST /api/security/backup` | إنشاء نسخة احتياطية | admin |
| `GET /api/security/backup/download/{filename}` | تحميل نسخة | admin |
| `POST /api/security/restore/{filename}/dry-run` | فحص نسخة كما لو هتتسترجع، من غير ما يتلمس الداتا الحية | admin |
| `POST /api/sessions/unlock` | نفس الشخص يفتح جلسة مقفولة بالـ token القديم + كلمة السر/PIN ويطلع بجلسة جديدة | صاحب الجلسة |
| `GET /api/suppliers/{supplier_id}/credit-notes` | إشعارات دائن المورد (فلوس الموردين للمالك بس) | admin |
| `GET /api/inventory/stock-ledger` | دفتر حركة المخزون لكل صنف: رصيد أول المدة، وارد/منصرف حسب نوع الحركة، ورصيد آخر المدة، ولو المدة بتنتهي النهارده الكمية الحالية على الأرفف والفرق معاها (فلاتر: `branch_id`, `medicine_id`, `date_from`, `date_to`, `q`؛ الافتراضي الشهر الحالي؛ 400 `date_range_invalid` لو البداية بعد النهاية، 400 `date_range_too_long` لو المدة أكتر من سنتين). كميات بس، من غير أرقام تكلفة | admin, pharmacist, inventory_manager + صفحة stockledger |
| `GET /api/inventory/stock-ledger/export` | نفس كارت الصنف كملف CSV للتحميل (UTF-8 مع BOM ورؤوس أعمدة عربية)، كل أصناف المدة من غير paging | admin, pharmacist, inventory_manager + صفحة stockledger |
| `GET /api/controlled/register` | سجل المواد المخدرة والخاضعة للرقابة: كل حركة مع الرصيد بعدها، وحركات البيع فيها بيانات الروشتة والمريض والطبيب (فلاتر: `branch_id`, `medicine_id`, `date_from`, `date_to`, `missing_only` لمبيعات بدون روشتة بس؛ 400 `date_range_invalid` لو البداية بعد النهاية، 400 `date_range_too_long` لو المدة أكتر من سنتين). الرقم القومي للمريض متخفي (آخر 4 أرقام) لـ inventory_manager | admin, pharmacist, inventory_manager |
| `GET /api/controlled/register/export` | نفس السجل كملف CSV للمفتشين (UTF-8 مع BOM ورؤوس عربية/إنجليزية حسب `lang`، كل حركات المدة من غير paging، نفس تخفية الرقم القومي)، والتصدير نفسه بينكتب في سجل التدقيق | admin, pharmacist, inventory_manager |
| `GET /api/transfers/in-transit` | التحويلات اللي في الطريق (غير المالك بيشوف تحويلات فرعه بس، مصدر أو وجهة) | admin, pharmacist, inventory_manager |
| `POST /api/transfers/ship` | شحن تحويل: خصم FEFO من رفوف فرع المصدر فورًا ورقم `TR-السنة-تسلسل`؛ 400 `transfer_same_branch` / `stock_insufficient`. `unit`: `box` (الافتراضي) أو `tablet` للأقراص السايبة اللي فاضلة من علبة مفتوحة، والكمية بتتقرا بالوحدة اللي بعتها | admin, pharmacist, inventory_manager (من فرعه بس) |
| `POST /api/transfers/{transfer_id}/receive` | تأكيد الاستلام: الوحدات تنزل على رفوف فرع الوجهة؛ 400 `transfer_not_in_transit` لو مش في الطريق | admin, pharmacist, inventory_manager (فرع الوجهة بس) |
| `POST /api/transfers/{transfer_id}/cancel` | إلغاء تحويل في الطريق وترجع الوحدات لرفوف فرع المصدر | admin, pharmacist, inventory_manager (فرع المصدر بس) |

## شكل الخطأ الموحّد وأكواد الأخطاء (Error envelope)

كل رد خطأ من الباك إند (route, validation, تعارض قاعدة بيانات, middleware, خطأ 500) بنفس الشكل، ومبني من دالة واحدة `error_body` في `backend/app/core/errors.py`:

```json
{"detail": "Shift not found.", "code": "shift_not_found", "request_id": "0c3e5ad1a76d437d"}
```

| الحقل | المعنى |
| --- | --- |
| `detail` | نص مقروء (إنجليزي افتراضي، عربي لو الطلب فيه `X-UI-Lang: ar`). الواجهة بتعرضه زي ما هو. النصوص اللي هي كود قديم (`session_locked`, `payroll_month_locked`...) مش اتغيرت. |
| `code` | معرّف ثابت للآلة. الواجهة والتكاملات بتتفرع على `code` مش على صياغة `detail`. بيتغيّر؟ لأ، بعد ما يتنشر ثابت. |
| `request_id` | نفس `X-Request-ID` علشان نلاقي الطلب في لوج السيرفر. |
| `errors` | قائمة حقول (field, type, message) في 422 بس. |

طريقة تحديد `code`: (1) `ApiError(status, "code", detail)` صريح من الـ services، (2) لو الـ `detail` نفسه كود (`reason_required: ...`) يبقى الكود هو أول كلمة، (3) غير كده كود عام حسب حالة HTTP. عناوين `detail` الأخرى (مثلا dict في استيراد الكتالوج `{"code", "message"}`) بتحتفظ بالكود بتاعها.

### أكواد عامة حسب حالة HTTP

| الحالة | `code` |
| --- | --- |
| 400 | `bad_request` |
| 401 | `unauthorized` |
| 402 | `payment_required` |
| 403 | `forbidden` |
| 404 | `not_found` |
| 405 | `method_not_allowed` |
| 406 | `not_acceptable` |
| 408 | `request_timeout` |
| 409 | `conflict` |
| 410 | `gone` |
| 412 | `precondition_failed` |
| 413 | `payload_too_large` |
| 415 | `unsupported_media_type` |
| 422 | `validation_error` |
| 423 | `locked` |
| 428 | `precondition_required` |
| 429 | `rate_limited` |
| 500 | `internal_error` |
| 501 | `not_implemented` |
| 503 | `service_unavailable` |

### أكواد محددة (raise من الـ services)

القائمة الرسمية في `backend/app/core/error_codes.py`؛ `tests/test_error_envelope.py` بيفشل لو كود اتعمله raise ومش في الجدول، أو لو كود مش متوثق هنا.

**envelope**

| `code` | المعنى |
| --- | --- |
| `validation_error` | Request body, query or path failed validation (see `errors`). |
| `value_out_of_range` | A number in the request is too large for the database, such as a huge id or offset (400). |
| `conflict_concurrent_change` | A unique/foreign-key conflict from two racing requests (409). |
| `database_unavailable` | The database cannot be reached (503, Retry-After set). |
| `serialize_lock_timeout` | A money write waited the serialize ceiling for another writer on the same record and gave up (503). |
| `internal_error` | Unhandled server error (500). The traceback stays in the server log. |
| `idempotency_key_invalid` | Idempotency-Key header is malformed (422). |
| `idempotency_key_reused` | Idempotency-Key reused with a different request body (422). |
| `idempotency_request_in_progress` | Another request with the same Idempotency-Key is still running (409). |
| `idempotency_outcome_unknown` | The earlier attempt with this key stopped without answering; it may already have been saved, so it is **not** re-run (499). The body carries `retry_path` and `retry_at` (when that attempt started) so the screen can say where to look. The key is refused for 24 hours, then pruned like a stored answer. |
| `active_user_mismatch` | The screen belongs to a different signed-in user than the session header (409). |
| `page_forbidden` | The role has no access to this menu page (403). |
| `branch_forbidden` | The user may only work in their own branch (403). |
| `branch_invalid` | Branch is unknown or inactive (400). |
| `branch_not_found` | No such branch. |
| `setup_incomplete` | No branch exists yet; finish the setup first (409). |
| `branch_code_taken` | The branch code is already used (400). |
| `branch_changed_elsewhere` | The branch was edited by someone else (412, ETag mismatch). |
| `branch_main_cannot_deactivate` | The main branch cannot be deactivated (400). |
| `branch_main_cannot_delete` | The main branch cannot be deleted (400). |
| `branch_delete_confirm_mismatch` | The typed name does not match the branch (400). |
| `branch_delete_blocked` | Other data still points at the branch, nothing was deleted (409). |
| `branch_delete_backup_failed` | No backup could be written before the delete, nothing was deleted (500). |
| `discount_split` | The line discount did not split across the sale's parts to the piaster, so the sale was rolled back (500). |
| `branch_last_active` | The last active branch cannot be deactivated (400). |
| `branch_has_staff` | The branch still has active staff (400). |
| `branch_has_in_transit` | The branch still has in-transit transfers (400). |
| `branch_has_party_balance` | A customer or supplier balance is explained by invoices or payments in this branch; settle or adjust it first (400). |
| `branch_has_stock` | The branch still has stock (400). |
| `transfer_not_found` | Transfer not found (404). |
| `transfer_not_in_transit` | The transfer is not in transit, so it cannot be received or cancelled (400). |
| `transfer_same_branch` | A transfer needs two different branches (400). |
| `transfer_branch_inactive` | A transfer cannot start or end at a deactivated branch (400). |
| `transfer_unit_unsupported` | A one-step transfer moves whole boxes; loose tablets travel as a shipped transfer (400). |
| `record_not_found` | The record does not exist or does not belong to this shift/branch (404). |
| `amount_too_small` | Amount is below 0.01 (400). |
| `reason_required` | A written reason is required, for example when the drawer count differs (409). |

**shifts and drawer**

| `code` | المعنى |
| --- | --- |
| `shift_not_found` | No such shift (404). |
| `shift_closed` | The shift is already closed (400). |
| `shift_not_closed` | The operation needs a closed shift (400). |
| `shift_wrong_branch` | The shift belongs to another branch (403). |
| `shift_required` | An open shift is required before recording a sale (409). |
| `shift_already_open` | That drawer already has an open shift (400). |
| `shift_ambiguous` | Several drawers are open in the branch and none of them is clearly this user's (409). |
| `register_required` | The branch runs several drawers; the request has to name one (400). |
| `register_not_found` | No such cash drawer in this branch (404). |
| `register_inactive` | This cash drawer is deactivated (400). |
| `register_forbidden` | Only the owner can add a cash drawer (403). |
| `shift_not_open` | The named drawer has no open shift in this branch (400). |
| `register_name_required` | The new cash drawer needs a name (400). |
| `register_name_taken` | A cash drawer with that name already exists in this branch (409). |
| `shift_open_forbidden` | The role may not open a shift (403). |
| `shift_close_forbidden` | The user may not close the shift (403). |
| `shift_not_your_drawer` | Only the opener, a member of that shift, or the owner closing it deliberately with a reason may close the drawer; anyone else is refused and the attempt is audited (403). |
| `expense_not_your_drawer` | A cash expense that names a drawer (`shift_id`) must name one the user holds: opener, member, or the owner; anyone else is refused so another person's drawer count is never lowered (403, #1307). |
| `close_reason_required` | The owner is closing a drawer they did not hold and has not written why; the page asks for it in its own box, apart from a count that does not match (409). |
| `shift_owner_only` | Only the owner may do this on a shift (403). |
| `shift_corrections_forbidden` | The user may not see shift corrections (403). |
| `correction_type_invalid` | Unknown correction type (400). |
| `correction_reason_required` | A correction needs a reason of at least 3 characters (400). |
| `drawer_forbidden` | The user may not hand over the drawer or record drawer payments (403). |
| `drawer_not_responsible` | Only the person responsible for the drawer can hand it over (403). |
| `handover_same_user` | A drawer cannot be handed to the same person (400). |
| `staff_not_found` | Unknown or unavailable staff member (400). |
| `staff_inactive` | Staff member is deactivated (400). |
| `staff_wrong_branch` | Staff member belongs to another branch (400). |
| `return_wrong_branch` | The sale was made in another branch and no drawer of that branch can pay the refund; the page says where the refund has to be made instead of asking for a shift that would not help (409). |
| `staff_in_open_shift` | Staff member is already in another open shift (400). |
| `staff_cannot_hold_drawer` | Staff member's role cannot be responsible for a drawer (400). |
| `cash_out_category_invalid` | Unknown cash-out category (400). |
| `cash_out_not_in_shift` | The payment does not belong to the open shift (400). |
| `cash_out_cancel_forbidden` | Only the requester or the owner can cancel (403). |
| `cash_out_decide_forbidden` | Only the owner approves or rejects drawer payments (403). |
| `cash_out_request_decided` | The cash-out request was already decided (400). |
| `cash_out_request_not_found` | No such cash-out request (404). |

**purchasing and suppliers**

| `code` | المعنى |
| --- | --- |
| `purchasing_forbidden` | The user may not create or receive purchase orders (403). |
| `purchase_order_not_found` | No such purchase order (404). |
| `credit_note_not_found` | No such supplier credit note (404). |
| `po_empty` | A purchase order needs at least one item (400). |
| `po_receive_empty` | Receiving needs at least one item (400). |
| `po_status_invalid` | The order status does not allow receiving (400). |
| `po_item_not_found` | No such purchase order item (404). |
| `po_receive_exceeds_remaining` | Received quantity is more than what is still on order (400). |
| `po_tax_exceeds_total` | The purchase order tax cannot exceed the order total (400). |
| `po_unit_unsupported` | A purchase order is placed in boxes; receiving books a batch in boxes (400). |
| `po_awaiting_approval` | The order is above the approval limit and must be approved by the owner before receiving (400). |
| `po_not_awaiting_approval` | The order is not waiting for approval (400). |
| `price_list_duplicate_medicine` | The same medicine appears twice in the price list (400). |
| `supplier_price_not_found` | This supplier has no price for that medicine (404). |
| `recall_not_found` | Recall not found (404). |
| `recall_already_open` | This lot already has an open recall (400). |
| `recall_already_closed` | This recall is already closed (400). |
| `count_not_found` | Stock count not found (404). |
| `count_not_open` | The stock count is already applied or cancelled (400). |
| `count_empty` | The stock count has no scanned items (400). |
| `stocktake_empty` | The stocktake has no counted batch (400). |
| `stocktake_duplicate_batch` | The same batch is in the stocktake twice with different quantities (400). |
| `stocktake_needs_approval` | The count differs by more than the owner's limit and needs the owner's approval (400). |
| `adjustment_needs_approval` | The adjustment moves more than the owner's limit in stock value and needs the owner to record it (400). |
| `stock_increase_needs_approval` | A manual stock increase is over the owner's limit; send it with the approval flag (422). |
| `stock_increase_needs_owner` | A manual stock increase over the owner's limit can only be approved by the owner (403). |
| `count_not_awaiting_approval` | The stock count is not waiting for approval (400). |
| `batch_recalled` | The lot is under an open recall and cannot be received (400). |
| `po_already_cancelled` | The order is already cancelled (400). |
| `supplier_inactive` | The supplier is inactive and cannot receive new orders (400). |
| `medicine_inactive` | The medicine is inactive and cannot be ordered (400). |
| `po_has_payments` | The order has payments, return the goods instead (409). |
| `po_stock_moved` | Received stock was already sold or moved (400). |
| `po_wrong_supplier` | The order belongs to a different supplier (400). |
| `po_nothing_received` | Nothing was received on the order, so it cannot be paid (400). |
| `batch_expired` | The batch is already expired (400). |
| `batch_unavailable` | The batch was disposed or returned to the supplier, so stock cannot go back into it (400). |
| `batch_dates_invalid` | Expiry date must be after manufacture date (400). |
| `batch_number_required` | Batch number is empty (400). |
| `batch_duplicate` | The batch number already exists for this medicine and branch (400). |
| `batch_not_editable` | The batch is disposed, returned or under recall, so its expiry cannot be changed (400). |
| `batch_not_found` | No such batch (404). |
| `stocktake_not_found` | No such stocktake (404). |
| `batch_mismatch` | The batch does not belong to that medicine and branch (400). |
| `batch_not_active` | The batch is expired, disposed or returned (400). |
| `batch_empty` | The batch has no stock (400). |
| `batch_has_no_supplier` | A lot with no supplier on it cannot be returned to one; dispose of it so the loss is recorded (400). |
| `batch_changed` | The batch changed while being handled; retry (409). |
| `batch_wrong_supplier` | The batch was not supplied by this supplier (400). |
| `batch_not_returnable` | Only active or recalled batches can be returned to a supplier (400). |
| `batch_quantity_insufficient` | Fewer units in stock than the return asks for (400). |
| `supplier_not_found` | No such supplier (404). |
| `supplier_already_active` | The supplier is already active (400). |
| `supplier_already_inactive` | The supplier is already deactivated (400). |
| `supplier_has_balance` | Settle the outstanding balance before deactivating (400). |
| `supplier_no_balance` | The supplier has no outstanding balance to pay (400). |
| `supplier_changed_elsewhere` | The supplier was edited by someone else (412, ETag mismatch). |
| `payment_amount_too_small` | Supplier payment is below 0.01 EGP (400). |
| `payment_exceeds_balance` | Payment is more than the supplier balance due (400). |
| `settlement_amount_too_small` | A remittance to the insurance and tax authority is below 0.01 EGP (400). |
| `no_statutory_dues` | Nothing is left to remit: the insurance, tax and employer share payables are already settled (400). |
| `settlement_exceeds_balance` | The remittance is more than what is still owed to the authority (400). |
| `settlement_split_required` | One remittance covers more than one office and no per-office split was given (409). |
| `settlement_split_mismatch` | The per-office shares do not add up to the remittance amount (409). |
| `settlement_not_found` | No such settlement for this company (404). |
| `settlement_already_reversed` | This settlement was already reversed (409). |
| `settlement_reason_required` | A reversal needs a reason (400). |
| `settlement_drawer_closed` | The drawer this cash settlement went into is closed; reopen it to take the money back (409). |
| `payment_exceeds_po_balance` | Payment is more than what is still owed on the order (400). |

**catalog**
    
| `code` | المعنى |
| --- | --- |
| `medicine_image_not_found` | No image exists for this medicine (404). |
| `medicine_image_type_invalid` | Medicine image must be JPEG, PNG or WebP (400). |
| `medicine_image_invalid` | Medicine image data is invalid (400). |
| `medicine_image_too_large` | Medicine image exceeds the 100 KB limit (400). |
| `medicine_barcode_not_found` | No medicine matches the supplied barcode (404). |
| `csv_too_large` | Medicine CSV import exceeds 5 MB (400). |
| `csv_encoding_invalid` | Medicine CSV must be UTF-8 encoded (400). |
| `csv_duplicate_barcode` | A barcode appears more than once in the CSV (400). |
| `csv_numeric_invalid` | A CSV numeric value is invalid (400). |
| `csv_quantity_invalid` | A CSV opening quantity is not a whole number in range (400). |
| `csv_expiry_missing` | A CSV row has an opening quantity but no expiry date (400). |
| `csv_batch_missing` | A CSV row has an opening quantity but no batch number (400). |
| `csv_expiry_invalid` | A CSV expiry date is not a date (400). |
| `csv_columns_missing` | The medicines CSV has no barcode and name_en columns in its first row (400). |
| `csv_negative_values` | Negative prices and stock values are not allowed in the CSV (400). |
| `csv_price_too_large` | A CSV medicine price exceeds the supported money limit (400). |
| `medicine_barcode_taken` | Another medicine already uses this barcode (400). |
| `medicine_barcode_required` | A new medicine needs the barcode printed on its pack, or the owner says the pack has none (400). |
| `barcode_review_action_invalid` | A barcode review answer is neither kept nor replaced (400). |
| `medicine_changed_elsewhere` | The medicine changed after the editor loaded it (412, ETag mismatch). |

**stock**

| `code` | المعنى |
| --- | --- |
| `movement_type_invalid` | Unsupported stock movement type (400). |
| `stock_insufficient` | Not enough stock for the request (400). |
| `stock_conflict` | A concurrent sale took the stock first (409). |
| `use_supplier_return` | A supplier return was sent to the stock adjustment screen; it belongs on the supplier page, which books the credit note (400). |

**sales**

| `code` | المعنى |
| --- | --- |
| `sale_cart_empty` | The cart is empty (400). |
| `sale_duplicate_line` | A medicine appears twice in the same unit on the invoice (400). |
| `payment_method_invalid` | Unsupported payment method (400). |
| `payment_insufficient` | Amount paid is less than the total (400). |
| `payment_overpay_not_cash` | A card, wallet or instapay leg is above what is still owed; only cash can be handed back as change (400). |
| `return_method_not_honoured` | A return against an invoice was asked to refund by a method the invoice cannot honour; the method follows how the invoice was paid (400). |
| `credit_needs_customer` | A credit sale needs a registered customer (400). |
| `customer_not_found` | No such customer (404). |
| `write_off_owner_only` | Only the owner can write off a customer's debt (403). |
| `write_off_amount_invalid` | The amount to write off must be at least 0.01 (400). |
| `write_off_reason_required` | A reason is required to write a debt off (400). |
| `write_off_exceeds_debt` | The write-off is more than the customer owes (400). |
| `customer_phone_taken` | A customer with this phone number already exists (400). |
| `customer_phone_shared` | This number is already on file for another customer; the answer names them and `allow_shared_phone` adds the card anyway (409). |
| `customer_merge_forbidden` | Only the owner or an admin can merge customer cards (403). |
| `customer_merge_same_card` | A card cannot be merged into itself (400). |
| `customer_merge_preview_required` | The merge carries no preview snapshot; preview it first (400). |
| `customer_merge_stale` | One of the two cards changed after the preview; preview again (409). |
| `customer_merge_inactive_card` | One of the two cards is inactive; there is nothing to join (409). |
| `customer_delete_forbidden` | This role cannot remove customers (403). |
| `customer_address_required` | Customer address cannot be empty (400). |
| `payment_amount_invalid` | Payment amount must be at least 0.01 (400). |
| `customer_create_forbidden` | This role cannot add customers (403). |
| `customer_list_forbidden` | This role cannot see the customers list (403). |
| `customer_update_forbidden` | This role cannot edit customers (403). |
| `customer_name_required` | The customer name is empty (400). |
| `customer_phone_invalid` | The customer phone is not 4 to 40 characters of digits, spaces, + - ( ) (400). |
| `customer_history_forbidden` | This role cannot see customer purchase history (403). |
| `customer_changed_elsewhere` | The customer was edited by someone else (412, ETag mismatch). |
| `customer_debt_forbidden` | Only the owner or a pharmacist may change a customer debt balance (403). |
| `credit_limit_owner_only` | Only the owner may set a customer credit limit (403). |
| `credit_limit_exceeded` | The credit sale would take the customer over their credit limit (400). |
| `price_changed` | The unit price the till showed is no longer the catalogue price, so the line must be re-scanned (409). |
| `driver_forbidden` | Only the owner or a pharmacist may manage drivers (403). |
| `driver_name_required` | A driver needs a name of at least 2 characters (400). |
| `driver_has_orders_out` | The driver still has orders out for delivery and cannot be deactivated (409). |
| `driver_not_found` | No such driver (404). |
| `loyalty_insufficient` | The customer has too few loyalty points (400). |
| `medicine_not_found` | No such medicine (404). |
| `medicine_not_controlled` | The medicine is not marked as a controlled drug (400). |
| `payment_exceeds_debt` | The payment is more than the customer owes (400). |
| `date_invalid` | A date is not in YYYY-MM-DD form (400). |
| `insurance_not_at_door` | An insured sale cannot be collected at the door (400). |
| `insurance_credit_unsupported` | An insured sale cannot also be a credit sale (400). |
| `insurance_kind_invalid` | Insurance company kind must be insurer or company (400). |
| `insurance_needs_customer` | An insured sale needs a registered customer (400). |
| `insured_sale_use_returns` | An insured invoice is refunded through returns so the company share is reversed too (400). |
| `policy_dates_invalid` | The policy end date is before its start date (400). |
| `policy_expired` | The policy is outside its validity dates (400). |
| `policy_inactive` | The policy or its company is not active (400). |
| `settlement_exceeds_outstanding` | The settlement is more than the company owes (400). |
| `settlement_amount_invalid` | The settlement amount rounds to zero (400). |
| `settlement_method_invalid` | The settlement method must be bank, cash or cheque (400). |
| `settlement_drawer_not_cash` | A drawer was named for a settlement that is not cash (400). |
| `settlement_shift_not_open` | The drawer named for a cash settlement is not open (400). |
| `insurance_company_not_found` | No such insurance company (404). |
| `policy_not_found` | No such policy for this customer (404). |
| `policy_already_active` | The customer already has an active policy with this company (409). |
| `insurance_company_exists` | An insurance company with this name already exists (409). |
| `insurance_company_changed_elsewhere` | The insurance company was edited by someone else (412, ETag mismatch). |
| `policy_changed_elsewhere` | The policy was edited by someone else (412, ETag mismatch). |
| `controlled_prescription_required` | A controlled drug in the sale needs prescription details (400). |
| `delivery_state_invalid` | That step is not allowed from the delivery's current state (409). |
| `not_a_delivery_order` | The sale is not a delivery order (400). |
| `delivery_already_done` | The delivery is already completed (409). |
| `delivery_cancelled` | The delivery was cancelled (409). |
| `delivery_in_progress` | The goods are with the driver; close the delivery before refunding or returning them (409). |
| `collect_at_door_not_delivery` | Cash collected at the door only applies to a delivery order (400). |
| `collect_at_door_needs_cash` | A pay-at-the-door order is cash only, with no payment legs (400). |
| `delivery_no_cash_due` | This order was paid at the register, so the driver has nothing to hand over (400). |
| `delivery_not_delivered` | The driver's cash is taken after the delivery is marked delivered (409). |
| `remittance_exceeds_collected` | The handover is more than the driver still owes on this delivery (409). |
| `delivery_overcollected` | The driver cannot have collected more than the bill (409). |
| `delivery_sale_not_active` | An invoice that was refunded or fully returned cannot go out for delivery or be delivered (409). |
| `remittance_amount_invalid` | The amount handed over must be at least 0.01 EGP (422). |
| `delivery_cash_not_remitted` | The driver still holds this delivery's cash; take the handover before refunding (409). |
| `delivery_shortfall_needs_customer` | The driver collected less than the bill and the order has no customer to carry the difference (409). |
| `medicine_not_in_sale` | The medicine is not on that sale (400). |
| `dispensing_already_recorded` | Prescription details for this sale and medicine are already recorded (400). |
| `quantity_invalid` | Quantity or unit is not valid for the medicine (400). |
| `discount_exceeds_line` | Item discount is more than the line subtotal (400). |
| `discount_exceeds_total` | Total discount is more than the invoice value (400). |
| `discount_cap_cashier` | Cashier discount cap (10%) exceeded; a pharmacist or the owner must ring the sale (403). |
| `tax_rate_forbidden` | A shop with no tax rate and a till that states one: only the owner may give the shop its rate (403). |
| `tax_rate_missing` | A sale on a shop that has a tax rate states a different one, a zero included; the refusal names both rates (422). The rate is the shop's setting, and a different one is a named document type that sets the treatment, not a number on the line. |
| `discount_needs_admin` | Discounts above the pharmacist cap (20%) need the owner, who has to ring the sale (403). |
| `delivery_driver_required` | A delivery sale needs a driver (400). |
| `delivery_driver_invalid` | Driver is unknown or inactive (400). |
| `delivery_driver_other_branch` | The driver's login belongs to another branch and could never start this order (400). |
| `delivery_address_required` | A delivery sale needs an address (400). |
| `sale_not_found` | No such sale (404). |
| `sale_has_returns` | The invoice already has returns, use a return for the rest (400). |
| `sale_not_completed` | Only completed sales can be refunded (400). |
| `return_not_found` | No such return (404). |
| `return_item_not_on_invoice` | The item does not belong to the invoice being returned (400). |
| `return_insured_needs_invoice` | An insured return must name the invoice it came from: the co-pay share cannot be worked out without the original lines (400). |
| `return_quantity_exceeds` | The quantity is more than what is left to return (400). |
| `return_unit_invalid` | A return is in boxes, strips or tablets, and this medicine is not sold in that unit (400). |
| `return_condition_required` | A return line does not say what condition the goods came back in; the refusal lists the four (400). |
| `return_condition_invalid` | A return line's condition is not sellable, damaged, expired or opened (400). |
| `return_condition_conflict` | One returned line was asked for in two conditions; it has to be two returns (400). |
| `unit_not_sold` | The medicine is not sold in that unit; the refusal names the units it is sold in (400). |
| `return_quantity_invalid` | A return line needs at least one unit (400). |
| `return_quantity_exceeds_sales` | A no-invoice return cannot exceed the unreturned quantity previously sold by this branch (409). |
| `return_amount_exceeds_sales` | A no-invoice refund cannot exceed the unrefunded value previously sold by this branch (409). |
| `return_owner_approval_required` | A no-invoice return above the approval threshold must be completed by the owner (403). |
| `return_request_decide_forbidden` | Only the owner decides on a return above the limit (403). |
| `return_request_not_found` | No such return request (404). |
| `return_request_decided` | The return request was already decided (400). |
| `return_request_requester_missing` | The person who asked for the return no longer exists (409). |
| `return_request_note_required` | Say why the return is refused (400). |
| `return_request_amount_changed` | The return prices at a different amount than the one the owner approved, so nothing was paid; reject it and ask for a fresh return (409). |
| `refund_method_invalid` | Refund method is not cash, card, instapay or wallet (400). |
| `branch_required` | The request needs a branch and none was given (400). |
| `refund_price_forbidden` | Only the owner or a pharmacist may change the refund price (403). |
| `refund_price_not_allowed` | An invoice-linked return is priced by the sale line it names; a price in the request is refused (400). |
| `price_change_needs_approval` | A selling price moving past the shop's limit needs the owner's yes (422). |
| `price_change_needs_owner` | Only the owner may approve a selling price past the shop's limit (403). |
| `price_change_escaped_the_guard` | A price change reached the plain field list instead of the price guard, so the row wrote nothing (500). |
| `return_batch_required` | The medicine has no batch in the branch, give a batch number and expiry date (400). |
| `held_invoice_not_found` | No such held invoice (404). |
| `held_invoice_decided` | The held invoice was already resumed, discarded or expired (409). |
| `held_invoice_empty` | A held invoice needs at least one line (400). |
| `held_invoice_line_gone` | A medicine on the held invoice is no longer sold, so the cart cannot be resumed (409). |

**hr and analytics**

| `code` | المعنى |
| --- | --- |
| `attendance_managed_by_sessions` | The row is mirrored from a work session, correct the session instead (409). |
| `branch_missing` | No branch exists yet (400). |
| `attendance_not_found` | No such attendance record (404). |
| `check_in_required` | A check-in time is required (400). |
| `attendance_time_future` | Attendance times cannot be in the future (400). |
| `check_out_before_check_in` | Check-out must be after check-in (400). |
| `attendance_day_mismatch` | Times must belong to the record's day (400). |
| `attendance_report_forbidden` | The user may not use the attendance report or payroll action (403). |
| `payroll_month_locked` | The payroll month is locked (409). |
| `payroll_month_not_locked` | The payroll run needs a locked payroll month (409). |
| `opening_already_recorded` | This supplier or customer already has an opening balance with a different amount; use the audited correction (409). |
| `opening_as_of_mismatch` | The opening date differs from the one already recorded (409). |
| `opening_itemised` | Payables or receivables are itemised per supplier or customer; change them through the correction (409). |
| `opening_not_recorded` | No opening balance is recorded for this supplier or customer (404). |
| `opening_balance_negative` | The correction would take the balance below zero (409). |
| `opening_exceeds_balance` | The opening is more than the balance the supplier or customer has now (409). |
| `opening_duplicate_party` | The same supplier or customer is listed twice (422). |
| `period_closed` | The accounting month is closed; expenses and advances dated in it, opening balances, a drawer counted in it, and the cancel or later receipt of an order first received in it cannot change (409). |
| `expense_shift_closed` | A cash expense of a closed shift cannot be edited or deleted (409). |
| `payroll_expense_locked` | Editing or deleting the expense a payroll run recorded for an employee (409). |
| `period_already_closed` | The month is already closed (409). |
| `period_not_closed` | The month is not closed (404). |
| `period_reopen_reason_required` | A reason is required to reopen a closed month (400). |
| `month_not_finished` | The month is not over yet (409). |
| `not_locked` | The payroll month is not locked (404). |
| `employee_not_found` | No such employee (404). |
| `month_invalid` | Month is not YYYY-MM (422, or 400 on the report extras). |
| `permission_required` | A named permission is required (403). |
| `report_forbidden` | The role may not view this report (403). |
| `report_owner_only` | The owner, or a shift manager holding the expected-cash grant (403). |
| `expense_category_invalid` | Unknown expense category (400). |
| `purchase_needs_receipt` | Buying stock is recorded by receiving its purchase order, not as an expense or a drawer payment (400). |
| `expense_payment_method_invalid` | Unsupported expense payment method; names the methods an expense accepts (400). |
| `payroll_payment_method_invalid` | Unsupported payroll payment method; names the methods a payroll run accepts (400). |
| `expense_date_future` | Expense date is in the future (400). |
| `expense_not_found` | No such expense (404). |
| `expense_changed_elsewhere` | The expense was edited by someone else (412, ETag mismatch). |
| `expense_cash_over_limit` | Cash expense is above the approval limit, send it as a shift cash-out request (403). |
| `branch_inactive` | The branch is deactivated and takes no new expenses or staff (400). |
| `branch_unlinked` | The account is not linked to a branch (403). |
| `shortage_status_invalid` | Unknown shortage status (400). |
| `shortage_item_required` | A shortage needs an item name or a medicine (400). |
| `shortage_not_found` | No such shortage request (404). |
| `advance_not_found` | No such advance (404). |
| `advance_amount_too_small` | The advance amount rounds to less than 0.01 (422). |
| `advance_installments_too_many` | Too many installments for the amount, each must be at least 0.01 (422). |
| `advance_not_active` | The advance is settled or cancelled (409). |
| `advance_unsettled_locked_month` | Cancelling an advance whose installment sits in a locked payroll month that is not settled yet (409). |
| `advance_settle_future_month` | Settling an advance month that has not started yet (400). |
| `advance_settle_month_not_locked` | Settling an advance month whose payroll is not finalized (locked) yet (409). |
| `advance_installment_not_found` | The advance has no installment in that month (404). |
| `advance_month_already_skipped` | That month is already skipped (409). |
| `rota_times_equal` | A rota slot cannot start and end at the same time (422). |
| `rota_slot_overlap` | The slot overlaps another slot of the employee (409). |
| `rota_slot_not_found` | No such rota slot (404). |
| `rota_copy_target_invalid` | Copy needs a different employee or days of the same employee, not both (422). |
| `rota_nothing_to_copy` | The source has no slots to copy (422). |
| `rota_copy_days_required` | Copying days needs from_weekday and to_weekdays (422). |
| `rota_copy_overlap` | The copy would overlap an existing slot, use replace (409). |
| `rota_sync_not_possible` | The rota needs at least one slot and one free day to sync (422). |
| `leave_kind_invalid` | Unknown leave kind (400). |
| `leave_dates_invalid` | Leave end date is before the start date (400). |
| `leave_permission_single_day` | A permission covers part of one day (400). |
| `leave_hours_required` | A permission needs the excused hours (400). |
| `leave_hours_not_allowed` | Hours only apply to permission leave (400). |
| `leave_range_too_long` | The leave range is longer than the maximum (400). |
| `leave_overlap` | The leave overlaps an existing leave of the employee (400). |
| `leave_not_found` | No such leave record (404). |
| `username_taken` | The username is already used (400). |
| `role_invalid` | Unknown role (400). |
| `owner_only` | Only the owner may do this (403). |
| `user_not_found` | No such user account (404). |
| `last_admin_required` | The change would leave no active admin or no admin with staff management (400). |
| `self_role_change_forbidden` | A user cannot change their own role or deactivate themselves (400). |
| `employment_dates_invalid` | Employment end or contract end is before the hire date (400). |
| `user_changed_elsewhere` | The user was edited by someone else (412, ETag mismatch). |
| `self_permission_change_forbidden` | A user cannot change their own permissions (400). |
| `permission_key_invalid` | Unknown permission keys (400). |
| `permission_grant_exceeds_own` | A user can only grant permissions they hold (403). |
| `permission_deny_exceeds_own` | A user can only add a deny they hold, and clear a deny they placed themselves (403). |
| `hours_forbidden` | The user may not see this person's hours (403). |
| `session_not_found` | No such work session (404). |
| `session_time_future` | Session times cannot be in the future (400). |
| `session_end_before_start` | Session end must be after its start (400). |
| `session_too_long` | A session cannot be longer than 24 hours (400). |
| `session_overlap` | The corrected time overlaps another session of the same person (409). |
| `account_deactivated` | The account is deactivated (403). |
| `current_password_wrong` | The current password is wrong (400). |
| `new_password_unchanged` | The new password equals the old one (400). |
| `pin_invalid` | PIN must be 4 to 8 digits and not obvious (400). |
| `pin_or_password_wrong` | Wrong PIN or password on a user switch (403). |
| `already_signed_in` | Switch target is the signed-in user (400). |
| `pin_or_password_required` | A PIN or password is required (400). |
| `no_session` | The user has no open work session (409). |
| `session_closed` | The work session was ended, sign in again (401). |
| `session_user_mismatch` | The work session does not belong to the authenticated user (401). |
| `session_locked` | The work session is locked (401). |
| `unlock_forbidden` | Only the person who locked the session can unlock it (403). |
| `setup_already_done` | First-run setup was already completed (409). |
| `setup_token_required` | First-run setup needs the one-time code printed on the server console (403). |
| `setup_token_unreadable` | The setup code file exists but cannot be read (503). |
| `settings_invalid` | Setup settings failed validation (422). |
| `demo_reset_unavailable` | Demo reset is not available on this server (403). |
| `invalid_credentials` | Wrong username or password (401). |
| `authentication_required` | No valid sign-in on the request (401). |
| `user_inactive` | The user account is missing or deactivated (401). |
| `session_expired` | The sign-in expired (401). |
| `audit_group_invalid` | Unknown audit log group (400). |
| `backup_source_missing` | The SQLite database file to back up was not found (404). |
| `backup_failed` | Creating or restoring a backup failed on the server (500). |
| `license_rejected` | The uploaded license file is not usable here: bad signature, other computer, expired or damaged (422). |
| `license_read_only` | The license is missing or expired, so changes are refused until a valid license is installed (403). |
| `backup_not_found` | No such backup file (404). |
| `backup_invalid` | The backup file failed its checks (400). |
| `unsupported_backup` | The uploaded file is not a PharmaCore backup (400). |
| `backup_too_large` | The uploaded backup exceeds the 2 GB restore limit (413). |
| `confirmation_required` | Restore needs the backup name sent back as confirmation (409). |
| `backup_engine_mismatch` | The backup was made on a different database engine than the server runs (400). |
| `backup_unrestorable` | This server's pg_restore cannot read the snapshot its own pg_dump would write, so the backup is refused unless the owner takes it anyway (409). |
| `backup_client_too_old` | The snapshot was written by a newer pg_dump than the pg_restore installed here, so this server cannot read it (409). |
| `diagnostics_invalid` | The uploaded file is not a diagnostics bundle (400). |
| `diagnostics_too_large` | The uploaded diagnostics bundle exceeds the 5 MB limit (413). |
| `pg_restore_missing` | pg_restore is not installed on the server (400). |
| `muted_invalid` | Muted alert categories must be a list of known categories (422). |
| `einvoice_invalid` | The receipt cannot be built, `detail.problems` lists why (422). |
| `einvoice_conflict` | The receipt cannot be re-issued in its current state (409). |
| `eptts_invalid` | The EPTTS request failed its checks (422). |
| `date_range_invalid` | date_from is not before date_to, or a report date is outside the years 2000 to 2100 (400). |
| `date_range_too_long` | The report period is longer than 2 years (400). |
| `tax_treatment_invalid` | A VAT treatment that is not one of the known treatments (422). |
| `tax_reason_code_invalid` | A reason code that is not a reason for that VAT treatment (422). |
| `export_rate_limited` | Too many exports in a short time (429, Retry-After set). |
| `export_in_progress` | Another export is running right now (409). |
| `login_throttled` | Too many failed sign-ins, wait (429, Retry-After set). |
| `token_invalid` | The bearer token is malformed or has bad claims (401). |
| `role_forbidden` | The user's role is not allowed on this route (403). |
| `limit_out_of_range` | Pagination `limit` query parameter is outside the allowed range (400). |

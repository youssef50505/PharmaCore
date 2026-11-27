# نظرة على الـ API (API Overview)

كل الـ endpoints تحت `/api`. المصادقة بـ JWT Bearer token من `POST /api/auth/login`. الردود خطأ: 401 (مش مسجل)، 403 (ممنوع للدور أو الفرع)، 409 (تعارض منطقي زي سبب الفرق في الشيفت).

الصلاحيات المختصرة: "أي مستخدم" = أي حساب مسجل دخوله. غير كده مذكور صراحة. اعزل الفروع بيتطبق تلقائيا على أي حد مش `admin` (شوف `docs/security-production.md`).

## المصادقة والنواة (core.py)

| Method & Path | الوصف | الصلاحية |
| --- | --- | --- |
| `POST /api/auth/login` | تسجيل الدخول، بيرجع token + الدور + الصفحات المسموحة | عام (مع throttle) |
| `POST /api/auth/change-password` | تغيير كلمة السر | أي مستخدم |
| `GET /api/auth/me` | بيانات المستخدم الحالي وصلاحياته | أي مستخدم |
| `GET /api/dashboard/summary` | ملخص الـ dashboard (الربح للمالك بس) | أي مستخدم |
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
| `POST /api/sales` | بيع جديد (FEFO، خصومات بحدود الدور، idempotency) | أي مستخدم |
| `GET /api/sales` | قائمة المبيعات | أي مستخدم |
| `POST /api/sales/{id}/refund` | مرتجع للفاتورة كلها (الطريقة القديمة) | admin, pharmacist |
| `POST /api/sales/{sale_id}/returns` | مرتجع جزئي: كميات لكل بند مع معاينة المبلغ قبل التأكيد | admin, pharmacist, cashier |
| `POST /api/returns` | إنشاء مرتجع | admin, pharmacist, cashier |
| `GET /api/returns` | قائمة المرتجعات | admin, pharmacist, cashier |
| `GET /api/sales/{id}/receipt/pdf` | إيصال PDF | أي مستخدم |

## العمليات (operations.py)

| Method & Path | الوصف | الصلاحية |
| --- | --- | --- |
| `GET /api/inventory/overview` | نظرة المخزون والتقييم | أي مستخدم (التقييم بالتكلفة للمالك بس) |
| `POST /api/inventory/adjust` | تسوية/تالف | admin, pharmacist, inventory_manager |
| `POST /api/inventory/stocktake` | جرد فعلي | admin, pharmacist, inventory_manager |
| `GET /api/expirations` | الصلاحيات (منتهي/حرج/تحذير/آمن) | أي مستخدم |
| `POST /api/expirations/{batch_id}/action` | إتلاف أو رجوع للمورد | admin, pharmacist, inventory_manager |
| `GET /api/suppliers` | قائمة الموردين | أي مستخدم |
| `POST /api/suppliers` | إضافة مورد | admin, inventory_manager |
| `PUT /api/suppliers/{id}` | تعديل مورد | admin, inventory_manager |
| `POST /api/suppliers/{id}/deactivate` | إيقاف مورد (مرفوض لو عليه رصيد) | admin, inventory_manager |
| `POST /api/suppliers/{id}/reactivate` | إعادة تفعيل مورد | admin, inventory_manager |
| `GET /api/suppliers/{id}/payments` | سجل دفعات المورد | أي مستخدم |
| `GET /api/suppliers/{id}/statement` | كشف حساب مورد (مشتريات/دفعات/رصيد) | أي مستخدم |
| `GET /api/suppliers/{id}/price-history` | تاريخ أسعار المورد | أي مستخدم |
| `GET /api/purchases/payables-aging` | مستحقات الموردين بالتأخير | admin, inventory_manager |
| `POST /api/suppliers/payments` | تسجيل دفعة لمورد | admin, inventory_manager |
| `GET /api/purchases` | أوامر الشراء | أي مستخدم |
| `POST /api/purchases` | إنشاء أمر شراء | can_purchase (شوف الأدوار) |
| `POST /api/purchases/{id}/receive` | استلام أمر شراء كتشغيلات FEFO | can_purchase |
| `POST /api/purchases/{id}/cancel` | إلغاء أمر شراء | admin, inventory_manager |
| `GET/POST/PUT /api/customers...` | العملاء والمرضى (الملاحظات السرية محمية بالدور) | أي مستخدم |
| `GET/POST/PUT /api/drivers...` | السائقون | أي مستخدم |

`can_purchase` = admin, shift_manager, pharmacist, inventory_manager، والـ assistant لو إعداد `assistant_can_purchase` شغال.

## الإدارة (finance_api.py, users.py, attendance.py, branches.py, reports.py, notifications.py, backup_api.py, audit.py, settings_api.py)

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

شغالة بس لما `shared_device_mode` يكون مفعّل. التفاصيل الكاملة في `docs/shared-device-sessions-contract.md` ودليل المستخدم `docs/shared-device-mode.md`.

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

شوف `docs/shifts-and-drawer.md` للتفاصيل الكاملة.

| Method & Path | الوصف | الصلاحية |
| --- | --- | --- |
| `GET /api/shifts/current` | الشيفت المفتوح | أي مستخدم (الأرقام حسب الدور) |
| `POST /api/shifts/open` | فتح | admin, shift_manager, pharmacist |
| `POST /api/shifts/{id}/close` | قفل (blind) | admin, shift_manager, pharmacist |
| `GET /api/shifts` | السجل | أي مستخدم |
| `POST /api/shifts/{id}/reopen` | إعادة فتح بسبب مكتوب | admin بس |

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
| `POST /api/suppliers/{id}/returns` | مرتجع لمورد بإشعار دائن | admin, inventory_manager |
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
| `report_type=notifications` في `/api/reports/export` | تصدير سجل التنبيهات | حسب الدور والفرع |

ملاحظات: أخطاء 401 ممكن تكون `session_locked` (الشاشة مقفولة، ما تمسحش الـ token) أو `session_closed`. كتابة من شاشة مستخدم قديم بترجع 409 `active_user_mismatch`.

## إضافات (#157 - #207)

| Method & Path | الوصف | الصلاحية |
| --- | --- | --- |
| `GET /api/security/role-matrix` | مصفوفة الأدوار والصفحات والقدرات من القواعد الحية | admin |
| `POST /api/advances/settle` | تسوية أقساط السلف بعد المرتبات (`period`) | admin |
| `GET/POST /api/rota`، `PUT/DELETE /api/rota/{id}` | جدول المناوبات الأسبوعي (تداخل = 409) | admin |
| `GET /api/rota/mine` | مناوباتي | أي مستخدم |
| `GET /api/branches/transfers` | بيرجع تحويلات فرع المستخدم بس لغير المالك | أي مستخدم |
| `GET /api/health` | بيفحص قاعدة البيانات فعلا | عام |

أخطاء 422 بترجع `detail` نص عربي و`errors` (الحقل، النوع، الرسالة). ومن #326: هيدر `Accept-Language: ar|en` بيختار لغة `detail` في راوترات المالك لكل طلب (الواجهة بتبعته حسب لغة التطبيق) — التفاصيل في `docs/backend-i18n-handoff.md`.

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
| `GET /api/kpi/owner` | مؤشرات المالك | admin |
| `PATCH /api/branches/{id}` / `GET /api/branches/{id}/overview` | تعديل/إيقاف فرع، ونظرة عامة. التعديل بيقبل `If-Match` ويرجع 412 لو الفرع اتغيّر من حد تاني (`docs/concurrency-lost-updates.md`) | admin |

## إضافات (#255 - )

| Method & Path | الوصف | الصلاحية |
| --- | --- | --- |
| `GET /api/kpi/owner-digest` | موجز المالك اليومي/الأسبوعي: مبيعات ومقارنة، فرق الدرج، نواقص، صلاحيات، موافقات معلقة (`period=daily|weekly`) | admin |
| `GET /api/admin/system-status` | صحة النظام: حجم القاعدة، آخر نسخة احتياطية، أخطاء آخر 24 ساعة، حالة الـ migrations | admin |
| `GET /api/admin/diagnostics` | ملف JSON واحد للدعم الفني: إصدارات، إعدادات من غير أسرار، آخر نسخة احتياطية، آخر أخطاء السيرفر، ملخص فحص سلامة البيانات (docs/diagnostics-bundle.md) | admin |
| `GET /api/admin/first-day` | قايمة تجهيز أول يوم للمالك (كلمة السر، مفتاح التشفير، نسخة احتياطية، فحص الاسترجاع، الفروع، الموظفين). قراءة فقط (docs/go-live-readiness.md) | admin |
| `GET /api/admin/data-integrity` | فحص سلامة البيانات (قراءة فقط): يرجّع أعداد وأمثلة IDs للصفوف المشبوهة | admin |
| `GET /api/admin/export/full` | تصدير كل البيانات ZIP (CSV + manifest)، الاستيراد بسكريبت `import_export_zip.py` | admin |
| `GET /api/payroll/locks` | الشهور المقفولة (شهر، وقت القفل، مين قفله، ملاحظة) | admin |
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


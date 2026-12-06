"""Arabic translations for API error details (owner-owned routers).

The frontend shows `detail` as-is. Routers keep raising English HTTPException details
(the English default and every status code are unchanged); the HTTP exception handler
passes the detail through here when the caller asked for Arabic.

Language selection: the app sends its UI language in `X-UI-Lang` / `Accept-Language`
(frontend api.ts). Arabic is opt-in per request; anything not found in the catalog
passes through untouched, so machine codes the frontend pattern-matches
('session_locked', 'active_user_mismatch', 'reason_required: ...', ...) keep working.

Scope: the areas whose refusals are in this catalog. tests/test_error_i18n.py scans the same modules, so the
claim and the coverage cannot drift apart: shifts, cash-out, daily closing, advances, leaves, rota; the owner
sections of admin (employees, branches, expenses, security, attendance, backups, settings, audit,
notifications); customers and patients (list, debt account, insurance policies, drivers); suppliers, purchase
orders and supplier price lists; stock transfers, lot recalls and the controlled-drug register; and the till
itself - sales, returns, held invoices, delivery, insurance, drawer discounts, and the stock paths behind the
count screen. A refusal is written to name the cause and the next step, so the sentence a person reads is the
same one the server logged.

Not covered: the medicines catalog router.

English stays the default everywhere. A detail comes back in Arabic only when the request asks for it
(`X-UI-Lang: ar` or `Accept-Language: ar`, which frontend api.ts always sends), so an English detail from a
hand-written request is the documented default rather than a hole in this catalog - check the header before
concluding a router is uncovered.
"""
import re

from starlette.requests import Request

_AR_DAY_NAMES = {
    "Monday": "الاثنين",
    "Tuesday": "الثلاثاء",
    "Wednesday": "الأربعاء",
    "Thursday": "الخميس",
    "Friday": "الجمعة",
    "Saturday": "السبت",
    "Sunday": "الأحد",
}

# PO and batch status words that appear inside purchasing error details.
_AR_STATUS_NAMES = {
    "pending": "معلق", "ordered": "مطلوب", "partial": "استلام جزئي", "received": "مستلم", "cancelled": "ملغي",
    "active": "نشطة", "open": "مفتوح", "awaiting_approval": "مستني الموافقة", "applied": "اتطبق", "recalled": "مسحوبة", "disposed": "متلفة", "returned": "مرتجعة", "expired": "منتهية", "depleted": "منتهية الكمية",
}

# Exact-match catalog: English detail -> Arabic detail.
# Keys must stay byte-identical to the routers' English strings (including a missing
# trailing period where the router omits one). tests/test_error_i18n.py scans the
# covered routers and fails when a static detail is missing here.
EXACT: dict[str, str] = {
    "No image.": "مفيش صورة للصنف ده.",
    "Invalid image data.": "بيانات الصورة غير صالحة.",
    "Medicine not found.": "الدواء غير موجود.",
    "Image must be JPEG, PNG or WebP.": "الصورة لازم تكون JPEG أو PNG أو WebP.",
    "Image is larger than 100 KB after resizing.": "الصورة أكبر من 100 كيلوبايت بعد التصغير.",
    "No medicine found matching this barcode.": "مفيش دواء بالباركود ده.",
    "CSV file exceeds 5 MB limit.": "ملف CSV أكبر من 5 ميجابايت.",
    "CSV must be UTF-8 encoded.": "ملف CSV لازم يكون بترميز UTF-8.",
    "CSV must have the columns barcode and name_en in its first row.": "ملف CSV لازم يبدأ بصف عناوين فيه العمودين barcode و name_en.",
    "A medicine with this barcode already exists.": "في دواء بنفس الباركود موجود بالفعل.",
    "Another medicine already uses this barcode.": "في دواء تاني بيستخدم الباركود ده.",
    "Expiry date must be after manufacture date.": "تاريخ الانتهاء لازم يكون بعد تاريخ الإنتاج.",
    "Manufacture date cannot be in the future.": "تاريخ الإنتاج مينفعش يكون في المستقبل.",
    "Supplier not found.": "المورد غير موجود.",
    "This medicine is inactive. Reactivate it before adding a batch.": "الدواء ده موقوف. شغّله الأول قبل ما تضيف تشغيلة.",
    "No medicine has this barcode.": "مفيش دواء بالباركود ده.",
    "Batch number cannot be empty.": "رقم التشغيلة مطلوب.",
    "Cannot add stock onto an expired, disposed, or returned batch.": "مينفعش تضيف مخزون على تشغيلة منتهية أو متلفة أو مرتجعة.",
    "Batch not found.": "التشغيلة مش موجودة.",
    # lot recalls (recall_service.py: open / close)
    "This lot already has an open recall.": "التشغيلة دي عليها سحب مفتوح بالفعل.",
    "Recall not found.": "السحب مش موجود.",
    "This recall is already closed.": "السحب ده مقفول بالفعل.",
    # controlled-drug register and dispensing (controlled_service.py)
    "Sale not found.": "عملية البيع مش موجودة.",
    "Return not found.": "المرتجع مش موجود.",
    "This medicine is not marked as a controlled drug.": "الدواء ده مش مسجل كمادة خاضعة للرقابة.",
    "This medicine is not on that sale.": "الدواء ده مش موجود في عملية البيع دي.",
    "The prescription details for this sale and medicine are already recorded.":
        "بيانات الروشتة لعملية البيع دي والدواء ده متسجلة بالفعل.",
    "Concurrent stock change detected: insufficient non-expired batch quantity.":
        "المخزون اتغيّر في نفس اللحظة والكمية الصالحة ما بقتش كفاية. جرب تاني.",
    "A number in the request is out of range.": "فيه رقم في الطلب خارج الحد المسموح.",
    "Another request changed this at the same time (duplicate or already used). Refresh and try again.":
        "حد تاني غيّر ده في نفس اللحظة (مكرر أو مستخدم بالفعل). حدّث الصفحة وجرب تاني.",
    "Another export is running right now. Try again in a moment.":
        "في تصدير شغال دلوقتي. جرب تاني بعد لحظة.",
    "Too many exports in a short time. Please wait and try again.":
        "تصدير كتير في وقت قصير. استنى شوية وجرب تاني.",
    "This shift is already closed.": "الشفت ده مقفول بالفعل.",
    "This cash expense belongs to a closed shift and cannot be changed.": "المصروف النقدي ده تابع لشفت مقفول ومينفعش يتغير.",
    "This expense is a payroll payment recorded by the payroll run. It cannot be edited or deleted here.": "المصروف ده مرتب اتسجل من تشغيل الرواتب. مينفعش يتعدل أو يتمسح من هنا.",
    "This shift is closed.": "الشفت ده مقفول.",
    "This shift is not closed.": "الشفت ده لسه مفتوح.",
    "The shift is still open.": "الشفت لسه مفتوح.",
    "Shift not found.": "الشفت غير موجود.",
    "You are not allowed to see shift corrections.": "غير مسموح لك بعرض تصحيحات الشفت.",
    "Only the owner can record corrections on a closed shift.": "المالك فقط يمكنه تسجيل تصحيحات على شفت مغلق.",
    "A correction needs a reason (at least 3 characters).": "التصحيح يحتاج سببًا (3 أحرف على الأقل).",
    "Corrections apply to closed shifts only. Close the shift first.": "التصحيحات تخص الشفتات المغلقة فقط. أغلق الشفت أولًا.",
    "This shift belongs to another branch.": "الشفت ده تابع لفرع تاني.",
    "Another shift is open on this drawer. Close it first.": "في شفت مفتوح على الدرج ده. اقفله الأول.",
    "This branch already has an open shift.": "الفرع ده عنده شفت مفتوح بالفعل.",
    "More than one drawer is open in this branch. Work from a drawer you are a member of, or close one.":
        "في أكتر من درج مفتوح في الفرع ده. اشتغل من درج انت عضو فيه، أو اقفل واحد.",
    "This branch has more than one drawer. Choose the drawer for this shift.": "الفرع ده فيه أكتر من درج. اختار درج الشفت.",
    "No such drawer in this branch.": "مفيش درج بالاسم ده في الفرع.",
    "Credit note not found.": "إشعار الدائن غير موجود.",
    "This drawer is deactivated.": "الدرج ده موقوف.",
    "Only the owner can add a cash drawer.": "بس المالك يقدر يضيف درج كاش.",
    "Give the drawer a name.": "ادّي الدرج اسم.",
    "That drawer has no open shift in this branch.": "الدرج ده مفيش عليه شفت مفتوح في الفرع.",
    "That drawer belongs to someone else. Open a shift on your own drawer, or choose your own drawer.": "الدرج ده بتاع حد تاني. افتح وردية على درجك أنت، أو اختار درجك.",
    "This record belongs to another drawer.": "السجل ده تابع لدرج تاني.",
    "Open a shift for this branch before recording a sale.": "افتح شفت للفرع ده قبل ما تسجل بيع.",
    "A member of this shift is already in another open shift.": "في عضو من الشفت ده موجود في شفت مفتوح تاني.",
    "Only the owner, shift manager or pharmacist opens a shift.": "بس المالك أو مدير الشفت أو الدكتور الصيدلي يقدروا يفتحوا شفت.",
    "Permission denied. You do not have permission to open a shift.": "صلاحياتك لا تسمح بفتح شيفت.",
    "You are not allowed to close the shift.": "مش مسموح ليك تقفل الشفت.",
    "You are not allowed to hand over the drawer.": "مش مسموح ليك تسلم الدرج.",
    "Only the person responsible for the drawer can hand it over.": "بس المسؤول عن الدرج يقدر يسلمه.",
    "Only the opener, a member of this shift, or the owner with a reason can count this drawer closed.":
        "بس اللي فتح الشفت، أو حد من الشفت ده، أو المالك بسبب مكتوب يقدر يعدّ الدرج ويقفله.",
    "Choose another person to take the drawer.": "اختار شخص تاني يستلم الدرج.",
    "Unknown or deactivated staff member.": "موظف غير معروف أو موقوف.",
    "Unknown staff member.": "موظف غير معروف.",
    "Only the owner can reopen a closed shift.": "بس المالك يقدر يعيد فتح شفت مقفول.",
    "Only the owner can print the full shift summary.": "بس المالك يقدر يطبع ملخص الشفت الكامل.",
    "Only the owner, shift managers and pharmacists can print the shift summary.": "بس المالك ومديرو الشفت والصيادلة يقدروا يطبعوا ملخص الشفت.",
    "Only the owner approves drawer payments.": "بس المالك يوافق على مصروفات الدرج.",
    "Only the owner decides on drawer payments.": "بس المالك يقرر في مصروفات الدرج.",
    "The shift is closed, the request can not be approved.": "الشفت مقفول، مش ممكن الموافقة على الطلب.",
    "This request was already decided.": "الطلب ده اتقرر قبل كده.",
    "Request not found.": "الطلب غير موجود.",
    "You are not allowed to record drawer payments.": "مش مسموح ليك تسجل مصروفات من الدرج.",
    "Unknown category.": "بند غير معروف.",
    "Record not found.": "السجل غير موجود.",
    "This record does not belong to the open shift.": "السجل ده مش تابع للشفت المفتوح.",
    "Only the person who recorded it or the owner can cancel it.": "بس اللي سجله أو المالك يقدروا يلغوه.",
    "The owner approved this payment. Only the owner can cancel it.": "المالك وافق على الدفعة دي. بس المالك يقدر يلغيها.",
    "Only the person who asked or the owner can cancel it.": "بس صاحب الطلب أو المالك يقدروا يلغوه.",
    # 'reason_required' is a protocol prefix the frontend pattern-matches; keep it, translate the rest.
    "reason_required: the drawer does not match, write the reason.": "reason_required: الدرج مش مطابق، اكتب السبب.",
    "close_reason_required: you are closing someone else's drawer, write the reason.": "close_reason_required: انت بتقفل درج حد تاني، اكتب السبب.",
    # advances
    "Advance not found.": "السلفة غير موجودة.",
    "Advance is not active.": "السلفة دي مش نشطة.",
    "Advance amount is too small.": "مبلغ السلفة صغير جداً (أقل حاجة ٠٫٠١ جنيه).",
    "Too many installments for this amount (each must be at least 0.01).": "عدد الأقساط كبير على المبلغ ده (القسط لازم يكون ٠٫٠١ جنيه على الأقل).",
    "Invalid month.": "الشهر غير صحيح.",
    "month must look like 2026-11": "الشهر لازم يكون بالشكل 2026-11.",
    "No installment in that month.": "مفيش قسط في الشهر ده.",
    "A month that has not started yet cannot be settled.": "مينفعش تقفل سلف شهر لسه ماجاش.",
    "Payroll for this month is not finalized yet. Lock the month, then settle the advance.": "مرتب الشهر ده لسه ما اتقفلش. اقفل الشهر الأول وبعدين سجل سداد السلفة.",
    "That month is already skipped.": "الشهر ده متأجل بالفعل.",
    # first-run setup and the restore that replaces an empty database
    "Upload a PharmaCore backup file (.db or .dump, optionally encrypted .enc).": "ارفع ملف نسخة احتياطية من PharmaCore (بصيغة .db أو .dump، وممكن يكون مشفّر .enc).",
    "The backup file is larger than 2 GB.": "ملف النسخة الاحتياطية أكبر من ٢ جيجابايت.",
    # leaves
    "Leave not found.": "الإجازة غير موجودة.",
    "Employee not found.": "الموظف غير موجود.",
    "User not found.": "المستخدم غير موجود.",
    "End date is before the start date.": "تاريخ النهاية قبل تاريخ البداية.",
    "A permission is for part of one day; use vacation for full days.": "الإذن لجزء من يوم واحد؛ استخدم إجازة للأيام الكاملة.",
    "A permission needs the excused hours.": "الإذن لازم يحدد ساعات الاستئذان.",
    "Hours only apply to permission leave.": "الساعات تنطبق على إذن فقط.",
    "You can only record leave for your own branch.": "تقدر تسجل إجازات لفرعك بس.",
    "You can only remove leave from your own branch.": "تقدر تمسح إجازات من فرعك بس.",
    # rota
    "Slot not found.": "الفترة غير موجودة.",
    "Nothing to copy.": "مفيش حاجة للنسخ.",
    "Give from_weekday and to_weekdays.": "حدد from_weekday و to_weekdays.",
    "Start and end time are the same.": "وقت البداية والنهاية واحد.",
    "The rota needs at least one slot and at least one free day.": "الجدول محتاج فترة واحدة على الأقل ويوم أجازة واحد على الأقل.",
    "Choose a different employee, or days of the same employee, not both.": "اختار موظف مختلف، أو أيام لنفس الموظف، مش الاتنين.",
    # admin: employees / branches / expenses / security / attendance
    "Branch not found.": "الفرع غير موجود.",
    "Branch not found": "الفرع غير موجود.",
    # stock transfers that travel (transit_service.py: ship / receive / cancel)
    "Transfer not found.": "التحويل غير موجود.",
    "Source and destination branch must be different.": "فرع المصدر وفرع الوجهة لازم يكونوا مختلفين.",
    "Cannot transfer from or to an inactive branch.": "مينفعش التحويل من أو لفرع موقوف.",
    "Permission denied. This belongs to another branch.": "مش مسموح. ده تابع لفرع تاني.",
    "Branch code already exists.": "كود الفرع مستخدم بالفعل.",
    "No branch exists yet. Ask the owner to create a branch first.": "مفيش فرع لسه. اطلب من المالك ينشئ فرع الأول.",
    "Source and destination branches must be different.": "فرع المصدر وفرع الوجهة لازم يكونوا مختلفين.",
    "A check-in time is required.": "وقت الحضور مطلوب.",
    "Attendance record not found.": "سجل الحضور غير موجود.",
    "Attendance times cannot be in the future.": "أوقات الحضور مينفعش تكون في المستقبل.",
    "Check-out must be after check-in.": "الانصراف لازم يكون بعد الحضور.",
    "Times must belong to the record's day (night shifts may end the next morning).": "الأوقات لازم تكون في نفس يوم السجل (الشفتات الليلية ممكن تنتهي الصبح).",
    "You can only correct attendance in your own branch.": "تقدر تصحح الحضور في فرعك بس.",
    "Session not found.": "الجلسة مش موجودة.",
    "You cannot see this person's hours.": "مش مسموح لك تشوف ساعات الشخص ده.",
    "You can only correct sessions in your own branch.": "تقدر تصحح جلسات فرعك بس.",
    "Session times cannot be in the future.": "أوقات الجلسة ما ينفعش تكون في المستقبل.",
    "Session end must be after its start.": "نهاية الجلسة لازم تكون بعد بدايتها.",
    "A session cannot be longer than 24 hours.": "الجلسة ما ينفعش تزيد عن 24 ساعة.",
    "The corrected time overlaps another session of the same person.": "الوقت المصحَّح بيتداخل مع جلسة تانية لنفس الشخص.",
    "Expense date is in the future": "تاريخ المصروف في المستقبل.",
    "Expense not found": "المصروف غير موجود.",
    "Expense amount must be at least 0.01": "مبلغ المصروف لازم يكون 0.01 جنيه على الأقل.",
    "Amount must be at least 0.01.": "المبلغ لازم يكون 0.01 جنيه على الأقل.",
    "A correction must change the drawer by at least 0.01.": "التصحيح لازم يغيّر الدرج بـ 0.01 جنيه على الأقل.",
    "Unknown expense category": "بند مصروف غير معروف.",
    "Unknown payment method": "طريقة دفع غير معروفة.",
    "Unknown group": "مجموعة غير معروفة.",
    "Unknown role.": "دور غير معروف.",
    "Username already exists.": "اسم المستخدم مستخدم بالفعل.",
    "You cannot change your own permissions.": "مينفعش تغير صلاحيات نفسك.",
    "You cannot change your own role or deactivate yourself.": "مينفعش تغير دورك أو توقف نفسك.",
    "At least one active admin is required.": "لازم يكون في مدير نشط واحد على الأقل.",
    "The only active admin must keep staff management.": "المدير النشط الوحيد لازم يحتفظ بإدارة الموظفين.",
    "Permission denied.": "مش مسموح.",
    "Permission denied. Required permission: view_staff": "مش مسموح. الصلاحية المطلوبة: view_staff",
    "Permission denied. No access to the expirations page.": "مش مسموح. مفيش وصول لصفحة تواريخ الصلاحية.",
    "Permission denied. No access to the suppliers page.": "مش مسموح. مفيش وصول لصفحة الموردين.",
    "Only the owner, or a shift manager with the expected-cash permission, can see this report.":
        "التقرير ده للمالك، أو لمدير الشفت اللي عنده صلاحية شوف النقد المتوقع.",
    # still raised by the analytics owner-only reports (profit, daily profit)
    "This report is for the owner only.": "التقرير ده للمالك بس.",
    "This accounting month is closed. Reopen it (with a reason) before changing it.": "الشهر ده مقفول محاسبيًا. افتحه من جديد (مع السبب) قبل ما تغيّر فيه.",
    "The accounting month of this order's first receipt is closed. The owner can reopen it to record this receipt.": "الشهر المحاسبي اللي اتستلم فيه أول جزء من الطلب ده مقفول. المالك يقدر يفتحه من جديد عشان تسجل الاستلام ده.",
    "The accounting month this order was received in is closed. The owner can reopen it to cancel this order.": "الشهر المحاسبي اللي اتستلم فيه الطلب ده مقفول. المالك يقدر يفتحه من جديد عشان تلغي الطلب.",
    "Lock the payroll month first, so the amounts are fixed.": "اقفل شهر المرتبات الأول عشان المبالغ تتثبت.",
    "Give a reason for reopening the month.": "اكتب سبب فتح الشهر من جديد.",
    "This month is not closed.": "الشهر ده مش مقفول.",
    "This month is already closed.": "الشهر ده مقفول بالفعل.",
    "Cashiers cannot apply combined discounts above 10%: a pharmacist or the owner has to ring this sale.": "الكاشير مش مسموح له يعمل خصم أعلى من 10% على الفاتورة: نادي الدكتور الصيدلي أو المالك وهو اللي يسجلها.",
    "Discounts above 20% need an admin: an admin has to ring this sale.": "الخصم أعلى من 20% لازم الأدمن: نادي المالك أو الأدمن وهو اللي يسجل الفاتورة.",
    "Only the owner decides on a return above the limit.": "بس المالك يقرر في المرتجع اللي فوق الحد.",
    "Return request not found.": "طلب المرتجع مش موجود.",
    "This return request was already decided.": "طلب المرتجع ده اتقرر خلاص.",
    "The person who asked for this return no longer exists.": "اللي طلب المرتجع ده مش موجود.",
    "Say why the return is refused.": "قول سبب رفض المرتجع.",
    "Only the owner can do this.": "ده للمالك بس.",
    "Only the owner can charge a tax rate different from the shop setting.": "بس المالك يقدر يحسب ضريبة غير نسبة المحل.",
    "only an invalid receipt can be re-issued": "الإيصال المرفوض بس هو اللي يتعاد إصداره.",
    "re-issue of return receipts is not supported yet": "إعادة إصدار إيصالات المرتجع مش مدعومة لسه.",
    "Period too long (max 2 years)": "الفترة طويلة جدًا (الحد الأقصى سنتين).",
    "date_from must be before date_to": "date_from لازم يكون قبل date_to",
    "Dates must be between 2000 and 2100": "التواريخ لازم تكون بين سنة 2000 وسنة 2100.",
    "Backup file not found.": "ملف النسخة الاحتياطية غير موجود.",
    "SQLite database file not found.": "ملف قاعدة بيانات SQLite غير موجود.",
    "This is a PostgreSQL backup; the server is running on SQLite.": "دي نسخة PostgreSQL؛ السيرفر شغال على SQLite.",
    "This is a SQLite backup; the server is running on PostgreSQL.": "دي نسخة SQLite؛ السيرفر شغال على PostgreSQL.",
    "pg_restore is not installed on this server.": "pg_restore مش متثبت على السيرفر ده.",
    # code prefix kept: API consumers may pattern-match 'attendance_managed_by_sessions'
    "attendance_managed_by_sessions: this row is mirrored from a work session. Correct the session instead (POST /api/sessions/{id}/correct).": "attendance_managed_by_sessions: السجل ده متزامن من جلسة عمل. صحح الجلسة بدلًا منه (POST /api/sessions/{id}/correct).",
    # sign-in, session and PIN (core security and the auth module). Protocol tokens such as
    # 'session_closed' and 'session_locked' are not here on purpose: the frontend matches them.
    "Session expired. Please sign in again.": "الجلسة انتهت. سجّل الدخول تاني.",
    "Invalid authentication token.": "رمز الدخول غير صالح. سجّل الدخول تاني.",
    "Authentication required.": "لازم تسجّل الدخول الأول.",
    "User account not found or deactivated.": "الحساب مش موجود أو موقوف.",
    "You can only work in your own branch.": "تقدر تشتغل في فرعك بس.",
    "The work session does not belong to this user.": "جلسة العمل دي مش بتاعة المستخدم ده.",
    "Only the person who locked it can unlock it. Use switch user.": "بس اللي قفلها يقدر يفتحها. استخدم تبديل المستخدم.",
    "Invalid credentials.": "اسم المستخدم أو كلمة المرور غلط.",
    "Invalid username or password.": "اسم المستخدم أو كلمة المرور غلط.",
    "Account is deactivated. Contact administrator.": "الحساب ده موقوف. كلّم المدير.",
    "Current password is wrong.": "كلمة المرور الحالية غلط.",
    "The new password must be different.": "كلمة المرور الجديدة لازم تختلف عن القديمة.",
    "PIN must be 4 to 8 digits and not obvious (1234, 0000).": "الـ PIN لازم يكون من 4 لـ 8 أرقام وما يكونش سهل التخمين (1234، 0000).",
    "Only the owner can reset a PIN.": "بس المالك يقدر يمسح الـ PIN.",
    "Wrong PIN or password.": "الـ PIN أو كلمة المرور غلط.",
    "You are already signed in as this user.": "إنت داخل بالفعل بنفس المستخدم ده.",
    "PIN or password required.": "لازم تكتب الـ PIN أو كلمة المرور.",
    # customers, patients, debt accounts, insurance policies and drivers (the customers module)
    "Customer not found.": "العميل مش موجود.",
    "Customer name cannot be empty.": "اسم العميل مينفعش يكون فاضي.",
    "Phone must be 4 to 40 characters: digits, spaces, + - ( ).": "رقم التليفون لازم يكون من 4 لـ 40 خانة: أرقام ومسافات و + - ( ).",
    "A customer with this phone number already exists.": "في عميل بنفس رقم التليفون ده مسجل بالفعل.",
    "Only the owner can write off a customer's debt.": "بس المالك يقدر يشطب مديونية عميل.",
    "The amount to write off must be at least 0.01.": "المبلغ اللي هيتشطب لازم يكون 0.01 على الأقل.",
    "Write a reason for writing the debt off.": "لازم تكتب سبب شطب المديونية.",
    "This customer has invoices, payments or an insurance policy on file; the card was set inactive instead of deleted.":
        "العميل ده عليه فواتير أو دفعات أو وثيقة تأمين مسجلة؛ اتعمله إيقاف بدل ما يتمسح، وفواتيره زي ما هي.",
    "Your role cannot delete customers.": "دورك مش مسموح له يمسح عملاء.",
    "Your role cannot add customers.": "دورك مش مسموح له يضيف عملاء.",
    "Your role cannot see the customers list.": "دورك مش مسموح له يشوف قائمة العملاء.",
    "Your role cannot edit customers.": "دورك مش مسموح له يعدّل بيانات العملاء.",
    "Customer address cannot be empty.": "عنوان العميل مينفعش يكون فاضي.",
    "Only administrators, pharmacists or cashiers can refresh drivers.": "بس الأدمن أو الدكتور الصيدلي أو الكاشير يقدروا يحدّثوا السائقين.",
    "The 'from' date is after the 'to' date.": "تاريخ 'من' بعد تاريخ 'إلى'.",
    "Payment amount must be at least 0.01.": "مبلغ الدفعة لازم يكون 0.01 على الأقل.",
    "Only administrators or pharmacists can modify customer debt balances.": "بس المالك أو الصيدلي يقدر يعدل مديونية العميل.",
    "Your role cannot see customer purchase history.": "دورك مش مسموح له يشوف سجل مشتريات العملاء.",
    "Your role cannot work with customer accounts.": "دورك مش مسموح له يشتغل على حسابات العملاء.",
    "Payment method must be cash, card, instapay or wallet.": "طريقة الدفع لازم تكون كاش أو كارت أو إنستا باي أو محفظة.",
    "The user may only take payments in their own branch.": "المستخدم يقدر يستلم دفعات في فرعه بس.",
    "This idempotency key was used for a different payment.": "مفتاح التكرار ده اتستخدم في دفعة تانية.",
    "Only administrators or pharmacists can manage drivers.": "بس المالك أو الصيدلي يقدر يدير السائقين.",
    "Driver not found.": "السائق مش موجود.",
    # insurance and company accounts (owner only)
    "Only the owner can manage insurance accounts.": "المالك بس هو اللي يقدر يدير حسابات التأمين.",
    "An insured sale cannot be collected at the door.": "البيع بالتأمين مينفعش يتحصّل عند الباب (An insured sale cannot be collected at the door).",
    "Kind must be insurer or company.": "النوع لازم يكون شركة تأمين أو شركة متعاقدة.",
    "A company with this name already exists.": "في شركة بنفس الاسم ده موجودة بالفعل.",
    "Insurance company not found.": "شركة التأمين مش موجودة.",
    "valid_to is before valid_from.": "تاريخ الانتهاء قبل تاريخ البداية.",
    "Policy not found.": "الوثيقة مش موجودة.",
    "Policy not found for this customer.": "الوثيقة دي مش تابعة للعميل ده.",
    "This policy or its company is not active.": "الوثيقة دي أو شركتها موقوفة.",
    "This policy is outside its validity dates.": "الوثيقة دي خارج فترة صلاحيتها.",
    "An insured sale needs a registered customer.": "البيع بالتأمين محتاج عميل مسجل.",
    "Your role cannot see customer insurance policies.": "دورك مش مسموح له يشوف وثائق تأمين العملاء.",
    "Your role cannot see insurance companies.": "دورك مش مسموح له يشوف شركات التأمين.",
    "The amount must be at least 0.01.": "المبلغ لازم يكون 0.01 على الأقل.",
    "Method must be bank, cash or cheque.": "طريقة الدفع لازم تكون تحويل بنكي أو كاش أو شيك.",
    # suppliers, purchase orders, supplier prices (purchasing module)
    "Permission denied. You do not have purchasing access.": "مش مسموح. مفيش عندك صلاحية المشتريات.",
    "Purchase order not found.": "أمر الشراء غير موجود.",
    "Purchase order is already cancelled.": "أمر الشراء ده ملغي بالفعل.",
    "This purchase order is not waiting for approval.": "أمر الشراء ده مش في انتظار موافقة.",
    "Purchase order must contain at least one item.": "أمر الشراء لازم يحتوي على صنف واحد على الأقل.",
    "Nothing to receive: add at least one item.": "مفيش حاجة تستلمها: أضف صنف واحد على الأقل.",
    "This supplier is inactive. Reactivate it before ordering from it.": "المورد ده موقوف. شغّله الأول قبل ما تطلب منه.",
    "This supplier is inactive. Reactivate it before changing its prices.": "المورد ده موقوف. شغّله الأول قبل ما تغيّر أسعاره.",
    "The same medicine appears twice in the price list.": "نفس الدواء ظاهر مرتين في قائمة الأسعار.",
    "This supplier has no price for that medicine.": "المورد ده ماله سعر للدواء ده.",
    "Cannot receive an already-expired medicine batch.": "مينفعش تستلم تشغيلة دواء منتهية الصلاحية.",
    "Cannot add an already-expired medicine batch.": "مينفعش تضيف تشغيلة دواء منتهية الصلاحية.",
    "This batch is disposed, returned or under recall; its expiry cannot be changed.": "التشغيلة دي متعدمة أو مرتجعة أو عليها سحب، فمينفعش يتغير تاريخ صلاحيتها.",
    "Supplier is already active.": "المورد ده شغال بالفعل.",
    "Supplier is already deactivated.": "المورد ده موقوف بالفعل.",
    "This batch was not supplied by this supplier.": "التشغيلة دي مش من المورد ده.",
    "Payment amount must be at least 0.01 EGP.": "مبلغ الدفعة لازم يكون 0.01 جنيه على الأقل.",
    "This supplier has no outstanding balance to pay.": "المورد ده مفيش عليه رصيد مستحق للسداد.",
    "This purchase order belongs to a different supplier.": "أمر الشراء ده تابع لمورد تاني.",
    # finance page: one language per response (these used to carry both, or a raw machine token)
    "This branch is deactivated and takes no new expenses.": "هذا الفرع موقوف. مينفعش تتسجل عليه مصروفات جديدة.",
    "This month is not over yet. Close it after its last day.": "الشهر ده لسه ما خلصش. اقفله بعد آخر يوم فيه.",
    "month_not_finished": "الشهر ده لسه ما خلصش.",
    "Your account is not linked to a branch.": "حسابك مش مربوط بفرع.",
    # inventory: stock adjustments, stocktake, stock counts, shortages
    "Matching batch not found in this branch.": "مفيش تشغيلة مطابقة في الفرع ده.",
    "This batch does not belong to that medicine and branch.": "التشغيلة دي مش تابعة للدواء والفرع المختارين.",
    "Unsupported movement_type.": "نوع الحركة مش مدعوم.",
    "Return stock to a supplier from that supplier's page: it books the credit note against what you owe them. The stock adjustment screen only corrects the shelf.": "مرتجع المورد بيتسجل من صفحة المورد عشان إشعار الدائن يتخصم من اللي عليك. شاشة تسوية المخزون بتصحّح الرف بس.",
    "Enter a count for at least one batch.": "اكتب كمية لتشغيلة واحدة على الأقل.",
    "The same batch appears twice in the count with different quantities.": "نفس التشغيلة موجودة مرتين في الجرد بكميات مختلفة.",
    "You can only count stock in your own branch.": "تقدر تجرد مخزون فرعك بس.",
    "A disposed or returned batch cannot get stock back through a stocktake.": "التشغيلة المتلفة أو المرتجعة مينفعش ترجّعلها مخزون بالجرد.",
    "Batch already has zero stock.": "التشغيلة دي رصيدها صفر بالفعل.",
    "Batch stock changed while handling it; refresh and retry.": "رصيد التشغيلة اتغيّر وانت بتتعامل معاها. حدّث الصفحة وجرّب تاني.",
    "Stocktake not found.": "الجرد ده مش موجود.",
    "Choose the branch to count.": "اختار الفرع اللي هتجرده.",
    "Stock count not found.": "الجرد ده مش موجود.",
    "This branch has no batch of this medicine to count.": "الفرع ده مفيهوش تشغيلة من الدواء ده عشان تتجرد.",
    "This batch is not in the count.": "التشغيلة دي مش في الجرد.",
    "Scan at least one item before applying the count.": "اعمل سكان لصنف واحد على الأقل قبل اعتماد الجرد.",
    "Choose a branch.": "اختار الفرع.",
    "Item name is required.": "لازم تكتب اسم الصنف.",
    "Shortage request not found.": "طلب النواقص ده مش موجود.",
    "Invalid shortage status filter.": "فلتر حالة النواقص مش صحيح.",
    "Invalid shortage status.": "حالة النواقص مش صحيحة.",
    # catalog import and clinical
    "Unknown import kind. Use catalog, price-list, or eda-catalog.": "نوع الاستيراد مش معروف. استخدم كتالوج أو قائمة أسعار أو كتالوج هيئة الدواء.",
    "Import run not found.": "عملية الاستيراد دي مش موجودة.",
    "User is not assigned to a branch.": "المستخدم ده مش مربوط بفرع.",
    "Remittance amount must be at least 0.01 EGP.": "مبلغ التوريد لازم يكون 0.01 جنيه على الأقل.",
    "There is nothing left to remit: the insurance, income tax and employer share payables are already settled.":
        "مفيش حاجة متبقية للتوريد: مستحقات التأمينات والضريبة وحصة الشركة كلها اتسددت.",
    "Another request is still holding this record. Nothing was changed; try again.":
        "طلب تاني لسه ماسك السجل ده. مفيش حاجة اتغيرت؛ جرّب تاني.",
    # pos/sales: the till refuses the sale
    "This Idempotency-Key was already used for a different request.": "مفتاح العملية ده اتستخدم قبل كده لطلب تاني. حدّث الصفحة (F5) وراجع الفواتير قبل ما تعيد البيع.",
    "This Idempotency-Key was already used for a different cart.": "مفتاح العملية ده اتستخدم قبل كده لسلة تانية. حدّث الصفحة (F5) وراجع الفواتير قبل ما تعيد البيع.",
    "Quantity must be greater than zero.": "الكمية لازم تكون أكبر من صفر.",
    "Cart cannot be empty.": "الفاتورة فاضية. ضيف صنف واحد على الأقل قبل الحفظ.",
    "Payment method must be cash, card, instapay, wallet or credit.": "طريقة الدفع لازم تكون كاش أو كارت أو إنستاباي أو محفظة أو آجل.",
    "Split payment methods must be cash, card, instapay or wallet.": "الدفع المقسم مينفعش يكون آجل: اختار كاش أو كارت أو إنستاباي أو محفظة.",
    "Cash collected at the door only applies to a delivery order.": "التحصيل عند التسليم للطلبات اللي بتتوصّل بس.",
    "A delivery order paid at the door is cash only; send no payment legs.": "طلب التوصيل اللي بيتحصل عند التسليم كاش بس: مينفعش يتبعت معاه دفع كارت أو محفظة.",
    "A credit sale needs a registered customer.": "البيع الآجل لازم يكون لعميل مسجّل. ضيف العميل الأول.",
    "The user may only sell in their own branch.": "مينفعش تبيع غير في فرعك.",
    "Invalid or inactive branch.": "الفرع مش صالح أو موقوف. اختار فرع مفتوح.",
    "Each medicine can appear once per unit on the invoice. Add the quantities together.": "كل صنف بيظهر مرة واحدة لكل وحدة في الفاتورة. اجمع الكميات في سطر واحد.",
    "Selected customer not found.": "العميل اللي اخترته مش موجود. اختار عميل تاني أو سجّله.",
    "Insufficient customer loyalty points.": "نقاط العميل مش كفاية للاستبدال ده.",
    "An insured sale cannot also be a credit sale.": "فاتورة التأمين مينفعش تكون آجل.",
    "Amount paid is less than total amount.": "المبلغ المدفوع أقل من إجمالي الفاتورة. كمّل الباقي أو غيّر طريقة الدفع.",
    "The driver still holds this delivery's cash. Take his handover into the drawer first, then refund.": "الكاش لسه مع السائق. سجّل توريده في الدرج الأول وبعدها اعمل الاسترداد.",
    "This invoice is billed to an insurer. Use a return so the company share is reversed too.": "الفاتورة دي على شركة تأمين. استخدم شاشة المرتجع عشان نصيب الشركة يترجع كمان.",
    "This invoice already has returns. Use a return for the rest.": "الفاتورة دي عليها مرتجعات بالفعل. استخدم شاشة المرتجع للباقي.",
    "Only completed sales can be refunded.": "مينفعش استرداد لفاتورة مش مكتملة. لو الفاتورة دي اترجعت بالكامل، شوف سجل المرتجعات.",
    # pos/returns: refunds and returns
    "Open a shift for this branch before recording a refund or return.": "افتح شفت للفرع ده قبل ما تسجل استرداد أو مرتجع.",
    "The goods are out with the driver. Mark the delivery delivered or failed before returning them.": "البضاعة خرجت مع السائق. سجّل التوصيل اتسلّم أو فشل الأول وبعدها ارجعها.",
    "Item does not belong to this invoice.": "الصنف ده مش في الفاتورة الأصلية.",
    "This idempotency key was used for a different return.": "مفتاح العملية ده اتستخدم قبل كده لمرتجع تاني. حدّث الصفحة وراجع المرتجعات قبل ما تعيد.",
    "A return line needs at least one unit.": "سطر المرتجع لازم يكون فيه وحدة واحدة على الأقل.",
    "A return is in boxes, strips or tablets.": "المرتجع بيتسجل بالعلبة أو الشريط أو القرص بس.",
    "Only completed sales can have returns.": "مينفعش مرتجع على فاتورة مش مكتملة. لو الفاتورة اترجعت بالكامل، شوف سجل المرتجعات.",
    "Refund method must be cash, card, instapay or wallet.": "طريقة الاسترداد لازم تكون كاش أو كارت أو إنستاباي أو محفظة.",
    "This is not your branch.": "ده مش فرعك. مينفعش تسجل عليه.",
    "Unit must be box or tablet.": "الوحدة في المرتجع لازم تكون علبة أو قرص.",
    "You cannot change the refund price. Ask the pharmacist or the owner.": "سعر الاسترداد بيتحدد من الفاتورة الأصلية ومينفعش يتكتب. كلم الصيدلي أو المالك.",
    # pos/held: a parked invoice
    "Your role cannot work the till.": "دورك مش بيشتغل على الكاشير.",
    "A held invoice needs at least one line.": "الفاتورة المعلقة لازم يكون فيها سطر واحد على الأقل.",
    "This held invoice is not here.": "الفاتورة المعلقة دي مش موجودة في الفرع ده.",
    "This held invoice belongs to another branch.": "الفاتورة المعلقة دي تابعة لفرع تاني.",
    "Open a shift for this branch before resuming a held invoice.": "افتح شفت للفرع ده قبل ما ترجع فاتورة معلقة.",
    # pos/delivery: the driver's cash and the order state
    "The user may only work in their own branch.": "مينفعش تشتغل غير في فرعك.",
    "This invoice was refunded or returned, so there is nothing left to deliver. Cancel the delivery.": "الفاتورة دي اترجعت أو اتعمل عليها مرتجع، فمفيش حاجة تتوصل. الغي التوصيل.",
    "The driver collected less than the bill and this order has no customer to carry the difference. Add a customer to the order or take the full amount.": "السائق حصّل أقل من الفاتورة والطلب ده مالوش عميل يتسجل عليه الفرق. ضيف عميل للطلب أو خد المبلغ كامل.",
    "Only staff working a drawer can take a driver's cash.": "استلام كاش السائق للكاشير اللي شغال على درج بس.",
    "This idempotency key was used for another delivery.": "مفتاح العملية ده اتستخدم قبل كده لتوصيل تاني. حدّث الصفحة وراجع التوصيلات.",
    "This order's money was taken at the register; there is nothing to hand over.": "فلوس الطلب ده اتاخدت على الكاشير، فمفيش حاجة تتورّد.",
    "The driver hands the cash over after the delivery is marked delivered.": "السائق بيورّد الكاش بعد ما التوصيل يتسجل اتسلّم.",
    "The amount handed over must be at least 0.01 EGP.": "مبلغ التوريد لازم يكون 0.01 جنيه على الأقل.",
    # pos/insurance: the settlement names the drawer it pays into (was a pattern; the coverage test reads the catalog)
    "A drawer can only be named for a cash settlement.": "الصندوق بيتحدد للدفعة الكاش بس.",
    "The named drawer is not open.": "الصندوق اللي اخترته مش مفتوح.",
    # pos/discounts and inventory adjustments
    "Total discount cannot exceed the invoice value.": "إجمالي الخصم مينفعش يزيد عن قيمة الفاتورة.",
    "Return stock to a supplier from that supplier's page: it books the credit note against what you owe them. The stock adjustment screen only corrects the shelf.": "رجّع المخزون للمورد من صفحة المورد نفسه: كده يتسجل إشعار دائن على اللي عليك له. شاشة تسوية المخزون بتصحح الرف بس.",
}

# Pattern catalog for f-string details: (regex, arabic template with {n} placeholders
# filled from the match groups in order). Day names are re-mapped to Arabic.
PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"^Cash expense is above the approval limit \(([\d.]+) EGP\)\. Send it as a shift cash-out request for the owner to approve\.$"), "المصروف النقدي أعلى من حد الموافقة ({0} جنيه). سجّله كطلب سحب من الدرج ليوافق عليه المالك."),
    (re.compile(r"^(\S+) belongs to another branch\.$"), "{0} تابع لفرع تاني."),
    (re.compile(r"^(\S+) cannot be responsible for the drawer\.$"), "{0} مش ممكن يكون مسؤول عن الدرج."),
    (re.compile(r"^(\S+) is already in another open shift\.$"), "{0} موجود في شفت مفتوح تاني."),
    (re.compile(r"^(\S+) is already in an open shift\.$"), "{0} موجود في شفت مفتوح بالفعل."),
    (re.compile(r"^The accounting month (\d{4}-\d{2}) of this advance is closed\. The owner can reopen it to record this advance\.$"), "الشهر المحاسبي {0} للسلفة دي مقفول. المالك يقدر يفتحه من جديد عشان تسجل السلفة."),
    (re.compile(r"^The accounting month (\d{4}-\d{2}) of this advance is closed\. The owner can reopen it to cancel this advance\.$"), "الشهر المحاسبي {0} للسلفة دي مقفول. المالك يقدر يفتحه من جديد عشان يلغي السلفة."),
    (re.compile(r"^(\S+) is deactivated\.$"), "{0} موقوف."),
    (re.compile(r"^Leave range is too long \(max (\d+) days\)\.$"), "مدة الإجازة طويلة جدًا (الحد الأقصى {0} يوم)."),
    (re.compile(r"^Unknown leave kind\. Use one of: (.+)\.$"), "نوع الإجازة غير معروف. استخدم واحد من: {0}."),
    (re.compile(r"^Overlaps an existing leave \((.+) to (.+)\)\.$"), "بتتعارض مع إجازة موجودة (من {0} لـ {1})."),
    (re.compile(r"^Overlaps another slot: (\w+) (\S+)-(\S+)\.$"), "بتتعارض مع فترة تانية: {day0} {1}-{2}."),
    (re.compile(r"^Copy would overlap an existing slot on (\w+)\. Use replace to clear the target first\.$"), "النسخ هيتعارض مع فترة موجودة يوم {day0}. استخدم replace عشان تمسح الهدف الأول."),
    (re.compile(r"^Unknown permission keys: (.+)$"), "مفاتيح صلاحيات غير معروفة: {0}"),
    (re.compile(r"^Too many failed attempts\. Try again in (\d+) seconds\.$"), "محاولات غلط كتير. جرّب تاني بعد {0} ثانية."),
    (re.compile(r"^Permission denied\. Required role: (.+)$"), "مش مسموح. الدور المطلوب: {0}"),
    (re.compile(r"^Permission denied\. Required permission: (.+)$"), "مش مسموح. الصلاحية المطلوبة: {0}"),
    (re.compile(r"^Invalid settings\. (.+)$"), "إعدادات غير صحيحة. {0}"),
    # Stock errors raised while ringing up a sale (the cashier sees these in Arabic)
    (re.compile(r"^(.+): only (\d+) tablets in stock for this invoice \(boxes \+ strips \+ tablets together\)\.$"), "{0}: المتاح {1} حبة بس في المخزون للفاتورة دي (علب + شرايط + حبوب مع بعض)."),
    (re.compile(r"^(.+): Insufficient non-expired stock \(requested (\d+) tablets, available (\d+)\)\. Expired batches are blocked\.$"), "{0}: المخزون الصالح مش كفاية (المطلوب {1} حبة، المتاح {2}). التشغيلات المنتهية ممنوع بيعها."),
    (re.compile(r"^(.+): Insufficient non-expired stock \(requested (\d+), available (\d+)\)\. Expired batches are blocked\.$"), "{0}: المخزون الصالح مش كفاية (المطلوب {1}، المتاح {2}). التشغيلات المنتهية ممنوع بيعها."),
    (re.compile(r"^(.+): This medicine is not sold by tablet\.$"), "{0}: الدواء ده ما بيتباعش بالحبة."),
    (re.compile(r"^(.+): This medicine is not sold by strip\.$"), "{0}: الدواء ده ما بيتباعش بالشريط."),
    (re.compile(r"^(.+): Unknown unit\.$"), "{0}: وحدة البيع غير معروفة."),
    # stock transfers: status check on receive/cancel, and the FEFO shortage without the POS medicine-name prefix
    (re.compile(r"^This transfer is '(\w+)', not in transit\.$"), "التحويل ده حالته '{0}'، مش في الطريق."),
    (re.compile(r"^Insufficient non-expired stock \(requested (\d+), available (\d+)\)\. Expired batches are blocked\.$"), "المخزون الصالح مش كفاية (المطلوب {0}، المتاح {1}). التشغيلات المنتهية مش متاحة."),
    (re.compile(r"^Duplicate barcode (.+) in CSV rows (\d+) and (\d+)\.$"), "الباركود {0} مكرر في صفوف CSV {1} و {2}."),
    (re.compile(r"^Invalid numeric value in CSV row (\d+)\.$"), "قيمة رقمية غير صالحة في صف CSV رقم {0}."),
    (re.compile(r"^Negative price or stock not allowed in CSV row (\d+)\.$"), "السعر أو المخزون لا يمكن أن يكون سالب في صف CSV رقم {0}."),
    (re.compile(r"^Price is too large in CSV row (\d+)\.$"), "السعر كبير جدا في صف CSV رقم {0}."),
    (re.compile(r"^Batch '(.+)' already exists for this medicine at this branch\.$"), "التشغيلة '{0}' موجودة بالفعل لنفس الدواء في الفرع ده."),
    (re.compile(r"^Medicine #(\d+) not found\.$"), "الدواء رقم {0} مش موجود."),
    # customers: a payment bigger than the debt, a bad date range, a bad list limit
    (re.compile(r"^The customer owes ([\d.]+); cannot take more\.$"), "العميل عليه {0}؛ مش ممكن تستلم أكتر من كده."),
    (re.compile(r"^The customer owes ([\d.]+); cannot write off more\.$"), "العميل عليه {0}؛ مش ممكن تشطب أكتر من كده."),
    (re.compile(r"^This number is already on file for (.+)\.$"), "الرقم ده مسجل بالفعل للعميل {0}."),
    (re.compile(r"^The company owes ([\d.]+); cannot settle more\.$"), "الشركة عليها {0}؛ مش ممكن تسجل دفعة أكبر من كده."),
    (re.compile(r"^(from|to) must be YYYY-MM-DD\.$"), "{0} لازم يكون بالصيغة YYYY-MM-DD."),
    (re.compile(r"^limit must be between 1 and (\d+)\.$"), "الحد لازم يكون بين 1 و{0}."),
    # suppliers, purchase orders (purchasing module); {st0} is a PO or batch status word in Arabic
    (re.compile(r"^Medicine #(\d+) is inactive and cannot be ordered\.$"), "الدواء رقم {0} موقوف ومينفعش يتطلب."),
    (re.compile(r"^Cannot receive purchase order with status '(\w+)'\.$"), "مينفعش تستلم أمر شراء حالته '{st0}'."),
    (re.compile(r"^Purchase order (\S+) is above the approval limit and must be approved by the owner before goods are received\.$"), "أمر الشراء {0} فوق حد الموافقة ولازم المالك يوافق عليه قبل استلام البضاعة."),
    (re.compile(r"^Cannot cancel PO (\S+): ([\d.]+) EGP was already paid to the supplier\. Return the goods to the supplier instead so the credit is recorded\.$"), "مينفعش تلغي أمر الشراء {0}: اتدفع منه {1} جنيه للمورد. رجّع البضاعة للمورد بدل كده عشان الإشعار الدائن يتسجل."),
    (re.compile(r"^Cannot cancel PO (\S+): batch (.+) already has sold/moved stock\.$"), "مينفعش تلغي أمر الشراء {0}: التشغيلة {1} اتباع منها أو اتحرك مخزونها."),
    (re.compile(r"^PO item #(\d+) not found\.$"), "صنف أمر الشراء رقم {0} مش موجود."),
    (re.compile(r"^Cannot receive (\d+) units; only (\d+) remaining on order\.$"), "مينفعش تستلم {0} وحدة؛ المتبقي في الأمر {1} بس."),
    (re.compile(r"^Lot (.+) is under an open recall and cannot be received\.$"), "التشغيلة {0} عليها سحب مفتوح ومينفعش تتستلم."),
    (re.compile(r"^Batch '(.+)' already exists for this medicine at this branch\. Use the supplier's exact batch number or correct the existing batch\.$"), "التشغيلة '{0}' موجودة بالفعل لنفس الدواء في الفرع ده. استخدم رقم التشغيلة بالظبط زي ما هو عند المورد أو صحّح التشغيلة الموجودة."),
    (re.compile(r"^Settle the outstanding balance \(([\d.]+) EGP\) before deactivating this supplier\.$"), "سدّد الرصيد المستحق ({0} جنيه) قبل إيقاف المورد ده."),
    (re.compile(r"^Batch is (\w+); only active or recalled batches can be returned\.$"), "التشغيلة حالتها {st0}؛ مينفعش يترجع غير التشغيلات النشطة أو المسحوبة."),
    (re.compile(r"^Only (\d+) boxes? and (\d+) tablets? are in stock for this batch\.$"), "المتاح في المخزون من التشغيلة دي {0} عبوة و{1} قرص بس."),
    (re.compile(r"^Payment exceeds supplier balance due \(([\d.]+) EGP\)\.$"), "الدفعة أكبر من الرصيد المستحق للمورد ({0} جنيه)."),
    (re.compile(r"^The remittance is more than what is still owed \(([\d.]+) EGP\)\.$"), "المبلغ المورّد أكبر من اللي لسه مستحق ({0} جنيه)."),
    (re.compile(r"^The accounting month (\d{4}-\d{2}) of this remittance is closed\. The owner can reopen it to record this payment\.$"), "الشهر المحاسبي {0} للتوريد ده مقفول. المالك يقدر يفتحه من جديد عشان يتسجل الدفع."),
    (re.compile(r"^Cannot pay against purchase order (\S+): nothing was received on it \(status '(\w+)'\)\.$"), "مينفعش تدفع على أمر الشراء {0}: لسه ما اتستلمش منه حاجة (الحالة '{st1}')."),
    (re.compile(r"^Payment exceeds what is still owed on (\S+) \(([\d.]+) EGP\)\. Pay on account without a PO for the rest\.$"), "الدفعة أكبر من المتبقي على {0} ({1} جنيه). ادفع الباقي على الحساب من غير أمر شراء."),
    (re.compile(r"^Cannot deduct (\d+); batch only has (\d+)\.$"), "مينفعش تخصم {0}؛ التشغيلة فيها {1} بس."),
    (re.compile(r"^Batch #(\d+) not found\.$"), "التشغيلة رقم {0} مش موجودة."),
    (re.compile(r"^This count differs by ([\d.]+) \(over the owner's limit\)\. Send it as a stock count for the owner to approve\.$"), "فرق الجرد ده {0} (أعلى من حد المالك). ابعته كجرد مخزون عشان المالك يوافق عليه."),
    (re.compile(r"^Stock count #(\d+) is (\w+)\.$"), "الجرد رقم {0} حالته {st1}."),
    (re.compile(r"^Stock count #(\d+) is no longer waiting to be applied\.$"), "الجرد رقم {0} مبقاش مستني الاعتماد."),
    (re.compile(r"^Stock count #(\d+) is not waiting for approval\.$"), "الجرد رقم {0} مش مستني موافقة."),
    (re.compile(r"^The file is larger than (\d+) MB\.$"), "الملف أكبر من {0} ميجابايت."),
    (re.compile(r"^Barcode in CSV row (\d+) has spaces or non-ASCII characters\.$"), "الباركود في السطر {0} من الملف فيه مسافات أو حروف مش إنجليزية."),
    (re.compile(r"^Value out of range in CSV row (\d+) \(stock above (\d+), barcode over 80 or name over 160 characters\)\.$"), "قيمة برا الحد المسموح في السطر {0} من الملف (المخزون أكبر من {1}، أو الباركود أطول من 80 حرف، أو الاسم أطول من 160 حرف)."),
    # an open recall on a lot: the batch number is the one thing the person has to act on, so it stays in the sentence
    (re.compile(r"^Row (\d+): lot (.+) is under an open recall and cannot be added\. Nothing was imported\.$"), "السطر {0}: التشغيلة {1} عليها سحب من السوق مفتوح ومينفعش تتضاف. مفيش حاجة اتستوردت."),
    (re.compile(r"^Lot (.+) is under an open recall and cannot be added as opening stock\. Nothing was imported\.$"), "التشغيلة {0} عليها سحب من السوق مفتوح ومينفعش تتضاف كمخزون افتتاحي. مفيش حاجة اتستوردت."),
    (re.compile(r"^Lot (.+) is under an open recall and cannot be added\.$"), "التشغيلة {0} عليها سحب من السوق مفتوح ومينفعش تتضاف."),
    # the prescription list a controlled sale names: the medicines stay in the sentence, in the order raised
    (re.compile(r"^Prescription required for: (.+)$"), "لازم روشتة للأصناف دي: {0}"),
]


def wants_arabic(request: Request) -> bool:
    """Arabic only when the caller asked for it; English stays the default."""
    ui = (request.headers.get("x-ui-lang") or "").strip().lower()
    if ui:
        return ui.startswith("ar")
    al = (request.headers.get("accept-language") or "").strip().lower()
    return al.startswith("ar")


def translate_detail(detail: str) -> str:
    """English detail -> Arabic detail, or the original string when no rule matches."""
    hit = EXACT.get(detail)
    if hit is not None:
        return hit
    for rx, template in PATTERNS:
        m = rx.match(detail)
        if m:
            groups = list(m.groups())
            out = template
            for i, g in enumerate(groups):
                out = out.replace("{" + str(i) + "}", g)
                out = out.replace("{day" + str(i) + "}", _AR_DAY_NAMES.get(g, g))
                out = out.replace("{st" + str(i) + "}", _AR_STATUS_NAMES.get(g, g))
            return out
    return detail


def localize_detail(detail, request: Request):
    """Hook for the HTTP exception handler: translate only string details, only for ar."""
    if not isinstance(detail, str) or not wants_arabic(request):
        return detail
    return translate_detail(detail)

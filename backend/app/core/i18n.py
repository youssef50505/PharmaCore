"""Arabic translations for API error details (owner-owned routers).

The frontend shows `detail` as-is. Routers keep raising English HTTPException details
(the English default and every status code are unchanged); the HTTP exception handler
passes the detail through here when the caller asked for Arabic.

Language selection: the app sends its UI language in `X-UI-Lang` / `Accept-Language`
(frontend api.ts). Arabic is opt-in per request; anything not found in the catalog
passes through untouched, so machine codes the frontend pattern-matches
('session_locked', 'active_user_mismatch', 'reason_required: ...', ...) keep working.

Scope: owner-owned routers (shifts, advances, leaves, rota, and the owner
sections of admin: employees/branches/expenses/security/attendance) plus the customers
module (customer list, debt account, insurance policies, drivers) and the controlled-drug
register/dispensing service. The rest of the
teammate-owned routers (medicines, stock, POS/sales) are not covered here yet; their
strings simply never match the catalog.
"""
import re

from starlette.requests import Request

from app.shared.values import digits_ar

# One message for both screens: a purchase is a receipt, not an expense and not a drawer payment.
PURCHASE_NEEDS_RECEIPT = ("purchase_needs_receipt: buying stock is recorded by receiving its purchase order, not from "
                          "here. Receiving creates the batch and moves the stock.")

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
    "completed": "مكتمل", "in_transit": "في الطريق", "draft": "مسودة",
    "pending": "معلق", "ordered": "مطلوب", "partial": "استلام جزئي", "received": "مستلم", "cancelled": "ملغي",
    "active": "نشطة", "open": "مفتوح", "awaiting_approval": "مستني الموافقة", "applied": "اتطبق", "recalled": "مسحوبة", "disposed": "متلفة", "returned": "مرتجعة", "expired": "منتهية", "depleted": "منتهية الكمية",
}

# Exact-match catalog: English detail -> Arabic detail.
# Keys must stay byte-identical to the routers' English strings (including a missing
# trailing period where the router omits one). tests/test_error_i18n.py scans the
# covered routers and fails when a static detail is missing here.
EXACT: dict[str, str] = {
    # A new medicine without the barcode printed on its pack, and a barcode-review answer that is neither of the
    # two the screen offers (#1737). The pack's own number is the thing the pharmacist has in hand.
    "A printed barcode is required. Choose 'no barcode on the pack' to have one generated.":
        "باركود العلبة المطبوع مطلوب. لو العلبة مفيهاش باركود اختار «مفيش باركود على العلبة» ويتولّد كود داخلي.",
    "Action must be 'kept' or 'replaced'.":
        "الرد على مراجعة الباركود لازم يكون «احتفظ بيه» أو «بدّله بكود داخلي».",
    # A refusal the server used to send as the text of its own exception (`str(exc)`): the driver, pg_dump or a
    # library message reached the pharmacist. The sentence is fixed here, and the exception goes to the server log.
    "Another sale took this stock at the same moment. Check the quantity and try again.":
        "فيه عملية بيع تانية خدت الكمية دي في نفس اللحظة. راجع الكمية وجرّب تاني.",
    "The backup could not be created. Nothing changed; try again, and check the server log if it keeps failing.":
        "معرفناش نعمل النسخة الاحتياطية. مفيش حاجة اتغيرت. جرّب تاني، ولو المشكلة كملت شوف لوج السيرفر.",
    "This backup file cannot be read: it is damaged or was written with a different key.":
        "ملف النسخة الاحتياطية ده مش مقروء: يا إما تالف، يا إما متعمول بمفتاح تاني.",
    "This backup file cannot be used: it is damaged, or it is not a backup of this database.":
        "ملف النسخة الاحتياطية ده مش صالح: يا إما تالف، يا إما مش نسخة من قاعدة البيانات دي.",
    "This backup file cannot be restored: it is damaged, or it is not a backup of this database.":
        "مش هنقدر نسترجع من الملف ده: يا إما تالف، يا إما مش نسخة من قاعدة البيانات دي.",
    "The restore failed.": "الاسترجاع فشل.",
    "The backup just written could not be read back, so it was deleted.":
        "النسخة الاحتياطية اللي اتكتبت لسه مش مقروءة، فاتمسحت.",
    "This license file cannot be used here: bad signature, another computer, expired or damaged.":
        "ملف الترخيص ده مش مقبول هنا: التوقيع غلط، أو الملف متعمول لجهاز تاني، أو منتهي، أو تالف.",
    "This receipt cannot be re-issued in its current state. Check it and try again.":
        "الفاتورة دي مش هتتصدر تاني في حالتها الحالية. راجعها وجرّب تاني.",
    # The backup inspection messages (app/modules/platform/backups.py). They are ours and written for the owner,
    # so they travel in `detail` as they are; this is the Arabic the screen shows.
    "This backup is encrypted. Set PHARMACORE_BACKUP_KEY to the backup key first.":
        "النسخة الاحتياطية دي مشفّرة. حط مفتاح النسخ في PHARMACORE_BACKUP_KEY الأول.",
    "This backup cannot be decrypted: the backup key is wrong.":
        "مش هنقدر نفك تشفير النسخة دي: مفتاح النسخ غلط.",
    "pg_restore is not installed on this server; cannot inspect PostgreSQL backups.":
        "أداة pg_restore مش متسطّبة على السيرفر، فمش هنقدر نفحص نسخ PostgreSQL.",
    "Backup file is corrupted or not a valid pg_dump archive.":
        "ملف النسخة تالف، أو مش أرشيف pg_dump صالح.",
    "Backup file is corrupted or not a valid SQLite database.":
        "ملف النسخة تالف، أو مش قاعدة بيانات SQLite صالحة.",
    "Backup file is incomplete (missing core pharmacy tables).":
        "النسخة ناقصة: جداول الصيدلية الأساسية مش موجودة فيها.",
    "invalid backup name": "اسم ملف النسخة غير صالح.",
    "backup path escapes the backup folder": "مسار الملف بيخرج بره مجلد النسخ.",
    # The queue the shrink-only guard tracks (backend/tests/test_error_messages_arabic_coverage.py), batch 1: the
    # refusals whose detail is one fixed sentence. A machine token (`session_closed`, `not_locked`, ...) is not
    # translated here on purpose - the frontend matches on it - so those got a row in errorMessages.ts instead.
    "Only the owner can reset a PIN.": "تصفير الرقم السري للمالك بس.",
    "Only the owner can do this.": "الحاجة دي للمالك بس.",
    "Only the owner can change the books.": "تعديل الدفاتر للمالك بس.",
    "Only the owner or an admin can merge customer cards.": "دمج كروت العملاء للمالك أو الأدمن بس.",
    "A card cannot be merged into itself.": "مينفعش تدمج الكارت في نفسه.",
    "Preview the merge first; the merge carries the snapshot of what was previewed.":
        "اعمل معاينة للدمج الأول؛ الدمج بيمشي على اللي اتشاف في المعاينة.",
    "One of the two cards changed after the preview. Preview the merge again.":
        "واحد من الكارتين اتغيّر بعد المعاينة. اعمل معاينة تاني.",
    "No opening balance is recorded for this party.": "مفيش رصيد افتتاحي مسجّل للطرف ده.",
    "Not allowed.": "مش مسموح.",
    "Diagnostics bundle is too large.": "ملف التشخيص أكبر من المسموح.",
    "Not a diagnostics bundle.": "الملف ده مش ملف تشخيص.",
    "A held invoice needs at least one line.": "الفاتورة المعلّقة لازم يكون فيها سطر واحد على الأقل.",
    "This held invoice is not here.": "الفاتورة المعلّقة دي مش موجودة.",
    # The framework's own sentences. FastAPI and Starlette raise these themselves - a path that does not exist, a
    # method that is not allowed, a bare 500 - and no router wrote them, so the catalog missed them and an Arabic
    # screen answered "Not Found" in English on every wrong link. Every status default the handlers can produce
    # has a line here.
    "Not Found": "الصفحة أو الطلب ده مش موجود.",
    "Method Not Allowed": "الطلب ده مش مسموح بالطريقة دي.",
    "Unauthorized": "لازم تسجّل الدخول الأول.",
    "Forbidden": "مالكش صلاحية تعمل العملية دي.",
    "Bad Request": "الطلب غير صالح.",
    "Internal Server Error": "حصل خطأ في السيرفر. جرّب تاني.",
    "Conflict": "حصل تعارض مع طلب تاني. حدّث الصفحة وجرّب تاني.",
    "Unprocessable Entity": "البيانات المرسلة غير صالحة.",
    "Too Many Requests": "حاولت كتير في وقت قصير. استنى شوية وجرّب تاني.",
    "Service Unavailable": "السيرفر مش متاح دلوقتي. جرّب تاني بعد شوية.",
    "Request Timeout": "الطلب خد وقت أطول من المسموح. جرّب تاني.",
    "Gateway Timeout": "السيرفر مش رد في الوقت. جرّب تاني.",
    "Bad Gateway": "حصلت مشكلة في الاتصال بالسيرفر. جرّب تاني.",
    "Gone": "الحاجة دي مبقاش ليها وجود.",
    "Precondition Failed": "البيانات اتغيرت من ساعتها. حدّث الصفحة وجرّب تاني.",
    "Precondition Required": "الطلب ناقص شرط لازم.",
    "Payload Too Large": "البيانات المرسلة أكبر من المسموح.",
    "Request Entity Too Large": "البيانات المرسلة أكبر من المسموح.",
    "Unsupported Media Type": "نوع الملف المرسل غير مدعوم.",
    "Not Acceptable": "صيغة الطلب غير مقبولة.",
    "Not Implemented": "الخاصية دي مش متاحة دلوقتي.",
    "Payment Required": "العملية دي محتاجة دفع.",
    "Locked": "السجل مقفول.",
    "No image.": "مفيش صورة للصنف ده.",
    "Invalid image data.": "بيانات الصورة غير صالحة.",
    "Medicine not found.": "الدواء غير موجود.",
    "Only the owner can approve a selling-price change past the limit.": "موافقة تغيير سعر البيع فوق الحد دي للمالك بس.",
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
    "This batch has already sold, moved or been adjusted, so its expiry cannot be changed. Add a new batch with the correct expiry for the stock that is left, then write this one off.": "التشغيلة دي اتباع منها أو اتحرك مخزونها أو اتعدلت، فتاريخ صلاحيتها مينفعش يتعدل. ضيف تشغيلة جديدة بتاريخ الصلاحية الصح للكمية اللي فاضلة، وبعدين اتلف التشغيلة دي.",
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
    "Cash goes into the drawer: open a shift on your drawer before taking a cash payment from the customer.": "الكاش بيتحط في الدرج. افتح وردية على درجك قبل ما تسجل دفعة كاش من العميل.",
    "return_wrong_branch: this sale was made in another branch. The refund has to come out of the drawer that took the money, in that branch.": "return_wrong_branch: الفاتورة دي اتعملت في فرع تاني. المرتجع لازم يخرج من الدرج اللي استلم الفلوس، في الفرع ده.",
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
    "Expense payment method must be cash, bank, bank transfer, instapay, card or wallet.":
        "طريقة دفع المصروف لازم تكون كاش أو بنك أو تحويل بنكي أو إنستا باي أو كارت أو محفظة.",
    "Payroll payment method must be cash, bank, bank transfer, instapay, card or wallet.":
        "طريقة دفع المرتبات لازم تكون كاش أو بنك أو تحويل بنكي أو إنستا باي أو كارت أو محفظة.",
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
    "Refund method must be cash, card, instapay or wallet.": "طريقة الاسترداد لازم تكون كاش أو كارت أو إنستا باي أو محفظة.",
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
    # a purchase is a receipt, not an expense or a drawer payment
    PURCHASE_NEEDS_RECEIPT: "purchase_needs_receipt: شراء بضاعة بيتسجل من استلام أمر الشراء، مش من هنا. "
                            "الاستلام هو اللي بيعمل الدفعة ويحدّث المخزون.",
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
    "payroll_month_not_locked": "اقفل شهر الرواتب الأول عشان المبالغ تتثبت.",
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
    "A remittance must name the authority it pays: insurance, tax or employer share.":
        "التوريد لازم يحدد الجهة اللي بيتدفع لها: التأمينات، أو الضريبة، أو حصة الشركة.",
    "There is nothing left to remit: the insurance, income tax and employer share payables are already settled.":
        "مفيش حاجة متبقية للتوريد: مستحقات التأمينات والضريبة وحصة الشركة كلها اتسددت.",
    "Another request is still holding this record. Nothing was changed; try again.":
        "طلب تاني لسه ماسك السجل ده. مفيش حاجة اتغيرت؛ جرّب تاني.",
}

# Pattern catalog for f-string details: (regex, arabic template with {n} placeholders
# filled from the match groups in order). Day names are re-mapped to Arabic.
PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"^This adjustment moves ([\d.,]+) of stock value, over the owner's limit\. The owner has to record it\.$"), "التسوية دي بتحرّك مخزون بقيمة {0}، أكبر من حد المالك. لازم المالك يسجّلها بنفسه."),
    (re.compile(r"^Backup file failed its integrity check: (.+)$"), "النسخة فشلت في فحص السلامة: {0}"),
    (re.compile(r"^VAT treatment must be one of (.+); got (.+)\.$"), "نوع ضريبة القيمة المضافة لازم يكون واحد من {0}؛ جالك {1}."),
    (re.compile(r"^(.+) is not a reason for (\w+); use one of (.+)\.$"), "{0} مش سبب صالح لـ {1}؛ استخدم واحد من {2}."),
    (re.compile(r"^No medicine with id (\d+)\.$"), "مفيش دواء بالرقم {0}."),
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
    # {st0}: the status is a word of ours, so it is named in the reader's language too
    (re.compile(r"^This transfer is '(\w+)', not in transit\.$"), "التحويل ده حالته '{st0}'، مش في الطريق."),
    (re.compile(r"^Insufficient non-expired stock \(requested (\d+), available (\d+)\)\. Expired batches are blocked\.$"), "المخزون الصالح مش كفاية (المطلوب {0}، المتاح {1}). التشغيلات المنتهية مش متاحة."),
    # the same refusal with the unit spelled out and no medicine name in front: this is the one a transfer raises,
    # and it was the only refusal on the transfers screen still answered in English (#1791)
    (re.compile(r"^Insufficient non-expired stock \(requested (\d+) tablets, available (\d+)\)\. Expired batches are blocked\.$"), "المخزون الصالح مش كفاية (المطلوب {0} حبة، المتاح {1}). التشغيلات المنتهية ممنوع بيعها."),
    (re.compile(r"^Duplicate barcode (.+) in CSV rows (\d+) and (\d+)\.$"), "الباركود {0} مكرر في صفوف CSV {1} و {2}."),
    (re.compile(r"^Invalid numeric value in CSV row (\d+)\.$"), "قيمة رقمية غير صالحة في صف CSV رقم {0}."),
    (re.compile(r"^Negative price or stock not allowed in CSV row (\d+)\.$"), "السعر أو المخزون لا يمكن أن يكون سالب في صف CSV رقم {0}."),
    (re.compile(r"^Price is too large in CSV row (\d+)\.$"), "السعر كبير جدا في صف CSV رقم {0}."),
    (re.compile(r"^Batch '(.+)' already exists for this medicine at this branch\.$"), "التشغيلة '{0}' موجودة بالفعل لنفس الدواء في الفرع ده."),
    # two rows of one lot cannot carry one expiry: the refusal names the date that is taken and the way out (#1906)
    (re.compile(r"^Lot '(.+)' already has a batch in this branch expiring on (\d{2}/\d{2}/\d{4})\. Choose a different expiry date for this batch, or correct that one instead\.$"), "التشغيلة '{0}' فيها بالفعل دفعة في الفرع ده بتنتهي في {1}. اختار تاريخ انتهاء تاني للدفعة دي، أو صحّح الدفعة التانية."),
    (re.compile(r"^Batch '(.+)' with expiry (\d{2}/\d{2}/\d{4}) already exists for this medicine at this branch\. Add the stock to that batch, or use the expiry date printed on the box\.$"), "التشغيلة '{0}' بتاريخ انتهاء {1} موجودة بالفعل لنفس الدواء في الفرع ده. ضيف الكمية على الدفعة دي، أو استخدم تاريخ الانتهاء اللي على العلبة."),
    (re.compile(r"^Medicine #(\d+) not found\.$"), "الدواء رقم {0} مش موجود."),
    # a lot with no supplier cannot go back to one (#1787): the refusal names the lot and the way out
    (re.compile(r"^Batch (.+) has no supplier on it; nothing could be credited\. Dispose of it instead, so the loss is recorded\.$"), "الدفعة {0} ملهاش مورد، فمفيش حد هيتسجل له رصيد. اعملها إعدام بدل كده عشان الخسارة تتسجل."),
    # customers: a payment bigger than the debt, a bad date range, a bad list limit
    (re.compile(r"^The customer owes ([\d.]+); cannot take more\.$"), "العميل عليه {0}؛ مش ممكن تستلم أكتر من كده."),
    (re.compile(r"^The customer owes ([\d.]+); cannot write off more\.$"), "العميل عليه {0}؛ مش ممكن تشطب أكتر من كده."),
    (re.compile(r"^This number is already on file for (.+)\.$"), "الرقم ده مسجل بالفعل للعميل {0}."),
    (re.compile(r"^The company owes ([\d.]+); cannot settle more\.$"), "الشركة عليها {0}؛ مش ممكن تسجل دفعة أكبر من كده."),
    (re.compile(r"^This customer already has an active policy with this company \(policy #(\d+)\)\. Edit that one, or switch it off first\.$"), "العميل عنده وثيقة نشطة بالفعل مع الشركة دي (وثيقة #{0}). عدّل الوثيقة الموجودة أو وقّفها الأول."),
    (re.compile(r"^A drawer can only be named for a cash settlement\.$"), "الصندوق بيتحدد للدفعة الكاش بس."),
    (re.compile(r"^The named drawer is not open\.$"), "الصندوق اللي اخترته مش مفتوح."),
    # a settlement taken back (#1981): the reason, the missing row, the second attempt, the closed drawer
    (re.compile(r"^Give a reason for reversing this settlement\.$"), "اكتب سبب عكس التسوية دي."),
    (re.compile(r"^No such settlement for this company\.$"), "مفيش تسوية بالرقم ده للشركة دي."),
    (re.compile(r"^This settlement was already reversed\.$"), "التسوية دي اتعكست بالفعل."),
    (re.compile(r"^The drawer of shift #(.+?) is closed; reopen it before reversing this cash settlement\.$"), "صندوق وردية #{0} مقفول؛ افتحه تاني قبل ما تعكس الدفعة الكاش دي."),
    # the returns path (#1710): the medicine, how many are coming back and how many can, in Arabic digits
    (re.compile(r"^Cannot return (\d+) tablets of (.+): only (\d+) left to return\.$"), "{1}: مينفعش ترجّع {d0} حبة. اللي لسه ممكن يترجع من الفاتورة دي {d2} حبة بس."),
    (re.compile(r"^(from|to) must be YYYY-MM-DD\.$"), "{0} لازم يكون بالصيغة YYYY-MM-DD."),
    (re.compile(r"^limit must be between 1 and (\d+)\.$"), "الحد لازم يكون بين 1 و{0}."),
    # suppliers, purchase orders (purchasing module); {st0} is a PO or batch status word in Arabic
    (re.compile(r"^Medicine #(\d+) is inactive and cannot be ordered\.$"), "الدواء رقم {0} موقوف ومينفعش يتطلب."),
    (re.compile(r"^Cannot receive purchase order with status '(\w+)'\.$"), "مينفعش تستلم أمر شراء حالته '{st0}'."),
    (re.compile(r"^Purchase order (\S+) is above the approval limit and must be approved by the owner before goods are received\.$"), "أمر الشراء {0} فوق حد الموافقة ولازم المالك يوافق عليه قبل استلام البضاعة."),
    (re.compile(r"^Cannot cancel PO (\S+): ([\d.]+) EGP was already paid to the supplier\. Return the goods to the supplier instead so the credit is recorded\.$"), "مينفعش تلغي أمر الشراء {0}: اتدفع منه {1} جنيه للمورد. رجّع البضاعة للمورد بدل كده عشان الإشعار الدائن يتسجل."),
    (re.compile(r"^Cannot cancel PO (\S+): batch (.+) already has sold/moved stock\.$"), "مينفعش تلغي أمر الشراء {0}: التشغيلة {1} اتباع منها أو اتحرك مخزونها."),
    (re.compile(r"^Cannot cancel PO (\S+): batch (.+) also holds stock from another delivery\.$"), "مينفعش تلغي أمر الشراء {0}: التشغيلة {1} فيها مخزون من استلام تاني كمان."),
    (re.compile(r"^Cannot cancel PO (\S+): its delivery was poured into a batch another order opened, so the two cannot be separated\.$"), "مينفعش تلغي أمر الشراء {0}: استلامه اتحط في تشغيلة فتحها أمر شراء تاني، ومينفعش نفصلهم."),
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
    # a selling price moved past the shop's limit: the old price, the new one, the percentage and the limit all stay
    # in the sentence, because the person confirming has to see every one of them
    (re.compile(r"^Changing the selling price from (.+?) to (.+?) is (.+?)%, above the (.+?) limit\. Confirm the new price to save it\.$"),
     "تغيير سعر البيع من {0} لـ{1} نسبة {2}%، والحد {3}%. أكّد السعر الجديد عشان يتحفظ."),
    (re.compile(r"^The selling price is (.+?), so this move to (.+?) has no percentage to measure; the limit is (.+?)\. Confirm the new price to save it\.$"),
     "سعر البيع {0}، فمفيش نسبة تتقاس بيها الحركة دي لـ{1}؛ والحد {2}%. أكّد السعر الجديد عشان يتحفظ."),
]


# The framework's own sentences - a path that does not exist, a method that is not allowed, a body over the limit.
# No router wrote them, so they are not in the catalog, and an Arabic screen used to answer them in English. They are
# keyed by status, not by phrase: the phrase is the library's, and it moves under us (413 is "Request Entity Too
# Large" on one Python and "Content Too Large" on the next), while the status is ours.
STATUS_DEFAULTS: dict[int, str] = {
    400: "الطلب غير صالح.",
    401: "لازم تسجّل الدخول الأول.",
    403: "مالكش صلاحية تعمل العملية دي.",
    404: "الصفحة أو الطلب ده مش موجود.",
    405: "الطلب ده مش مسموح بالطريقة دي.",
    406: "صيغة الطلب غير مقبولة.",
    409: "حصل تعارض مع طلب تاني. حدّث الصفحة وجرّب تاني.",
    410: "الحاجة دي مبقاش ليها وجود.",
    412: "البيانات اتغيرت من ساعتها. حدّث الصفحة وجرّب تاني.",
    413: "البيانات المرسلة أكبر من المسموح.",
    415: "نوع الملف المرسل غير مدعوم.",
    422: "البيانات المرسلة غير صالحة.",
    423: "السجل مقفول.",
    428: "الطلب ناقص شرط لازم.",
    429: "حاولت كتير في وقت قصير. استنى شوية وجرّب تاني.",
    500: "حصل خطأ في السيرفر. جرّب تاني.",
    501: "الخاصية دي مش متاحة دلوقتي.",
    502: "حصلت مشكلة في الاتصال بالسيرفر. جرّب تاني.",
    503: "السيرفر مش متاح دلوقتي. جرّب تاني بعد شوية.",
    504: "السيرفر مش رد في الوقت. جرّب تاني.",
}


def translate_status_default(status: int, detail):
    """Arabic for a detail that is only the framework's own phrase for this status; anything a router wrote is left
    alone (it goes through the catalog). Matched on the status, so a Python upgrade cannot quietly untranslate it."""
    from http import HTTPStatus

    if not isinstance(detail, str):
        return detail
    try:
        phrase = HTTPStatus(status).phrase
    except ValueError:
        return detail
    if detail != phrase:
        return detail
    return STATUS_DEFAULTS.get(status, detail)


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
                # {dN}: a count in Arabic-Indic digits, the way the screen writes numbers (#1710). Only the marker
                # the template actually carries is converted: not every group is a number.
                if "{d" + str(i) + "}" in out:
                    out = out.replace("{d" + str(i) + "}", digits_ar(g))
            return out
    return detail


def localize_detail(detail, request: Request):
    """Hook for the HTTP exception handler: translate only string details, only for ar."""
    if not isinstance(detail, str) or not wants_arabic(request):
        return detail
    return translate_detail(detail)

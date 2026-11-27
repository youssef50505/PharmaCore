# مراجعة نقل البيانات (تصدير، استيراد، نسخ احتياطي)

ملخص بحث وفحص: إيه اتصلّح، وإيه اتسابله ملاحظة لصاحب المنطقة.

## اتصلّح
1. **تقرير المالية (Excel/PDF) كان بيتجاهل فلتر الفرع.** `report_type=financial` كان بيجيب مصروفات كل الفروع. اتصلّح في `routers/admin.py`، واختبار `tests/test_export_financial_branch.py` (فرع 1 بس، من غير فلتر الكل). التقرير للمالك بس، فمفيش تسريب لموظف، لكن الأرقام كانت غلط لما المالك يختار فرع.
2. **CSV: الأرقام السالبة كانت بتتحول لنص.** `sanitize_csv_cell` كان بيحط `'` قبل أي خلية بتبدأ بـ `-` أو `+`، فمبلغ زي `-50.00` يبقى نص في Excel. دلوقتي الأرقام العادية بتفضل زي ما هي، وأي حاجة تانية بتبدأ بـ `= + - @` أو TAB/CR بتتحصّن زي الأول. اختبار `tests/test_csv_sanitize.py`.

## اتفحص وسليم
- ملفات CSV بترجع UTF-8 مع BOM (سجل التدقيق، تصدير البيانات الكامل، كتالوج الأدوية). من غير BOM، Excel بيبوّظ العربي.
- تصدير البيانات الكامل بيتكتب بالـ stream في ملف مؤقت وبيتمسح، في snapshot واحد (REPEATABLE READ على PostgreSQL).
- تسوية السلف (`/api/advances/settle`) آمنة للتكرار: الضغطة التانية بترجّع 0.

## ملاحظات لمناطق الزملاء (متسجلة في teammate-handoff.md، مش متغيرة)
- استيراد CSV الأدوية: 500 لو نفس الباركود مرتين في الملف، و`nan`/`inf` في الأسعار، واستعلام لكل صف، وفحص الحجم بعد قراءة الملف كله.

## مصادر
- OWASP، CSV Injection: https://owasp.org/www-community/attacks/CSV_Injection ، وWSTG: https://wstg.owasp.org/latest/11-Injection/20-CSV_Injection/ (البادئة `'` للخلايا اللي بتبدأ بـ `= + - @` ومش رقم عادي).
- Microsoft، فتح CSV بـ UTF-8 في Excel: بيفتحه صح لو فيه BOM: https://support.microsoft.com/en-us/excel/opening-csv-utf-8-files-correctly-in-excel
- FastAPI، حدود حجم الطلب ورفع الملفات: https://fastapi.tiangolo.com/advanced/request-body-limits/ و https://fastapi.tiangolo.com/reference/uploadfile/

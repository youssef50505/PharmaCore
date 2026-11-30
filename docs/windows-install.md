# تثبيت PharmaCore على ويندوز / Installing on Windows

## التثبيت
1. نزّل ملف `PharmaCore-ERP-Setup-<الإصدار>.exe` من صفحة الإصدارات: https://github.com/youssef50505/PharmaCore/releases
2. شغّل الملف واتبع الخطوات. التثبيت لمستخدم واحد ومش محتاج صلاحيات أدمن.
3. أول تشغيل بيفتح **معالج الإعداد**: اسم الصيدلية والفرع وحساب المالك. مفيش حسابات تجريبية ولا بيانات تجريبية.

## رسالة SmartScreen (Windows protected your PC)
النسخة الحالية **غير موقّعة رقمياً** (الشهادة الرقمية مدفوعة)، فويندوز ممكن يعرض "Windows protected your PC".
- دوس **More info** (معلومات إضافية) ثم **Run anyway** (تشغيل على أي حال).
- اتأكد إن الملف نازل من صفحة الإصدارات الرسمية فوق، وقارن بصمة SHA-256 اللي مكتوبة في ملاحظات الإصدار.
- لما نشتري شهادة توقيع الرسالة دي هتختفي مع الوقت.

## الترقية
- التطبيق بيعمل **نسخة احتياطية تلقائية قبل أي ترقية** لقاعدة البيانات. لو النسخة الاحتياطية فشلت الترقية بتتوقف والبيانات زي ما هي.
- بيانات الصيدلية بتفضل موجودة لما تعمل إلغاء تثبيت.
- للرجوع لنسخة أقدم: ثبّت الإصدار القديم، وبعدين استرجع النسخة الاحتياطية اللي اتعملت قبل الترقية (الإعدادات > النسخ الاحتياطي).

## English summary
Download the installer from the Releases page, run it, finish the first-run wizard. The build is currently **unsigned**, so Windows SmartScreen may warn: choose More info, then Run anyway, and verify the SHA-256 from the release notes. Before every database upgrade the app writes a backup and stops if the backup fails; uninstalling keeps pharmacy data. To roll back, install the older version and restore the pre-upgrade backup.

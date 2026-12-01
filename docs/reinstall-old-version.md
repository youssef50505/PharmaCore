# الرجوع لإصدار أقدم / Reinstalling an older version

## العربية

متى تحتاج ده؟ لو إصدار جديد فيه مشكلة بتمنع الشغل، ممكن ترجع لإصدار أقدم لحد ما الإصلاح ينزل. بيانات الصيدلية بتفضل على الجهاز طول الوقت.

### الخطوات

1. **خد نسخة احتياطية دلوقتي** من الإعدادات ثم النسخ الاحتياطي، قبل أي حاجة.
2. افتح صفحة **[الإصدارات](https://github.com/youssef50505/PharmaCore/releases)** ونزّل ملف `PharmaCore-ERP-Setup-*.exe` بتاع الإصدار القديم اللي عايزه. كل الإصدارات السابقة بتفضل موجودة على الصفحة دي.
3. شغّل الملف وثبّته عادي فوق الموجود. مفيش حاجة بتتمسح: بيانات الصيدلية والإعدادات مكانها `%APPDATA%\PharmaCore ERP` ومش جزء من التثبيت.
4. **مهم: قاعدة البيانات.** لو الإصدار الجديد كان رقّى قاعدة البيانات، الإصدار القديم هيرفض يفتحها وهيقولك إن القاعدة أحدث منه. في الحالة دي استرجع النسخة الاحتياطية اللي البرنامج عملها تلقائياً قبل الترقية من الإعدادات ثم النسخ الاحتياطي ثم استرجاع. لو الترقية ماكانتش غيّرت قاعدة البيانات، البرنامج هيشتغل على طول من غير استرجاع.
5. عطّل التحديث التلقائي مؤقتاً لو عايز تفضل على الإصدار القديم: لما يظهرلك إشعار التحديث متضغطش تثبيت. التطبيق مش بينزل ولا بيثبت التحديث لوحده، القرار دايماً ليك.

### ملاحظات أمان

- نزّل الإصدار القديم من صفحة الإصدارات الرسمية بس، وقارن بصمة SHA-256 المكتوبة في ملاحظات الإصدار.
- ويندوز ممكن يعرض رسالة SmartScreen لأن الملف غير موقّع حالياً: دوس **More info** ثم **Run anyway** بعد ما تتأكد من البصمة.

## English

When would you need this? If a new release has a problem that stops daily work, you can go back to an older release until a fix is published. The pharmacy's data stays on the PC the whole time.

### Steps

1. **Take a backup now** from Settings then Backup, before anything else.
2. Open the **[Releases page](https://github.com/youssef50505/PharmaCore/releases)** and download the `PharmaCore-ERP-Setup-*.exe` of the older version you want. Every previous installer stays on that page.
3. Run it and install over the existing copy. Nothing is deleted: pharmacy data and settings live in `%APPDATA%\PharmaCore ERP` and are not part of the installation.
4. **Important: the database.** If the newer release had upgraded the database, the older app will refuse to open it and will tell you the database is newer. In that case restore the backup the app made automatically before the upgrade, from Settings then Backup then Restore. If the upgrade did not change the database, the app starts normally with no restore.
5. To stay on the older version, do not confirm the update when the notification appears. The app never downloads or installs an update by itself; the choice is always yours.

### Safety notes

- Download older installers only from the official Releases page, and compare the SHA-256 fingerprint in the release notes.
- Windows may show a SmartScreen warning because the installer is currently unsigned: choose **More info** then **Run anyway** after verifying the fingerprint.

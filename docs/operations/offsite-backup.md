# Second backup copy / النسخة الاحتياطية الثانية

Every backup the system makes (scheduled, manual, or pre-upgrade) can be mirrored automatically to a
**second folder** you choose: an external drive, or a network path to a second shop PC over the LAN.
The primary backup folder sits on the same machine as the database, so a dead, stolen or burnt PC
would lose both; the second copy is what survives that.

كل نسخة احتياطية (مجدولة أو يدوية أو قبل الترقية) ممكن تتنسخ تلقائياً في **مكان تاني** تختاره:
فلاشة/هارد خارجي، أو مسار شبكة لجهاز تاني في الصيدلية. النسخة الأساسية على نفس جهاز قاعدة البيانات،
فلو الجهاز اتسرق أو اتعطل بتضيع الاتنين — النسخة التانية هي اللي بتنجو.

## Setup / الإعداد
1. Settings page: set **backup_second_dir** to an absolute path, for example `E:\pharmacore-backups`
   (external drive) or `\\OTHER-PC\pharmacore-backups` (second PC on the LAN).
   من صفحة الإعدادات: حط مسار كامل في `backup_second_dir`.
2. Leave it empty to turn the second copy off. اتركه فاضي لإيقاف النسخة التانية.
3. Retention follows the same **backup_keep_last** setting, applied separately in the second folder.
   الاحتفاظ بيتبع نفس إعداد `backup_keep_last` وبيتطبق لوحده في المجلد التاني.

## Behavior / السلوك
- Only the owner's setting turns it on; the path must be absolute and must not be the primary backup
  folder itself.
- If the second folder is unreachable (drive unplugged, LAN PC asleep) the local backup still
  succeeds and the miss is written to the log. Restore needs only one good copy.
  لو المكان التاني مش متاح، النسخة المحلية بتكمل عادي والمشكلة بتتسجّل في اللوج.
- The mirror copies the **encrypted** file when backup encryption is on, so the second PC never sees
  readable data.
- Nothing is uploaded anywhere: no cloud, no accounts, no cost. A cloud destination can be added
  later without changing this flow (the destination is a pluggable put/list/prune interface,
  `backend/app/modules/platform/backup_destinations.py`).

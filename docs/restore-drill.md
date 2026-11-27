# Restore drill / تمرين الاسترجاع

Do this once before the first real customer, and again after any change to backups or the database engine.
اعمله مرة قبل أول عميل، وبعد أي تغيير في النسخ الاحتياطي أو نوع قاعدة البيانات.

A backup that was never restored is not a backup. Use a **copy of the system, never the live pharmacy**.

## Before you start
- A staging copy with demo or real-like data (sales, shifts, stock, finance entries).
- Note the current numbers from the app (owner login): today's sales total, medicines count, stock value, drawer expected cash, number of audit entries.

## Steps (PostgreSQL, docker compose)
1. Record the numbers above in a text file.
2. Take the backup:
   `docker compose exec -T db pg_dump -U pharmacore -Fc pharmacore > drill.dump`
3. Check the file is not empty: `ls -l drill.dump` (should be more than a few KB) and `pg_restore -l drill.dump | head`.
4. Break something on purpose: delete a medicine or run a test sale, so the data differs from the backup.
5. Restore:
   `docker compose exec -T db pg_restore -U pharmacore -d pharmacore --clean --if-exists < drill.dump`
6. Restart the API: `docker compose restart api`. Watch the log for startup warnings.
7. Every earlier session ends on restore, so sign in again. Log in as owner and compare every number from step 1. The deliberate change from step 4 must be gone.
8. Log in as cashier and shift roles to confirm users and permissions came back.
9. Write down: date, backup size, restore time, who did it, pass or fail.

## Steps (SQLite, single machine)
1. Stop the API, or use the in-app backup (Security and backups page).
2. Copy the `.db` file to another folder.
3. Change data, stop the API, replace the `.db` with the copy, start the API.
4. Compare the numbers as above.

## Pass criteria
- All recorded numbers match.
- Login works for every role.
- Restore time is known and the owner accepts it (a small pharmacy should be under 15 minutes).
- The backup is stored **off the machine** (second disk, cloud storage, or another computer).

## Known gaps
- The in-app backup, restore and scheduled backup work on SQLite only. On PostgreSQL use the commands above until the security agent's PostgreSQL backup work lands (see docs/production-readiness.md, P0-3).
- Uploaded files outside the database, if any are added later, need their own copy step.

# Owner decisions / قرارات محتاجة رأي المالك

Everything on this page needs one answer from the owner (يوسف). Each item says what the question is, why it
blocks work, and what happens if nobody answers. When an item is answered, move it to **Answered** with the
date and the answer.

## Open

### 1. LICENSE (ترخيص الكود) — Answered

Answered `2026-11-30`: the repository is public and carries **GPL-3.0** (`LICENSE`), and the README has the
Code signing policy section that SignPath requires. The license question no longer blocks anything; the open
part is whether PharmaCore is also sold as closed software, which GPL-3.0 does not allow for the same code.

### 2. Windows code-signing certificate (شهادة توقيع الويندوز) — Answered

Answered `2026-11-30`: free signing through **SignPath Foundation** for the GPL-3.0 project, not a paid OV/EV
certificate. Until the SignPath secrets are set the installer ships unsigned, with the SHA-256 in the release
notes and the "More info -> Run anyway" step in the install guide
([desktop-release.md](operations/desktop-release.md)).

### 3. Default theme palette (لون الواجهة الافتراضي) — Answered

Moved to **Answered** below (`2026-11-28`).

### 4. ETA e-invoice credentials (بيانات منظومة الفاتورة الإلكترونية)

Question: does the first pilot pharmacy already have an ETA (مصلحة الضرائب المصرية) account with the
client ID/secret and the POS device registration, or do we ship without e-invoicing and add it after the
first customer?
Why it matters: the integration cannot be tested or enabled without the pharmacy's own credentials, and the
code path stays untested until someone supplies them.
Default if unanswered: build behind a settings flag, off by default, and enable it per pharmacy once the
credentials arrive.

### 5. Where installed apps get updates (مكان تحديثات التطبيق) — pending owner decision

Question: make the repository public, or publish release files to a separate public "releases only" repository?
Why it matters: GitHub does not serve release files of a private repository to anyone who is not signed in. The
installed app checks `releases/latest/download/latest.yml`, so every pharmacy gets "update server unreachable"
until the feed is public. Releases marked pre-release (`-rc1`) are also skipped by `releases/latest`, so the first
candidate is installed by hand anyway.
Status: on `2026-12-06` the owner asked for the repository to stay **private**. That request is still pending and
this item stays open until he decides. If the repository does go private, GitHub stops serving release files to
anyone not signed in and the update check goes with it.
Default if unanswered: no automatic update notice. Send each new installer to the pharmacies directly from the
GitHub Release (download it as the owner and share it).

### 6. Silent in-place updates (التحديث التلقائي الصامت)

Question: after the update feed is public and the installer is signed, do you want the app to download and
install updates by itself (electron-updater), or keep "update available, click to download"?
Why it matters: silent updates on a pharmacy PC mean a bad release reaches every shop at once, and it works
best with a signed installer.
Default if unanswered: keep the current notice-and-download behaviour.

### 7. Server secret from the environment on the LAN server (سر السيرفر على جهاز الشبكة)

Question: on the multi-device LAN server, should the installer set PHARMACORE_SECRET_KEY as a machine
environment variable instead of letting the backend auto-generate the secret file next to the database?
Why it matters: the JWT secret now also seals the audit log hash chain (migration 0020). With the default
secret file, someone who steals the database or a backup plus that file can forge login tokens and re-seal
a tampered audit trail. A secret that lives only in the server's environment means a stolen copy of the
data alone cannot do either.
Default if unanswered: keep the auto-generated file (single-PC shops have nothing else), and document the
environment-variable step in the LAN server setup guide for multi-device installs.

## Answered / not a decision

- **Default theme palette** (`2026-11-28`): keep **Clinical Teal (`#0f766e`)** + Obsidian Dark as the launch default, and allow switching to **Pharmacy Emerald (`#047857`)** or **Medical Sapphire (`#1d4ed8`)** in Settings (`pharmacore_accent` / `data-accent`).
- **Cashier role merged into assistant** (old-repo PR #44): already implemented in this repository.
  `backend/app/core/permissions.py` retires `cashier`, `shift_manager` and `inventory_manager` into the four
  live roles at startup, and the assistant page set is the union of the old assistant and cashier pages.
  The old PR lives in the legacy fork, which this repo does not touch.
- **Repository location**: `youssef50505/PharmaCore` is the source of truth. `kerolosmichelle/PharmaCore` is
  legacy and no longer updated.

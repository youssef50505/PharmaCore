# Licensing (offline signed license)

**Arabic summary (ملخص):** الترخيص ملف صغير موقّع بمفتاح عام/خاص، بيتفحص على جهاز الصيدلية من غير إنترنت وبدون أي اتصال بسيرفر. الملف مربوط بكود الجهاز وليه تاريخ انتهاء. الافتراضي إن الترخيص **مقفول** (`off`) ولا حاجة بتتغير. لما تفعّله بـ `PHARMACORE_LICENSE_MODE=enforce` وينتهي الترخيص: 14 يوم تحذير والبرنامج شغال كامل، وبعدها وضع **قراءة فقط** (عرض، طباعة، نسخ احتياطي، استرجاع، تصدير). مفيش قفل كامل ولا حجز للبيانات.

## How it works

1. The owner makes one Ed25519 key pair with `backend/scripts/license_tool.py keygen`. The **private key stays with the owner**. The **public key** is pasted into `backend/app/modules/platform/license_public_key.py` and shipped in the build.
2. On the pharmacy PC the owner (admin) opens the app. If licensing is enforced and nothing is installed, a banner shows the **machine code** and an **Activate license** button.
3. The customer sends the machine code. The owner runs `issue` and returns a `.license` file. The customer picks the file in the dialog (or pastes its text).
4. The app checks signature, product, machine code and expiry locally, then stores the file as `pharmacore.license` in the data folder (`PHARMACORE_DATA_DIR`; in the desktop app that is the app data folder). Nothing is sent anywhere.

A license file is JSON: `{"payload": {...}, "signature": "..."}`. The payload holds `license_id`, `customer`, `machine_id` (or `*` for any machine), `issued_at`, `expires_at` (or null for perpetual), `notes`. Editing any field breaks the signature.

## Owner commands

```bash
cd backend
python scripts/license_tool.py keygen --out-dir ~/pharmacore-keys            # once; back up license_private.pem offline
python scripts/license_tool.py issue --key ~/pharmacore-keys/license_private.pem \
    --customer "Pharmacy Name" --machine 1A2B-3C4D-5E6F-7A8B --days 365 --out pharmacy-name.license
python scripts/license_tool.py inspect pharmacy-name.license --pubkey-file ~/pharmacore-keys/license_public.txt
python scripts/license_tool.py verify  pharmacy-name.license --pubkey-file ~/pharmacore-keys/license_public.txt --machine 1A2B-3C4D-5E6F-7A8B
python scripts/license_tool.py machine-id                                     # this computer's code
```

`inspect` and `verify` take the public key as `--pubkey-file PATH` or `--pubkey=KEY` (write the `=`: a key can start with `-`, which a space-separated value would read as a flag).

Use `--perpetual` for no expiry and `--any-machine` for a license not tied to one PC (the tool makes you choose both explicitly). Add `--passphrase-env VAR` to `keygen` and `issue` to protect the private key with a passphrase held in an environment variable.

Losing the private key means no renewals can be issued: changing keys requires shipping a new build and re-issuing every license.

## States and behavior

| State | Meaning | Writes |
|---|---|---|
| `off` | Licensing not enforced (the default) | allowed |
| `valid` | Signed, right machine, not expired | allowed |
| `expiring` | Ends within 30 days (warning banner) | allowed |
| `grace` | Expired, within the grace window (default 14 days, loud banner) | allowed |
| `expired` | Past the grace window | **read-only** |
| `unlicensed` | Enforced, no file installed | **read-only** |
| `invalid` | Damaged file, bad signature or other product | **read-only** |
| `wrong_machine` | Issued for a different computer | **read-only** |

Read-only means every changing API call answers `403 license_read_only`. These always work: viewing everything, printing, sign-in, first-run setup, the license screen, backup and restore (`/api/security/`), and exports. A lapsed license never holds data hostage, and the owner can always install a renewal.

Safety defaults, all reversible:
- **Off by default.** Turn on with `PHARMACORE_LICENSE_MODE=enforce`.
- **Fails open when unconfigured:** `enforce` with no public key in the build stays `off` and logs a warning.
- **Clock guard:** the newest date the app has seen wins, so turning the PC clock back does not extend a license. If the PC clock was once set far ahead by mistake, the app stays on that later date: the license screen then says which date it saw. Fix the clock, then delete the file `.license_clock` that sits next to the license file, and the real date counts again.
- A bad upload can never replace a working license: the new file must be valid for this machine today.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `PHARMACORE_LICENSE_MODE` | `off` | `enforce` turns the checks on. |
| `PHARMACORE_LICENSE_GRACE_DAYS` | `14` | Days of full function after expiry. `0` = read-only the day after. |
| `PHARMACORE_LICENSE_FILE` | `<data dir>/pharmacore.license` | Where the license is stored. |
| `PHARMACORE_LICENSE_PUBLIC_KEY` | compiled-in key | Override the public key (tests, staging). |
| `PHARMACORE_LICENSE_MACHINE_ID_OVERRIDE` | none | Replaces the OS machine id before hashing (testing, or a PC whose id changed). |

## Honest limits

PharmaCore is GPL-3.0. Anyone can read or rebuild the code, so this is a check for honest customers and a way to manage renewals, not copy protection. A machine code is a one-way hash of the OS machine id; reinstalling Windows or replacing the motherboard can change it, and then a new license is issued for the new code.

## Open decisions for the owner

Prices, plans, editions (for example branch limits) and whether to turn enforcement on in release builds are the owner's call. None are decided in code. Today a license carries only customer, machine and expiry.

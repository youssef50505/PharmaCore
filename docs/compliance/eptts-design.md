# EPTTS (Egyptian Track and Trace) design for the pharmacy

Status: design plus the pack-code parser. No pharmacy date has been announced that we could verify, so nothing
here is promised to a customer by date. Verified on 27 Nov 2026 against the sources below.

## What EDA publishes

| Fact | Source |
| --- | --- |
| Pack code is a GS1 DataMatrix ECC 200 with (01) GTIN, (21) serial, (17) expiry YYMMDD, (10) batch. FNC1/GS follows variable fields. Serialization is at the secondary pack, the smallest unit sold to a patient. | EDA technical FAQ v3, sections 4 to 6 |
| Phase 1 uses CSV uploads. "No API is available in Phase 1." API and XML come in later phases, to be announced by EDA. | FAQ sections 10 and 14 |
| Shipments from 1 Feb 2026 (imported) and locally made from 1 Aug 2026 carry the codes. | FAQ section 16, EDA guideline GL-CIP-PPMMA-001 |
| Pharmacy duties: verify before dispensing, record each dispense (also partial, by strip), keep the pack until the last unit is sold, do not sell a pack that cannot be verified and report it. | EDA guideline; user guide sections 6.1 to 6.3 |
| Verify statuses a pharmacy sees: Active, Already Dispensed, Recalled, Expired, Unknown. Only Active may be sold. | User guide table 3 |
| The EDA Desktop Pharmacy Agent intercepts scanner input on the pharmacy PC, works offline and syncs later, up to 48 hours before it forces a reconnect. | User guide section 8 |

Sources:
- https://www.edaegypt.gov.eg/media/fs1folht/egyptian-track-trace-for-pharmaceutical-eptts-technical-faq-v3_20262.pdf
- https://www.edaegypt.gov.eg/media/pz5mij1g/eptts-user-guide-notice-to-applicant.pdf
- https://www.edaegypt.gov.eg/media/qymmg5az/gl-cip-ppmma-001_en-2026.pdf

Not found: a public pharmacy-side API or EPCIS spec. The FAQ's own example GTIN (06212345678905) fails the GTIN check digit, so
it is illustrative only; the parser rejects a bad check digit, tests use a valid one.

## What this means for PharmaCore

EDA, not PharmaCore, is the system of record for the dispense event, and today there is no way for us to call it.
So PharmaCore does three things and does not pretend to do a fourth:

1. Parse and check the pack code locally (done: `app/modules/eptts/gs1.py`). Reads the three scanner output styles,
   checks GTIN check digit, field lengths and expiry (GS1 day 00 means end of month).
2. Remember which packs were sold (design below), so a second scan of the same pack is caught even offline.
3. Hold an event outbox that can be exported or sent when EDA publishes the pharmacy interface (design below).
4. Not done: calling EDA to verify a pack. Until EDA provides an interface, the cashier verifies with the EDA agent
   or portal and PharmaCore does not claim a pack is "verified by EDA".

## Coexisting with the EDA Desktop Pharmacy Agent

The agent hooks scanner keystrokes system wide. PharmaCore's POS also reads scanner keystrokes. Both receive the
same scan, which is fine: the agent records the dispense, PharmaCore records the sale and the serial. Rules:

- PharmaCore never tries to record the dispense with EDA while the agent runs, so no double dispense.
- PharmaCore's own scan check says "local check", never "EDA verified".
- The agent's mode (Dispense / Receive / Return) is the cashier's job; the POS shows a reminder on return sales.

## Data design (to build after owner confirms the points below)

Do not add a column to `sale_items` (one row is a line, not a pack).

`sale_item_serials`: id, sale_item_id (FK), medicine_id, gtin, serial, batch, expiry, units_sold (strips for partial
dispense), created_at. Unique (gtin, serial) for a full-pack sale; for strip sales the rows add up to the pack size.
`eptts_events`: id, event_type (dispense, return), gtin, serial, branch_id, sale_id, occurred_at, status
(pending, exported, synced, failed), attempts, last_error, location_code. Written in the same transaction as the sale.

Scan flow at the POS (verify before dispense):
1. Scanner input starting with `]d2`, `(01)` or `01` plus 14 digits goes to `gs1.parse`. Other input is a normal barcode.
2. Parse error: block the line, show the reason. Expired: block. Pack key already sold: block ("already dispensed", needs a pharmacist override that is audit logged).
3. Match GTIN to the medicine (`Medicine.barcode`), then pick the batch by batch number; refuse if stock of that batch is zero.
4. On sale, write the serial rows and a pending dispense event with the sale.
5. Return of a sale reverses the serial rows and adds a return event.

Sync age: `GET /api/eptts/status` reports the age of the oldest pending event. Warn at 24 hours and show a red banner at 40 hours
(the agent's own limit is 48 hours), so the owner never discovers it at the deadline.

## Decisions for the owner

1. Does the pharmacy already run the EDA Desktop Pharmacy Agent? If yes, PharmaCore stays "local check" only.
2. Ask EDA for the pharmacy integration spec (API, CSV layout for dispense uploads, location code). No direct call should be written before that.
3. Hard block on unreadable codes, or warn and allow with a reason? EDA says do not sell unverifiable packs; we recommend block with a pharmacist override.
4. Does stock keep batch and expiry per pack today? The scan flow needs batch-level stock (`MedicineBatch`).

## Build order

1. Parser (this change). 2. Tables and migration (next free Alembic number at merge time). 3. POS scan hook, which edits the POS module and the desktop
scanner path owned by other lanes, so it needs their owners' agreement. 4. Outbox export and status endpoint. 5. EDA interface once published.

## Built so far (migration 0019_eptts_storage)

Tables `sale_item_serials` and `eptts_events` (models in `app/models/eptts.py`), service `app/modules/eptts/service.py`,
API `app/modules/eptts/api/eptts_api.py`:

- `POST /api/eptts/check` {scan}: local check, returns `ok`, `reason` (unreadable, expired, already_dispensed, unknown_gtin), medicine, pack state. Always `verified_by: "local"`.
- `POST /api/eptts/sales/{id}/packs`: store the scanned packs of a sale (`units` 0 = whole pack, else strips) and queue a dispense event each. A whole pack cannot be recorded twice. All or nothing.
- `GET /api/eptts/status`: pending events, age of the oldest, level ok / warning (24 h) / critical (40 h).
- `GET /api/eptts/events`, `POST /api/eptts/events/exported` (admin): list events and mark them handed to EDA.

Not wired yet: the POS scan hook. It edits POS and desktop scanner code owned by other lanes and comes as a small PR after the POS split.
The desktop scanner (`desktop/src/hardware/scanner.ts`) already has its own GS1 parser; this API takes the raw scan string and parses it again server side, so the two do not need to share code, only the scan text.

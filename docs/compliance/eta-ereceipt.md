# ETA e-receipt (الإيصال الإلكتروني)

Status: receipt builder, serializer, UUID and local validation are in the code. Sending to ETA is built in a
later step (client, queue, signing). Nothing talks to ETA until the owner supplies credentials.
Research checked on 2026-11-27 against the ETA SDK pages listed at the end. Re-check before go-live: ETA
changes decisions and limits often.

## Who must issue it

- The duty comes from ETA decisions that name taxpayers (Minister decision 230/2022 as amended, then Head of
  ETA decisions per phase, for example decision 361/2025 phase 9 from 15 Nov 2025). A secondary source says
  the last scheduled phase date was 31 Dec 2025 and that every date has passed, but that is not an ETA page.
- Whether a given pharmacy is on the list is a fact about its tax number. Check it with the ETA inquiry page
  (https://www.eta.gov.eg/ar/ereceipt-inquiry) using the pharmacy RIN. Do not promise a date to a customer
  before that check.
- Receipts must be sent within 24 hours of issue. After that the pharmacy needs a "late submission request"
  in the ETA portal (limited per year, valid for a limited window).
- Fine for not issuing: EGP 20,000 to 100,000 (article 71 of law 206/2020, per a secondary source).

## What the code does

| Piece | File |
|---|---|
| Receipt document (Retail Receipt v1.2 / Retail Return Receipt v1.2) | `backend/app/modules/finance/einvoice.py` |
| ETA canonical serialization, receipt UUID, batch hash | `einvoice_serialization.py` |
| ETA "main calculations" checks, run before anything is sent | `einvoice_validation.py` |
| Code tables (payment, unit, tax) | `einvoice_codes.py` |
| Config from env and settings | `einvoice_config.py` |
| Preview endpoint and readiness list | `finance/api/einvoice_api.py` |

### Defects of the first version that this replaces

1. `receiptType` was `S` or `SR` depending on status. ETA: Retail Receipt uses `SR`, Retail Return Receipt
   uses `RR`, the generic Receipt page uses `s` and `r`. Now configurable, default `SR` and `RR`.
2. The UUID was a hash of a made-up string. ETA wants the SHA-256 of the canonical serialization of the whole
   receipt with an empty `header.uuid`. Now built that way.
3. `previousUUID` was always empty. ETA wants the previous receipt of the same POS.
   Empty is only valid for the first receipt of a POS. Chain handling comes with the queue.
4. The QR was a Saudi (ZATCA) TLV string. ETA wants a link to the receipt in its portal plus the total and the
   seller RIN. `qr_tlv` in the preview response still exists so the POS page keeps working, but it now holds
   the ETA link (`qr_content` is the same value).
5. `dateTimeIssued` wrote local Cairo time with a `Z`. It is now converted to UTC.
6. Lines had no tax data, `itemCode` could be an internal id, payment codes (`T`, `M`) did not exist at ETA.
   Now: per-line VAT (`T1`, subtype `V009`), item code must be an EGS code (`EG-...`) or a GTIN barcode,
   payments map to `C`, `V` and `O`.
7. The seller address and branch code were blank or local. They are now required settings, because a missing
   address makes ETA reject the receipt.

### Money rules in the builder

- Invoice-level discount is spread over the lines (`additionalCommercialDiscount`), so ETA's per-line VAT
  formula holds. VAT is spread over the lines in proportion to net sale; the last line takes the cent
  remainder, so the receipt total equals the invoice total.
- Line discount goes to `commercialDiscountData`. `totalSale` is quantity x unit price.
- Returns carry the amount given back (tax included). The VAT share is taken out with the sale's effective rate.
- If a sale has no VAT, the receipt has no tax block (ETA marks `taxableItems` optional).
- `feesAmount` and `adjustment` are left out (ETA accepts only zero). The wallet fee on wallet payments is not
  in the receipt. See "Owner decisions".

## Configuration

Non-secret values, in Settings (system settings keys):

| Key | Meaning |
|---|---|
| `tax_number` (or `eta_rin`) | 9-digit ETA registration number. Dashes are ignored. |
| `eta_pos_serial` | POS serial registered at ETA. One per device; `eta_pos_serial_<branchId>` overrides per branch. |
| `eta_branch_code` | Branch code as registered at ETA (`eta_branch_code_<branchId>` per branch). |
| `eta_branch_governorate`, `eta_branch_region_city`, `eta_branch_street`, `eta_branch_building`, `eta_branch_postal_code` | Branch address as on the ETA profile. Street falls back to the branch address. |
| `eta_activity_code` | ETA activity code. Default `4772`, confirm on the profile. |
| `eta_sale_receipt_type`, `eta_return_receipt_type` | Default `SR` and `RR`. |
| `eta_enabled` | `1` to let the queue send. |

Secrets, only as environment variables (settings are exported in backups and shown in the audit trail):

| Variable | Meaning |
|---|---|
| `PHARMACORE_ETA_ENV` | `preprod` (default) or `prod`. |
| `PHARMACORE_ETA_CLIENT_ID`, `PHARMACORE_ETA_CLIENT_SECRET`, `PHARMACORE_ETA_PRESHARED_KEY` | POS credentials from ETA. |
| `PHARMACORE_ETA_OS_VERSION`, `PHARMACORE_ETA_MODEL_FRAMEWORK` | Sent as `pososversion` and `posmodelframework`. |

Endpoints (from the ETA SDK links PDF): identity `https://id.eta.gov.eg`, API `https://api.invoicing.eta.gov.eg`,
portal `https://invoicing.eta.gov.eg`; pre-production uses `id.preprod.eta.gov.eg`,
`api.preprod.invoicing.eta.gov.eg`, `preprod.invoicing.eta.gov.eg`.

## What the owner has to do (cannot be done by us)

1. Confirm the pharmacy is on an ETA e-receipt decision (inquiry page above).
2. Register the POS in the ETA POS portal (https://pos.eta.gov.eg), link it to the RIN, get client id, client
   secret and pre-shared key. ETA says the POS must be activated before the first submission, and that only
   taxpayers with the B2C tag may submit receipts.
3. Put the credentials in the environment of the backend (never in chat or code).
4. Register item codes: GS1 GTINs in the ETA code library, or EGS codes for items without a GTIN. Medicines
   without one of these cannot be sent. The builder lists them in `problems`.
5. Get the digital signing certificate (e-seal or token) ETA accepts if signing is turned on.

## Verify in the ETA pre-production sandbox before go-live

These could not be checked offline and are the first things to test with real pre-production credentials:

- The UUID hash and field order. ETA publishes no reference hash on the pages read. The serializer follows the
  published pseudo code and the field order of the schema tables. If ETA rejects with an invalid-UUID error,
  compare against the ETA toolkit output for the same receipt.
- Which document type the activity code allows (Retail `SR`/`RR` against generic `s`/`r`).
- QR time format: the FAQ example writes the time to the minute, which is what the code writes.
- Rounding: ETA tolerates +/-0.5 on its calculations; the builder is exact to the cent.
- Item code table: whether each pharmacy item code is accepted for the activity.

## Owner decisions needed

- VAT treatment of medicines on the ETA receipt. Receipts with tax use `T1` / `V009`. If medicines are exempt
  or zero-rated for this pharmacy, the accountant should say which ETA subtype applies (`V003` exempt,
  `V004` non-taxable); today a zero-VAT sale is sent with no tax block.
- Wallet fee (`wallet_fee`): ETA allows no extra fees on the receipt. Decide whether it is a separate
  service invoice or part of the price.
- Buyer ID: ETA needs a national ID for a single sale of EGP 150,000 or more. The POS has no field for it, so
  such a sale is refused by the builder until one exists.

## Sources (read 2026-11-27)

- https://sdk.invoicing.eta.gov.eg/ereceiptapi/01-authenticate-pos/
- https://sdk.invoicing.eta.gov.eg/ereceiptapi/02-submit-receipt/
- https://sdk.invoicing.eta.gov.eg/ereceiptapi/06-get-receipt-submission/
- https://sdk.invoicing.eta.gov.eg/documents/retail-receipt-v1-2/
- https://sdk.invoicing.eta.gov.eg/documents/retail-return-receipt-v1-2/
- https://sdk.invoicing.eta.gov.eg/documents/receipt-v1-2/
- https://sdk.invoicing.eta.gov.eg/receiptissuancefaq/
- https://sdk.invoicing.eta.gov.eg/document-serialization-approach/
- https://sdk.invoicing.eta.gov.eg/receipt-batch-signature-creation/
- https://sdk.invoicing.eta.gov.eg/main-calculations/
- https://sdk.invoicing.eta.gov.eg/apigovernance/
- https://sdk.invoicing.eta.gov.eg/codes/ (payment methods, tax types, unit types, delivery modes)
- https://www.eta.gov.eg/sites/default/files/2021-09/SDK%20links_0.pdf
- https://eta.gov.eg/ar/news/sdwr-qrar-rqm-361-lsnt-2025-alkhas-balmrhlt-alfryt-alawly-mn-almrhlt-alryysyt-altast-lmnzwmt
- https://npiegypt.com/articles/guides/e-receipt-egypt (secondary source, dates and fine)

## Part 2: submission queue (outbox)

Code: `backend/app/modules/finance/einvoice_queue.py`, `einvoice_client.py`, `einvoice_signing.py`,
`einvoice_worker.py`; tables `eta_outbox` and `eta_pos_chain` (migration `0018_eta_outbox`).

How it runs

1. `ingest` turns every sale, return and whole-invoice refund made at or after the setting `eta_start_at`
   into an outbox row. It does nothing while `eta_enabled` is off or `eta_start_at` is empty, so old
   sales are never sent by accident. A receipt that cannot be built (missing item code, bad data) is stored
   as `blocked` with the reason, and the POS chain does not move. `retry_blocked` rebuilds those after the fix.
2. Each receipt carries the UUID of the previous receipt of the same POS (`previousUUID`). The chain value
   moves only inside the transaction that stores the row.
3. `process_due` sends due rows per branch in batches of at most 500 receipts and 1.5 MB. If a signer
   command is set, the batch hash is signed and attached. Errors:
   - 429, 503, 5xx, network, duplicate submission: stay queued, back off (1 min up to 3 h) or use `Retry-After`.
   - Login or token refused: stay queued, retry in 30 min.
   - 400 for a batch: sent one by one to find the bad receipt, which becomes `invalid` with ETA's message.
4. `poll_submitted` reads ETA's verdict (`Valid` or `Invalid`). Sale `eta_status` follows:
   queued, submitted, valid, failed.
5. `reissue` rebuilds an invalid sale receipt with a new UUID and `referenceOldUUID`, keeping the same
   `previousUUID`. The old row becomes `superseded`.
6. `queue_summary.at_risk` counts unsent receipts older than 20 hours (ETA wants them within 24 hours).

API (owner only for the last two): `GET /api/einvoice/queue`, `POST /api/einvoice/queue/{id}/reissue`,
`POST /api/einvoice/run-now`. `GET /api/einvoice/status` now shows `enabled`, `start_at`, `signing` and the queue summary.

Restoring a backup

    A restore rolls this database back; ETA does not roll back with it. Before the swap the restore reads which
    receipts ETA already accepted (`submitted` or `valid` in `eta_outbox`) and the POS chain, and puts both back on
    top of the restored copy: a receipt ETA accepted after the snapshot is not submitted a second time, and the next
    new receipt still chains to the last UUID ETA has. A sale the snapshot never saw stays gone, and so does its
    receipt row, but ETA still holds that receipt: that is the part a restore cannot undo.

Running the worker

    python -m app.modules.finance.einvoice_worker

Run it as a separate process next to the API. `PHARMACORE_ETA_INTERVAL_SECONDS` sets the cycle (default 60).
It is not started by the API process; hooking it into the app lifespan is a separate change.

Signer command: reads the 64-char hex SHA-256 batch hash on stdin, prints the Base64 CAdES-BES signature
on stdout, exit code 0. Tests use a fake. Which certificate or token the command uses is the owner's setup.

Needs from the owner before the first real submission: ETA POS registration (client id, secret and
pre-shared key in the environment), item codes on medicines, the `eta_*` settings, a signing certificate,
then `eta_enabled=true` and `eta_start_at`.

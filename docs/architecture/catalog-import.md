# Catalog import and official price list

Code: `backend/app/modules/catalog/importing/` (pipeline), `catalog/api/catalog_import_api.py` (API),
`backend/scripts/import_catalog.py` (command line), `backend/scripts/make_sample_catalog.py` (sample data).
Tests: `backend/tests/test_catalog_import_core.py` (pure layers), `test_catalog_import_api.py` (API + database).

Two jobs, one pipeline:

| Job | File holds | Creates medicines | Changes |
|---|---|---|---|
| `catalog` | the product list (names, codes, form, strength, maker, prices) | yes | master data, official price |
| `price_list` | an official price list (code or name + new public price) | never | official price, selling price, shelf batches |
| `eda_catalog` | an Egyptian Drug Authority registry export (Arabic-first registry columns, no stock columns) | yes | master data, official price |

`eda_catalog` is planned and applied exactly like `catalog`; it exists so the run history and
undo notes say the data came from the registry. Header aliases cover the registry's spellings
(اسم المستحضر, المادة الفعالة, التركيز, العبوة, سعر الجمهور الجديد, ...). Registry-only columns
(registration number) are ignored and listed as unrecognized. Registry files carry no barcodes:
run with **generate in-store barcodes** or every row is a `missing_barcode` error that says so.
Template: `GET /api/catalog/import/template/eda-catalog`. Fixture: `tests/fixtures/eda_registry_sample.csv`.

## Flow

1. **Preview** (`POST /api/catalog/import/{catalog|price-list|eda-catalog}/preview`): reads the file, validates, plans. Writes nothing.
   Returns counts, every problem row first, and `file_sha256`.
2. **Apply** (`.../apply`): same file plus `expected_sha256` from the preview. A different file is refused (409
   `file_changed`). One transaction: all planned rows or none. Rows with problems are skipped and reported, the rest apply.
3. **Audit**: one `catalog_import_runs` row per apply (file name, SHA-256, options, counts, first 200 skipped rows, user,
   optional `source_label`), one audit-log entry (`CATALOG_IMPORTED` / `PRICE_LIST_APPLIED`), and one
   `medicine_price_history` row for every official, selling and shelf-batch price change (old, new, rule, run, effective date).
   Read: `GET /api/catalog/import/runs`, `/runs/{id}`, `GET /api/catalog/medicines/{id}/price-history`.

Roles: owner (`admin`), pharmacist (includes the old inventory manager). Preview and apply share the export rate guard.
`GET /api/catalog/import/template/{catalog|price-list}` downloads an empty CSV with the right headers.

## Files it reads

CSV (UTF-8, or Windows Arabic cp1256; delimiter `,` `;` tab) and `.xlsx` (first sheet). Not `.xls`. Max 10 MB, 50,000 rows.
The header may sit under a title (first row with two known columns). Headers are matched in English and Arabic
(`الباركود`, `الاسم العربي`, `سعر الجمهور`, ...): see `schema.py`. Unknown columns are listed in the report, not an error.
Arabic digits, `12,50`, `1,250.75`, `EGP 12.5` and Excel numeric cells all read correctly.

## Fields

`barcode`, `gtin`, `egs_code` (identifiers) · `name_en`, `name_ar`, `brand_name`, `active_ingredient`, `category`,
`manufacturer`, `dosage_form`, `strength`, `package_size`, `strips_per_box`, `tablets_per_strip`, `requires_prescription`,
`storage_requirements` (master data) · `official_price` (public price) · `purchase_price`, `selling_price`, `min_stock`
(this pharmacy's own values) · price list only: `old_official_price`, `effective_date`.

- **GTIN**: 8/12/13/14 digits with a valid GS1 check digit, stored as GTIN-14 in `medicines.gtin` (unique). A barcode that is
  a valid GTIN also answers to its GTIN. A bad check digit rejects the row (we do not guess).
- **EGS code**: `EG-<taxpayer>-<item>`, stored in the existing `medicines.egs_tax_code` (used by the e-invoice).
- Excel often turns `6223000123456` into `6.22E+12`: such a barcode is rejected with that explanation.
- Dosage forms are folded to the English names the system uses (`قرص`, `tabs` -> `Tablet`).

## Duplicate and merge rules

Inside one file: rows that share a GTIN, barcode or EGS code (or, with no codes, the same product key) are one product.
If they agree they merge (a blank is filled from the other row, warning `duplicate_in_file`). If they disagree on any value
the product is a **conflict**: nothing is written and both rows are listed.

Against the stored catalog, in order: GTIN, barcode, EGS code, then **product key** (name, strength, form, pack, maker,
after folding case, spaces, punctuation, Arabic spelling and digits). Rules:

- Codes pointing to two different medicines, or a code that contradicts the match (other GTIN, other EGS code) -> conflict.
- A name match is used only when no code contradicts it. Same product key but a different barcode -> conflict
  ("possible duplicate, check by hand"). Two stored medicines with one key -> conflict (ambiguous).
- Never auto-merged: every conflict is for a person to decide.

What an update changes:

- Master data: **fills blanks only** (stored defaults such as category `General` count as blank, an Arabic name that is
  only a copy of the English one counts as blank). `overwrite` replaces existing values.
- Own values (`purchase_price`, `selling_price`, `min_stock`): only with `overwrite`.
- `requires_prescription`: switched on if the file says yes, switched off only with `overwrite`.
- Barcode is never changed. GTIN and EGS code are filled when empty.
- A file row with no code at all needs `generate missing barcodes` to be created: it gets an in-store EAN-13 (prefix 2,
  restricted circulation, never a manufacturer code), stable for the same product so a re-import matches it.

## Official price rules

Pharmacies may not sell above the official public price, so `medicines.official_price` is stored next to `selling_price`:

- Selling price that was **following** the official price keeps following it. Selling price **above** the new official price
  is capped to it. Selling price **below** it (a pharmacy discount) is left alone. First time an official price is loaded,
  only a cap is applied (we cannot know if the price was following).
- Stock already on the shelf keeps its batch price on an **increase** (the box carries the old price); on a **decrease**
  active batches priced above the new official price are capped. Each cap is in the price history.
- **Safety limit**: a move above 50% (configurable) is *held*, not applied, until the owner re-runs with "allow large
  changes". A held price does not block the other changes of the same row. In a price list a future `effective_date` is held.
- `old_official_price` in the file is checked against ours: a mismatch is a warning (the list may be for another edition).
- A price list never creates products: unknown rows are reported as `unmatched`.

Re-applying the same file changes nothing (rows come out `unchanged`; apply answers `nothing_to_apply`).

## Layers (`importing/`)

`schema` (fields, aliases) -> `normalize` (pure helpers) -> `readers` (CSV/XLSX to raw rows) -> `validation` (row to clean row
with coded issues) -> `dedupe` (in-file merge) -> `matching` (index of stored medicines) -> `planner` (create/update/unchanged/
conflict/error/unmatched/held; never touches the database) -> `prices` (price rules) -> `executor` (writes, history) ->
`service` (`analyze`, `apply`). Only `service` and `executor` use the database.

## Command line

```bash
cd backend
python scripts/import_catalog.py catalog scripts/sample_data/egypt_catalog_sample.csv            # preview
python scripts/import_catalog.py catalog real_catalog.xlsx --apply --user admin --generate-barcodes
python scripts/import_catalog.py price-list eda_2026_11.csv --apply --label "EDA price list 2026-11"
```

Back up first (Settings > Backups) before `--apply` on real data.

## Sample data

`backend/scripts/sample_data/` is **synthetic**: real brand and company names, invented prices, pack sizes, GTINs (valid
check digits, GS1 Egypt prefix 622) and EGS codes. `egypt_catalog_sample.csv` (76 clean rows), `egypt_catalog_messy_sample.csv`
(Arabic digits, an exact copy, a conflicting copy, bad GTIN, damaged barcode, missing name, no barcode, negative price),
`egypt_price_list_sample.csv` (rises, a cut, a x3 jump, an unknown product). Regenerate: `python scripts/make_sample_catalog.py`.
Never use them as a price reference.

## Screen

Medicines page > "Import catalog & prices" (owner and pharmacist; the API enforces the same roles).
Code: `frontend/src/modules/catalog/pages/CatalogImportPage.tsx`, `components/ImportItemsTable.tsx`, `ImportRunsPanel.tsx`,
`PriceHistoryList.tsx`, `lib/catalogImport.ts`. Tests sit next to them.

- Choose product list or price list, drop a CSV or .xlsx (template download included), set the options, **Preview**.
- The preview lists problems first (error, conflict, not found, held) with a translated reason per issue; filters per result.
  Changing the file or any option clears the preview, so what you apply is always what you reviewed.
- **Apply** opens a confirmation (counts, active risky options, backup reminder) and sends the preview's SHA-256.
  A refused apply (`file_changed`, `code_taken`) shows the server message and clears the preview.
- History tab: applied runs with the skipped rows of each. Medicine detail: official price and the price history.
- `official_price` is in `serialize_medicine` (null until a list was loaded; shown as N/A), visible to every role. The price
  history is owner/pharmacist only.

## Old endpoint

`POST /api/medicines/import/csv` (barcode, name, prices only, fails the whole file on the first bad row) still works and is
unchanged. New work should use this pipeline.

## Open decisions for the owner

1. Is the official-price rule above right (follow / cap / keep discount, and batch rules)? Today it is an assumption.
2. The 50% safety limit for price moves.
3. Real file format: columns, whether it carries GTIN and EGS codes, and how often the official list is published.
4. Should a row with no barcode be created with an in-store barcode (current opt-in) or always refused?
5. UI: built (see Screen below). Open: should the assistant role see the import history (today: owner and pharmacist only).

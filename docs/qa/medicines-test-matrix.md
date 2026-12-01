# Medicines page: test matrix (Arabic and English)

Page: **Medicines** (`frontend/src/modules/catalog/pages/MedicinesPage.tsx`), API `backend/app/modules/catalog/api/medicines_api.py`,
rules in `medicines_service.py`. IDs are stable: a case is retired, never renumbered.

- **Automated** cases live in `backend/tests/test_medicines_case_matrix.py` (one `test_med_NN_*` per `TC-MED-NN`) and run in CI with the backend suite.
- **Manual (M)** cases need a browser. State `not run` means written but not executed in a rendered browser; do not read it as pass.
- Roles: `admin` (owner), `pharmacist` (also covers the retired inventory_manager), `assistant` (cashier login), `delivery`.
- Seed logins: admin/admin123, pharmacist/pharma123, cashier/cash123, delivery/deliver123.

State key: **auto-pass** = automated and green on main b5fabad9; **auto-xfail** = automated, currently fails because of a finding; **not run** = manual.

## 1. Create

| ID | Preconditions | Steps | Expected | Type | State |
| --- | --- | --- | --- | --- | --- |
| TC-MED-01 | admin | POST medicine with only names, barcode, two prices | 200; category General, form Tablet, min_stock 15, active, stock 0 | API | auto-pass |
| TC-MED-02 | admin | Create with Arabic name and Arabic brand, then search the Arabic brand | Found; Arabic name returned unchanged | API-AR | auto-pass |
| TC-MED-03 | medicine A exists | Create with A's barcode, then with A's barcode padded with spaces | Both 400 `medicine_barcode_taken` | API | auto-pass |
| TC-MED-04 | admin | Prices 0 and 100,000,000 accepted; -0.01 and 100,000,000.01 refused (both price fields) | 200 / 422 | API | auto-pass |
| TC-MED-05 | admin | name_en 160 ok, 161 refused; name_ar 161 Arabic chars refused; barcode 81 refused | 200 / 422 | API-AR | auto-pass |
| TC-MED-06 | admin | min_stock 0 ok, -1 refused; strips_per_box 0 and 101 refused; tablets_per_strip 1001 refused; controlled_class `opioid` refused, `narcotic` ok | 200 / 422 | API | auto-pass |
| TC-MED-07 | admin | Create with opening stock 12, branch, batch no., expiry in 200 days | stock 12; history shows one `adjustment_in` +12 | API | auto-pass |
| TC-MED-08 | admin | Opening stock with an expiry date in the past | Saved; sellable 0, expired 5 | API | auto-pass |
| TC-MED-09 | admin | Expiry earlier than manufacture date | 400 `batch_dates_invalid`, nothing created | API | auto-pass |
| TC-MED-01M | Arabic UI, admin | Open "add medicine"; check dir=rtl, labels Arabic, generated barcode `6221001xxxxxx`, default price 50/70, stock 25 | Form is RTL, nothing clipped, number fields accept Arabic-Indic digits typed from an Arabic keyboard | UI-AR | not run |
| TC-MED-02M | English UI | Same as 01M in English | dir=ltr, English labels | UI-EN | not run |
| TC-MED-03M | UI | Save with a photo over 100 KB after resize, then a GIF | Medicine saved, toast "Saved, but photo failed" (info), no data lost | UI | not run |

## 2. Edit, concurrency, deactivate

| ID | Preconditions | Steps | Expected | Type | State |
| --- | --- | --- | --- | --- | --- |
| TC-MED-10 | medicine with etag | PUT with its etag twice | first 200, second 412 `medicine_changed_elsewhere` | API | auto-pass |
| TC-MED-11 | admin | PUT unknown id; PUT empty body | 404; 200 no change | API | auto-pass |
| TC-MED-12 | A and B | PUT B.barcode = A.barcode; PUT B.barcode = B.barcode | 400 taken; 200 | API | auto-pass |
| TC-MED-13 | admin | DELETE medicine | Hidden from default list; shown with `include_inactive=true` | API | auto-pass |
| TC-MED-14 | stock 3 | Deactivate | Stock history kept | API | auto-pass |
| TC-MED-15 | deactivated | PUT is_active=true | Active again | API | auto-pass |
| TC-MED-16 | stale etag | DELETE with stale If-Match | 412 | API | auto-pass |
| TC-MED-17M | two browsers, same medicine | Browser 1 saves a price; browser 2 (opened earlier) saves a different price | Browser 2 gets the Arabic/English "changed elsewhere" error, price from browser 1 kept | UI-AR, UI-EN | not run |
| TC-MED-18M | UI, medicine with stock | Click deactivate | Confirm dialog in the UI language (`هل تريد إيقاف ...؟` / `Deactivate ...?`); Cancel changes nothing | UI-AR, UI-EN | not run |
| TC-MED-19M | UI | Deactivate a medicine, then look for a way to turn it back on | See finding F2 (no screen path today) | UI | not run |

## 3. Permissions

| ID | Preconditions | Steps | Expected | Type | State |
| --- | --- | --- | --- | --- | --- |
| TC-MED-20 | assistant | POST/PUT/DELETE medicine, POST batch, PUT/DELETE image, POST CSV import | all 403 | API | auto-pass |
| TC-MED-21 | pharmacist | PUT and DELETE medicine | both 200 (inventory_manager is merged into pharmacist) | API | auto-pass |
| TC-MED-22 | no token | GET list, barcode, export, history; POST create | 401 | API | auto-pass |
| TC-MED-23 | assistant | GET list | no `purchase_price`, no `margin_percent` | API | auto-pass |
| TC-MED-24 | none | GET `/medicines/{id}/image` without a token | 200 image (documented behaviour: box photos are public to the LAN app) | API | auto-pass |
| TC-MED-25 | delivery | GET list, CSV export, history | no cost, margin or unit_cost | API | **auto-xfail** (F1) |
| TC-MED-26M | assistant, UI | Open Medicines | No add, edit, deactivate, batch or import buttons; cost line absent; Export CSV present | UI-AR, UI-EN | not run |

## 4. Search, filters, paging

| ID | Preconditions | Steps | Expected | Type | State |
| --- | --- | --- | --- | --- | --- |
| TC-MED-30 | Arabic brand with hamza `إيبوبروفين` | Search `ايبوبروفين`, `سيتامول`, `cetamol`, `CETAMOL`, `  cetamol  ` | Found each time | API-AR | auto-pass |
| TC-MED-31 | any | Search `%`, `_`, `\`, `'`, `"`, `<script>`, `؟`, 500 chars | 200, no 500 | API | auto-pass |
| TC-MED-32 | any | Unknown category and form | 200, `[]`, `X-Total-Count: 0` | API | auto-pass |
| TC-MED-33 | any | limit 0 and 501, offset -1 refused; limit 500 ok; huge offset returns `[]` | 422 / 200 | API | auto-pass |
| TC-MED-34 | medicine below min stock | `low_stock_only=true`; unknown branch_id | listed; 200 | API | auto-pass |
| TC-MED-35M | UI, over 100 medicines | Scroll to "load more" and click it twice, while changing the search in between | No duplicates, no stale rows from the older search | UI | not run |
| TC-MED-36M | UI-AR | Type an Arabic name with a different spelling | Rows match as in TC-MED-30; the count line is Arabic-formatted | UI-AR | not run |

## 5. Barcode lookup

| ID | Preconditions | Steps | Expected | Type | State |
| --- | --- | --- | --- | --- | --- |
| TC-MED-40 | any | Lookup with surrounding spaces; unknown code | 200; 404 `medicine_barcode_not_found` | API | auto-pass |
| TC-MED-41 | deactivated, stock 4 | Lookup its barcode | 404 or `is_active=false`, never silently sellable | API | auto-pass |

## 6. Batches

| ID | Preconditions | Steps | Expected | Type | State |
| --- | --- | --- | --- | --- | --- |
| TC-MED-50 | active medicine | Add batch qty 7 | 200, available 7, `purchase` movement | API | auto-pass |
| TC-MED-51 | active medicine | qty 0, -5, 100,000,001 refused; 1 and 100,000,000 ok; negative cost refused | 422 / 200 | API | auto-pass |
| TC-MED-52 | active medicine | Batch expiring today | Saved as expired: available 0, expired qty 4 | API | auto-pass |
| TC-MED-53 | two branches | Same batch number at both branches | both 200 | API | auto-pass |
| TC-MED-54M | UI | Add batch from the row button in Arabic and English | Dialog title names the medicine; branch list shows branch names in the UI language; success toast; row stock updates | UI-AR, UI-EN | not run |

## 7. Images

| ID | Preconditions | Steps | Expected | Type | State |
| --- | --- | --- | --- | --- | --- |
| TC-MED-60 | admin | PNG ok; GIF, SVG, bad base64 refused (400); 100 KB ok; 100 KB + 1 refused | 200 / 400 `medicine_image_too_large` | API | auto-pass |
| TC-MED-61 | image set | DELETE image, then GET | `{image_url: ""}`; 404 | API | auto-pass |
| TC-MED-62 | any | PUT image on unknown id; `data_url: null` | 404; 400 | API | auto-pass |

## 8. CSV export and import

| ID | Preconditions | Steps | Expected | Type | State |
| --- | --- | --- | --- | --- | --- |
| TC-MED-70 | name starting `=` and `+` | Export | UTF-8 BOM; Arabic intact; formula cells prefixed with `'` | API-AR | auto-pass |
| TC-MED-71 | admin | Non-UTF-8 file; negative price; text in min_stock; header only | `csv_encoding_invalid`, `csv_negative_values`, `csv_numeric_invalid`; `{0,0,0}` | API | auto-pass |
| TC-MED-72 | admin | Arabic file with BOM and CRLF | created 1, Arabic name stored | API-AR | auto-pass |
| TC-MED-73 | admin | Row 1 valid, row 2 invalid | Error and row 1 not saved | API | auto-pass |
| TC-MED-74 | admin | 400-char name in CSV | Not a 500 | API | auto-pass |
| TC-MED-75 | existing medicine | Import row with empty name_ar | Existing Arabic name kept | API-AR | auto-pass |
| TC-MED-76M | UI | Import a valid CSV in Arabic and English | Toast has created and updated counts; reactivated count is not shown (F3); file input resets so the same file can be picked again | UI | not run |

## 9. History and audit

| ID | Preconditions | Steps | Expected | Type | State |
| --- | --- | --- | --- | --- | --- |
| TC-MED-80 | any | History of unknown id | 200 `[]` or 404, never 500 | API | auto-pass |
| TC-MED-90 | admin | Create, change price, deactivate | audit rows MEDICINE_CREATED, MEDICINE_PRICE_CHANGED, MEDICINE_UPDATED, MEDICINE_DEACTIVATED | API | auto-pass |
| TC-MED-91M | UI-AR | Open the history panel | Branch names in Arabic, dates localized, movement type labels translated; assistant sees no unit cost | UI-AR | not run |

## Findings from writing the matrix

- **F1 (confirmed by test, failing as xfail).** The `delivery` role can read the whole catalogue with `purchase_price`,
  `margin_percent`, the cost column of `/api/medicines/export/csv`, and `unit_cost` in the history. `can_see_cost()` in
  `backend/app/core/permissions.py` only hides cost from `assistant`. Delivery's pages are dashboard, hours and delivery. Suggested fix: `can_see_cost` returns False for `delivery`
  (one line, shared by stock, counts, expiry discounts, POS, clinical alternatives). Then delete the `expectedFailure` line on TC-MED-25.
- **F2 (code reading, not rendered).** The screen never passes `include_inactive`, so a deactivated medicine cannot be found or reactivated from the page. Only a CSV re-import reactivates it (API `PUT is_active=true` also works).
- **F3 (code reading).** The CSV import toast shows created and updated only, not the `reactivated` count the API returns.

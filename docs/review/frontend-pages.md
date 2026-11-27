# Review checklist: frontend pages slice

Slice: `frontend/src/pages/*` (20 pages, 8651 lines).
Status values: reviewed / fixed (PR) / left (reason). "Clean" means read in full, no finding.
Honest scope note: the middle and end of `POSPage.tsx`, the lower part of `SettingsPage.tsx` and the modals of `EmployeesPage.tsx` and `SuppliersPage.tsx` were read for the findings below, not yet line by line. They are marked "partial".

## Fixed
| File | Finding | Status |
|---|---|---|
| Customers, Inventory, Medicines, Dashboard, POS | bare `toLocale*String()` and raw percent text (Western digits in the Arabic UI) | fixed #460 (guard test `noRawLocale.test.ts`) |
| Dashboard, Employees, Hours | three copies of hours/time formatting; "1h 60m" rounding bug; English letters and Western digits in Arabic; raw KPI counts and dates | fixed #504 (shared `formatHoursMin`) |
| Reports | percent change and day ticks in Western digits; three requests with no abort | fixed #504 |
| Suppliers | "Receive" pre-filled an invented expiry (today + 450 days), which could stamp a false expiry on real stock | fixed #523 |
| Settings | shared-device and alert-rule saves fell back to defaults for missing keys, so a failed settings load followed by a save overwrote real values | fixed #523 |
| SecurityBackup | restore unguarded (double click); list load and downloads had no error handling | fixed #523 |
| Branches | transfer form defaulted to branch ids 1 and 2 even when they do not exist; forms not reset after success; raw quantity | fixed #523 |
| Finance | CSV export did not neutralise formulas; PDF export dropped `lang` and `branch_id` and had no catch; expense branch default had the same ids problem; save used a flag not a guard | fixed #523 |
| OwnerDigest | no abort: a slow older answer could overwrite a newer period or branch | fixed #523 |
| BarcodeStudio | no load error handling; old barcode stayed visible for an invalid one; copies field became NaN when cleared; raw quantity and date | fixed #523 |
| POS | `loadData` had no error handling (unhandled rejection; after a sale a failed reload would look like the sale failed) and a slow answer for a previous branch could replace the current branch's stock | fixed (POS load PR) |
| Settings (drivers, demo reset) | add/toggle driver unguarded (double Enter added the driver twice); a name of only spaces was accepted; demo reset re-entrant | fixed (Settings drivers PR) |
| Medicines, Inventory, Customers, Expirations, POS return | submit guards, paged loader | fixed earlier (#422, #453, #455) |

| EmployeesPage | update, resetPin, removeLeave and the two toggles unguarded; English fallback "load failed" in the Arabic UI (salary blank = 0 was checked: already handled) | fixed #524 |

## Reviewed, left (reason)
| SettingsPage | the delivery-drivers card is Arabic-only static text (no English strings) | needs owner-approved wording; left |
| File | Finding | Reason |
|---|---|---|
| POSPage | 1342-line monolith | partly done: pure money and unit maths (totals, wallet fee, line discount split) moved to `posMath.ts` with 13 unit tests, no behavior change, dead `remaining = 0` removed (this PR). The component itself (about 1300 lines of state, handlers and JSX) is still one file; splitting it needs more POS component tests first |
| POSPage | unit prices rounded per unit, so 3 strips can total 9.99 against a 10.00 box (1 piaster) | the server computes its own price; needs an owner decision |
| POSPage | `notify()` called inside `setCart` updaters (double toast, development StrictMode only); settings refetched on every `receiptSale` change | not changed without POS tests |
| DashboardPage | a failed refresh was silent while old data was shown | fixed: inline retry alert above the old data (this PR) |
| SecurityBackupPage | audit detail drawer has no dialog semantics | note only |
| SuppliersPage | batch number is pre-filled with a random value | kept: the field is required and editable; owner may want it blank too |
| components/SessionHoursPanel | duplicate `fmtHours` with the same rounding bug | outside this slice (components) |

## Reviewed, clean or fixed earlier
AdvancesPage, RotaPage, NotificationsPage, HoursPage (after #504), ShiftsPage, ExpirationsPage, InventoryPage, CustomersPage, MedicinesPage (render code partial).

## Refactors (behavior unchanged)
- POS: `posMath.ts` holds the pure money and unit maths; the sale payload split is one tested function.
- `formatHoursMin` and `csvCell` are shared helpers, removing four local copies.
- Suppliers and Branches use small `update…` helpers instead of mutating state objects in place.
- Settings, SecurityBackup and Finance use `useSubmitGuard`.

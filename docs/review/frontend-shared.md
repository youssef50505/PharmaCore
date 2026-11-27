# Review checklist: frontend shared slice

Slice: `frontend/src/components/*`, hooks, lib, API client, i18n catalogs.
Status values: reviewed / fixed (PR) / left (reason).

## Fixed
| File | Finding | Status |
|---|---|---|
| api.ts (`apiDownload`) | no active-user header, 401 `session_locked` signed the user out, no 409 handling, no timeout, ASCII-only filename, instant revoke | fixed #469 |
| components/PayslipButton.tsx | raw fetch, no active-user header, no server error text | fixed #469 (uses apiDownload) |
| context/AppContext.tsx | stored language not validated; branch selection and ETag cache leaked across users; `clearEtags` was dead code | fixed #501 |
| i18n.ts `formatPct` | printed "-0%" | fixed #501 |
| na.ts | "N/A" in the Arabic UI | fixed #501 |
| dateFormat.ts | bare `YYYY-MM-DD` parsed as UTC (could show previous day) | fixed #501 |

## Fixed (continued)
| File | Finding | Status |
|---|---|---|
| components/SessionHoursPanel.tsx | "1س 60د" rounding; local copy of the formatter | fixed #509 (new `src/formatHours.ts`, refactor: duplicate removed) |
| components/ProfitLoss, RotaCompare, ProductMovement, OwnerKpiPanel | no stale-response guard | fixed #511 (RotaCompare also clears rows on month change) |
| components/OwnerKpiPanel | svg and cash bar aria-labels English only | fixed #511 |
| components/ReturnInvoice.tsx | stale debounced search, fractional qty, no client validation, dead `defaultPrice`, duplicated tablet-price formula | fixed #515 (`lineProblem`, `priceFor`) |
| components/SetupWizard.tsx | posted untrimmed username/names | fixed #515 (`trimmedForm`, password untouched) |
| components/IdleLock.tsx | app behind the lock overlay stayed keyboard-reachable | fixed (this PR: `inert` while locked) |
| components/NotificationBell.tsx, Layout.tsx | Escape did not close dropdown / mobile drawer | fixed (this PR) |

## Left (needs visual baseline refresh or belongs to other owners)
- Latin digits in ProductMovement, OnNowPanel count, Layout badge, NotificationBell badge.
- English "v1.0 • Pharmacy ERP" in the Arabic sidebar.
- Raw doc path text in HelpGuideModal.
- Two different `formatDate` functions: `i18n.ts` (dateStyle short, returns the raw value when invalid, used by teammate pages POS/Customers/Inventory/Medicines/Dashboard/OwnerDigest) and `dateFormat.ts` (2-digit, returns '-'). Merging them changes visible output and touches teammate files, so it needs a baseline refresh and owner sign-off. Left.
- Same "1س 60د" hours bug in `pages/DashboardPage.tsx`, `pages/EmployeesPage.tsx`, `pages/HoursPage.tsx` (handoff to page owners).
- Flaky under full parallel vitest run: `AppContext.freshness.test.tsx` "drops this tab to the login screen" (passes alone).

## Reviewed, no findings
sharedDevice.ts, useDialogA11y.ts, Layout (except Escape), SwitchUserModal, LoginView, ChangePasswordModal, SetPinModal, PinNudge, DailyClosing, BranchOwnerPanel, WhoIsOn, SystemHealthPanel, MyRota, MedImage, DialogBox, LoadError, FirstDayChecklist, FirstStepsChecklist, HelpGuideModal (except path text), Skeleton, userDrafts.ts, localDate.ts, searchText.ts, useSubmitGuard.ts, useAbortSignal.ts, main.tsx, App.tsx.

## i18n catalog
- `i18n.ts` dictionary: 116 keys, each `{en, ar}`; scripted check found no empty value and no Arabic value without Arabic letters. Every `t('key')` call in the app resolves to a key (0 missing).
- 48 keys are not referenced by a literal `t('...')` call. Left: some may be used through dynamic keys, removal needs a usage audit by the page owners.
- Most UI text is inline `lang === 'ar' ? ... : ...`, not in the catalog (project idiom, left).

## Also reviewed
- `types.ts` (176 lines, no `any`), test files next to the slice (api*, dateFormat, i18n, localDate, searchText, userDrafts, useAbortSignal, hooks.submitGuard, component tests). No component is over 350 lines; Layout.tsx (344) is the longest and stays as is (split would touch the visual baselines).
- Added tests: api.download, review.format, formatHours, RotaCompare, SetupWizard trim, ReturnInvoice validation, IdleLock inert, NotificationBell Escape.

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

## Reviewed, planned fixes not yet merged
| File | Finding | Status |
|---|---|---|
| components/SessionHoursPanel.tsx | "1س 60د" rounding bug (round total minutes first) | planned |
| components/ProfitLoss, RotaCompare, ProductMovement, OwnerKpiPanel | no stale-response guard when filters change quickly | planned |
| components/OwnerKpiPanel | svg and cash bar lack Arabic aria-labels | planned |
| components/ReturnInvoice | stale debounced search, fractional qty, no client validation, dead `defaultPrice` | planned |
| components/SetupWizard | posts untrimmed username/names | planned |
| components/IdleLock | app behind the lock overlay stays keyboard-reachable (needs `inert`) | planned |
| NotificationBell, Layout drawer | Escape does not close | planned |

## Left (needs visual baseline refresh or belongs to other owners)
- Latin digits in ProductMovement, OnNowPanel count, Layout badge, NotificationBell badge.
- English "v1.0 • Pharmacy ERP" in the Arabic sidebar.
- Raw doc path text in HelpGuideModal.
- Duplicate `formatDate` in `i18n.ts` and `dateFormat.ts` (refactor: keep `dateFormat.ts`).
- Same "1س 60د" hours bug in `pages/DashboardPage.tsx`, `pages/EmployeesPage.tsx`, `pages/HoursPage.tsx` (handoff to page owners).
- Flaky under full parallel vitest run: `AppContext.freshness.test.tsx` "drops this tab to the login screen" (passes alone).

## Reviewed, no findings
sharedDevice.ts, useDialogA11y.ts, Layout (except Escape), SwitchUserModal, LoginView, ChangePasswordModal, SetPinModal, PinNudge, DailyClosing, BranchOwnerPanel, WhoIsOn, SystemHealthPanel, MyRota, MedImage, DialogBox, LoadError, FirstDayChecklist, FirstStepsChecklist, HelpGuideModal (except path text), Skeleton, userDrafts.ts, localDate.ts, searchText.ts, useSubmitGuard.ts, useAbortSignal.ts, main.tsx, App.tsx.

## Not yet read
- Middle of the `i18n.ts` dictionary (Arabic/English key completeness), `types.ts`, existing `*.test.*` files.

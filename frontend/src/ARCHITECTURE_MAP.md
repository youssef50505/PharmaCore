# Frontend Architecture Map

Feature-Sliced / Modular Layout with Feature Modules.

Everything is imported through the `@/*` alias (`@` = `src/`).

```
src/
  main.tsx, index.css, vite-env.d.ts   entry points
  test/                                  vitest setup + helpers
  architecture.test.ts                   layering rules (enforced by vitest)
  app/                                   composition root (only UI composition)
    App.tsx, ErrorBoundary.tsx
    Layout.tsx                           shell composer
    guard.test.tsx                       cross-module guard tests
  modules/<module>/
    {pages,components,lib,index.ts}
    auth        LoginView, ChangePasswordModal, SwitchUserModal, IdleLock, PinNudge, sharedDevice
    dashboard   DashboardPage, OwnerDigestPage, OwnerKpiPanel, checklists, SetupWizard, HelpGuideModal
    notifications  NotificationsPage, NotificationBell
    pos         POSPage, posMath, POSReceiptModal, POSReturnModal, POSSalesHistoryTable, ReturnInvoice
    catalog     MedicinesPage, BarcodeStudioPage, AlternativesModal, ClinicalAlertsBanner
    inventory   InventoryPage, ExpirationsPage, ShortageModal, ProductMovement
    purchasing  SuppliersPage
    customers   CustomersPage, RefillRadarPanel
    finance     FinancePage, ProfitLoss
    shifts      ShiftsPage, DailyClosing
    hr          EmployeesPage, RotaPage, AdvancesPage, HoursPage, RotaCompare, MyRota, PayslipButton,
                SessionHoursPanel, OnNowPanel, WhoIsOn
    reports     ReportsPage
    platform    SettingsPage, SecurityBackupPage, BranchesPage, BranchOwnerPanel, SystemHealthPanel
  shared/                              NO dependency on app/ or modules/
    api/        api.ts (+ download, etag, resilience tests)
    i18n/       i18n, dateFormat, formatHours, localDate, na
    lib/        csvCell, searchText, gs1Parser, userDrafts, desktop
    hooks/      useAbortSignal, useSubmitGuard, useDialogA11y
    state/      AppContext.tsx (+ freshness, ToastLive)
    ui/         DialogBox, Skeleton, MedImage, LoadError
    types/      index.ts (formerly types.ts)
```

Rules (enforced by `architecture.test.ts`):
1. `shared/` must not import `@/modules/*` or `@/app/*`.
2. `modules/` must not import `@/app/*`.
3. Cross-module imports go through per-module `index.ts` public API (currently direct imports - follow-up).

Migration: `frontend/scripts/codemod-imports.mjs` performs old-path -> new-path rewrite.

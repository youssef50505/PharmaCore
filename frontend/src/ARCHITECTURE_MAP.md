# Frontend architecture map

Feature-sliced / modular layout. Everything is imported through the `@/*` alias (`@` = `src/`).

```
src/
  main.tsx, index.css, vite-env.d.ts      entry points (read by backend/tests/test_offline_frontend.py)
  test/                                   vitest setup + helpers
  architecture.test.ts                    layering rules (enforced by vitest)
  app/                                    composition root
    App.tsx, ErrorBoundary.tsx
    Layout.tsx                            shell; composes auth / hr / notifications widgets
    *.test.tsx|ts                         cross-module guard tests (PagesCancel, TableScope,
                                          noRawLocale, noRawPrint, noInlineStrings,
                                          InventoryCustomers.guard, ThemeToggle, SwitchUserModal)
  shared/                                 no dependency on app/ or modules/
    api/        api.ts (+ download, etag, resilience tests)
    i18n/       i18n, dateFormat, localDate, na
    lib/        code128Only, csvCell, searchText, gs1Parser, print, routeHash, userDrafts, desktop
    hooks/      useAbortSignal, useSubmitGuard, useDialogA11y
    state/      AppContext.tsx (+ freshness, hash, ToastLive tests)
    ui/         DialogBox, Skeleton, MedImage, LoadError
    types/      index.ts
  modules/<module>/{index.ts,pages,components,lib}
    auth           LoginView, ChangePasswordModal, SetPinModal, SwitchUserModal, IdleLock, PinNudge, sharedDevice
    dashboard      DashboardPage, OwnerDigestPage, OwnerKpiPanel, checklists, SetupWizard, HelpGuideModal
    notifications  NotificationsPage, NotificationBell
    pos            POSPage, posMath, expiryHint, POSReceiptModal, POSReturnModal, POSSalesHistoryTable,
                   POSCartTable, POSSearchDialog, POSSplitPayments, POSInsurancePicker,
                   POSControlledCapture, POSTotalsPanel, ReturnInvoice
    catalog        MedicinesPage, BarcodeStudioPage, CatalogImportPage, ControlledRegisterPage,
                   AlternativesModal, ClinicalAlertsBanner, ImportItemsTable, ImportRunsPanel,
                   PriceHistoryList, ScanBox
    inventory      InventoryPage, ExpirationsPage, ExpiryDiscountsPanel, TransfersPage,
                   StockLedgerPage, RecallsPage, StockCountPanel, StocktakeHistory,
                   ShortageModal, ProductMovement
    purchasing     SuppliersPage
    customers      CustomersPage, RefillRadarPanel, CustomerAccountModal, PoliciesModal
    delivery       DeliveryPage
    finance        FinancePage, LedgerPage, InsurancePage, ProfitLoss, EInvoicePanel
    shifts         ShiftsPage, DailyClosing
    hr             EmployeesPage, RotaPage, AdvancesPage, HoursPage, RotaCompare, MyRota, PayslipButton,
                   SessionHoursPanel, OnNowPanel, WhoIsOn
    reports        ReportsPage
    platform       SettingsPage, SecurityBackupPage, BranchesPage, BranchOwnerPanel,
                   DesktopControlPanel, SystemHealthPanel
```

Tests are co-located with their subject (`Foo.test.tsx`, `Foo.<topic>.test.tsx`).

## Rules (enforced by `architecture.test.ts`)

1. `shared/` must not import `@/modules/*` or `@/app/*` (nor use relative parent imports into them).
2. `modules/` must not import `@/app/*`.
3. Every feature module exposes a public `index.ts` barrel (`modules/<name>/index.ts`).

`frontend/scripts/codemod-imports.mjs` is the one-shot script that performed the legacy move
(old path -> new path map, rewrote relative specifiers to `@/...`).

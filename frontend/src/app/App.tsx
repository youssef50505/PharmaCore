import React, { Suspense, lazy, useEffect, useState } from 'react';
import { AppProvider, useApp } from '@/shared/state/AppContext';
import { LoginView } from '@/modules/auth/components/LoginView';
import { apiRequest } from '@/shared/api/api';
import { loadCatalogue } from '@/shared/api/catalogue';
import { Layout } from '@/app/Layout';
// The setup screens run once in a machine's life, before the first account exists, so they are not first-load code.
const SetupWizard = lazy(() => import('@/modules/dashboard/components/SetupWizard').then((m) => ({ default: m.SetupWizard })));
const DashboardPage = lazy(() => import('@/modules/dashboard/pages/DashboardPage').then((m) => ({ default: m.DashboardPage })));
const MedicinesPage = lazy(() => import('@/modules/catalog/pages/MedicinesPage').then((m) => ({ default: m.MedicinesPage })));
const POSPage = lazy(() => import('@/modules/pos/pages/POSPage').then((m) => ({ default: m.POSPage })));
const InventoryPage = lazy(() => import('@/modules/inventory/pages/InventoryPage').then((m) => ({ default: m.InventoryPage })));
const ExpirationsPage = lazy(() => import('@/modules/inventory/pages/ExpirationsPage').then((m) => ({ default: m.ExpirationsPage })));
const SuppliersPage = lazy(() => import('@/modules/purchasing/pages/SuppliersPage').then((m) => ({ default: m.SuppliersPage })));
const CustomersPage = lazy(() => import('@/modules/customers/pages/CustomersPage').then((m) => ({ default: m.CustomersPage })));
const LedgerPage = lazy(() => import('@/modules/finance/pages/LedgerPage').then((m) => ({ default: m.LedgerPage })));
const PayrollRunPage = lazy(() => import('@/modules/hr/pages/PayrollRunPage').then((m) => ({ default: m.PayrollRunPage })));
const TransfersPage = lazy(() => import('@/modules/inventory/pages/TransfersPage').then((m) => ({ default: m.TransfersPage })));
const ControlledRegisterPage = lazy(() => import('@/modules/catalog/pages/ControlledRegisterPage').then((m) => ({ default: m.ControlledRegisterPage })));
const DeliveryPage = lazy(() => import('@/modules/delivery/pages/DeliveryPage').then((m) => ({ default: m.DeliveryPage })));
const InsurancePage = lazy(() => import('@/modules/finance/pages/InsurancePage').then((m) => ({ default: m.InsurancePage })));
const StockLedgerPage = lazy(() => import('@/modules/inventory/pages/StockLedgerPage').then((m) => ({ default: m.StockLedgerPage })));
const RecallsPage = lazy(() => import('@/modules/inventory/pages/RecallsPage').then((m) => ({ default: m.RecallsPage })));
const FinancePage = lazy(() => import('@/modules/finance/pages/FinancePage').then((m) => ({ default: m.FinancePage })));
const EmployeesPage = lazy(() => import('@/modules/hr/pages/EmployeesPage').then((m) => ({ default: m.EmployeesPage })));
const ReportsPage = lazy(() => import('@/modules/reports/pages/ReportsPage').then((m) => ({ default: m.ReportsPage })));
const OwnerDigestPage = lazy(() => import('@/modules/dashboard/pages/OwnerDigestPage').then((m) => ({ default: m.OwnerDigestPage })));
const NotificationsPage = lazy(() => import('@/modules/notifications/pages/NotificationsPage').then((m) => ({ default: m.NotificationsPage })));
const BarcodeStudioPage = lazy(() => import('@/modules/catalog/pages/BarcodeStudioPage').then((m) => ({ default: m.BarcodeStudioPage })));
const BranchesPage = lazy(() => import('@/modules/platform/pages/BranchesPage').then((m) => ({ default: m.BranchesPage })));
const SecurityBackupPage = lazy(() => import('@/modules/platform/pages/SecurityBackupPage').then((m) => ({ default: m.SecurityBackupPage })));
const SettingsPage = lazy(() => import('@/modules/platform/pages/SettingsPage').then((m) => ({ default: m.SettingsPage })));
const HoursPage = lazy(() => import('@/modules/hr/pages/HoursPage').then((m) => ({ default: m.HoursPage })));
const ShiftsPage = lazy(() => import('@/modules/shifts/pages/ShiftsPage').then((m) => ({ default: m.ShiftsPage })));
const AdvancesPage = lazy(() => import('@/modules/hr/pages/AdvancesPage').then((m) => ({ default: m.AdvancesPage })));
const RotaPage = lazy(() => import('@/modules/hr/pages/RotaPage').then((m) => ({ default: m.RotaPage })));

const AppRouter: React.FC = () => {
  const { user, authLoading, page, branches, selectedBranchId } = useApp();
  // First-run gate: a fresh production database has no users, so the wizard replaces the login screen.
  const [needsSetup, setNeedsSetup] = useState<boolean | null>(null);
  // Fail closed: the demo tiles carry well-known credentials (admin/admin123), so they stay
  // hidden unless the server explicitly reports demo mode. A failed or partial state call must
  // never expose them on a real pharmacy install.
  const [demoMode, setDemoMode] = useState(false);
  useEffect(() => {
    if (user) return;
    apiRequest<{ needs_setup: boolean; demo_mode?: boolean }>('/api/setup/state')
      .then((s) => {
        setNeedsSetup(!!s.needs_setup);
        setDemoMode(s.demo_mode === true);
      })
      .catch(() => setNeedsSetup(false)); // unreachable state endpoint: fall back to the login screen
  }, [user]);

  // Start the catalogue at sign-in, not when the till opens. The cashier's first scan used to wait for every
  // page of it; the till now joins a load that is usually already finished. Failures are ignored here: the till
  // asks for the same list itself and reports its own error.
  useEffect(() => {
    if (!user) return;
    const branch = selectedBranchId || user.branch_id || branches[0]?.id;
    if (branch) loadCatalogue(branch).catch(() => {});
  }, [user?.id, selectedBranchId, branches.length]);

  if (authLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50">
        <div className="w-8 h-8 border-4 border-teal-700 border-t-transparent rounded-full animate-spin" />
      </div>
    );
  }

  if (!user) {
    if (needsSetup === null) {
      return (
        <div className="min-h-screen flex items-center justify-center bg-slate-950">
          <div className="w-8 h-8 border-4 border-teal-700 border-t-transparent rounded-full animate-spin" />
        </div>
      );
    }
    return needsSetup ? (
      <Suspense fallback={<div className="min-h-screen flex items-center justify-center bg-slate-950">
        <div className="w-8 h-8 border-4 border-teal-700 border-t-transparent rounded-full animate-spin" />
      </div>}>
        <SetupWizard />
      </Suspense>
    ) : <LoginView demoMode={demoMode} />;
  }

  // route chunks load on demand; the fallback keeps the layout chrome in place
  const renderPage = () => {
    const allowed = user.permissions?.pages;
    if (allowed && !allowed.includes(page)) {
      return <HoursPage />;
    }
    switch (page) {
      case 'dashboard':
        return <DashboardPage />;
      case 'medicines':
        return <MedicinesPage />;
      case 'pos':
        return <POSPage />;
      case 'inventory':
        return <InventoryPage />;
      case 'expirations':
        return <ExpirationsPage />;
      case 'suppliers':
        return <SuppliersPage />;
      case 'customers':
        return <CustomersPage />;
      case 'finance':
        return <FinancePage />;
      case 'payroll':
        return <PayrollRunPage />;
      case 'recalls':
        return <RecallsPage />;
      case 'delivery':
        return <DeliveryPage />;
      case 'stockledger':
        return <StockLedgerPage />;
      case 'transfers':
        return <TransfersPage />;
      case 'controlled':
        return <ControlledRegisterPage />;
      case 'insurance':
        return <InsurancePage />;
      case 'ledger':
        return <LedgerPage />;
      case 'employees':
        return <EmployeesPage />;
      case 'reports':
        return <ReportsPage />;
      case 'digest':
        return <OwnerDigestPage />;
      case 'notifications':
        return <NotificationsPage />;
      case 'barcodes':
        return <BarcodeStudioPage />;
      case 'branches':
        return <BranchesPage />;
      case 'security':
        return <SecurityBackupPage />;
      case 'settings':
        return <SettingsPage />;
      case 'hours':
        return <HoursPage />;
      case 'shifts':
        return <ShiftsPage />;
      case 'advances':
        return <AdvancesPage />;
      case 'rota':
        return <RotaPage />;
      default:
        return <DashboardPage />;
    }
  };

  // key: a user switch remounts everything so no screen keeps the previous person's state.
  return (
    <Layout key={user.id}>
      <Suspense fallback={<div className="flex justify-center py-16"><div className="w-8 h-8 border-4 border-teal-700 border-t-transparent rounded-full animate-spin" /></div>}>
        {renderPage()}
      </Suspense>
    </Layout>
  );
};

export default function App() {
  return (
    <AppProvider>
      <AppRouter />
    </AppProvider>
  );
}

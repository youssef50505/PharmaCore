import React, { Suspense, lazy, useEffect, useState } from 'react';
import { AppProvider, useApp } from './context/AppContext';
import { LoginView } from './components/LoginView';
import { SetupWizard } from './components/SetupWizard';
import { apiRequest } from './api';
import { Layout } from './components/Layout';
const DashboardPage = lazy(() => import('./pages/DashboardPage').then((m) => ({ default: m.DashboardPage })));
const MedicinesPage = lazy(() => import('./pages/MedicinesPage').then((m) => ({ default: m.MedicinesPage })));
const POSPage = lazy(() => import('./pages/POSPage').then((m) => ({ default: m.POSPage })));
const InventoryPage = lazy(() => import('./pages/InventoryPage').then((m) => ({ default: m.InventoryPage })));
const ExpirationsPage = lazy(() => import('./pages/ExpirationsPage').then((m) => ({ default: m.ExpirationsPage })));
const SuppliersPage = lazy(() => import('./pages/SuppliersPage').then((m) => ({ default: m.SuppliersPage })));
const CustomersPage = lazy(() => import('./pages/CustomersPage').then((m) => ({ default: m.CustomersPage })));
const FinancePage = lazy(() => import('./pages/FinancePage').then((m) => ({ default: m.FinancePage })));
const EmployeesPage = lazy(() => import('./pages/EmployeesPage').then((m) => ({ default: m.EmployeesPage })));
const ReportsPage = lazy(() => import('./pages/ReportsPage').then((m) => ({ default: m.ReportsPage })));
const OwnerDigestPage = lazy(() => import('./pages/OwnerDigestPage').then((m) => ({ default: m.OwnerDigestPage })));
const NotificationsPage = lazy(() => import('./pages/NotificationsPage').then((m) => ({ default: m.NotificationsPage })));
const BarcodeStudioPage = lazy(() => import('./pages/BarcodeStudioPage').then((m) => ({ default: m.BarcodeStudioPage })));
const BranchesPage = lazy(() => import('./pages/BranchesPage').then((m) => ({ default: m.BranchesPage })));
const SecurityBackupPage = lazy(() => import('./pages/SecurityBackupPage').then((m) => ({ default: m.SecurityBackupPage })));
const SettingsPage = lazy(() => import('./pages/SettingsPage').then((m) => ({ default: m.SettingsPage })));
const HoursPage = lazy(() => import('./pages/HoursPage').then((m) => ({ default: m.HoursPage })));
const ShiftsPage = lazy(() => import('./pages/ShiftsPage').then((m) => ({ default: m.ShiftsPage })));
const AdvancesPage = lazy(() => import('./pages/AdvancesPage').then((m) => ({ default: m.AdvancesPage })));
const RotaPage = lazy(() => import('./pages/RotaPage').then((m) => ({ default: m.RotaPage })));

const AppRouter: React.FC = () => {
  const { user, authLoading, page } = useApp();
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
    return needsSetup ? <SetupWizard /> : <LoginView demoMode={demoMode} />;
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

import React, { useEffect, useState } from 'react';
import { AppProvider, useApp } from './context/AppContext';
import { LoginView } from './components/LoginView';
import { SetupWizard } from './components/SetupWizard';
import { apiRequest } from './api';
import { Layout } from './components/Layout';
import { DashboardPage } from './pages/DashboardPage';
import { MedicinesPage } from './pages/MedicinesPage';
import { POSPage } from './pages/POSPage';
import { InventoryPage } from './pages/InventoryPage';
import { ExpirationsPage } from './pages/ExpirationsPage';
import { SuppliersPage } from './pages/SuppliersPage';
import { CustomersPage } from './pages/CustomersPage';
import { FinancePage } from './pages/FinancePage';
import { EmployeesPage } from './pages/EmployeesPage';
import { ReportsPage } from './pages/ReportsPage';
import { OwnerDigestPage } from './pages/OwnerDigestPage';
import { NotificationsPage } from './pages/NotificationsPage';
import { BarcodeStudioPage } from './pages/BarcodeStudioPage';
import { BranchesPage } from './pages/BranchesPage';
import { SecurityBackupPage } from './pages/SecurityBackupPage';
import { SettingsPage } from './pages/SettingsPage';
import { HoursPage } from './pages/HoursPage';
import { ShiftsPage } from './pages/ShiftsPage';
import { AdvancesPage } from './pages/AdvancesPage';
import { RotaPage } from './pages/RotaPage';

const AppRouter: React.FC = () => {
  const { user, authLoading, page } = useApp();
  // First-run gate: a fresh production database has no users, so the wizard replaces the login screen.
  const [needsSetup, setNeedsSetup] = useState<boolean | null>(null);
  const [demoMode, setDemoMode] = useState(true); // default keeps the demo tiles when the state call fails
  useEffect(() => {
    if (user) return;
    apiRequest<{ needs_setup: boolean; demo_mode?: boolean }>('/api/setup/state')
      .then((s) => {
        setNeedsSetup(!!s.needs_setup);
        setDemoMode(s.demo_mode !== false);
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
  return <Layout key={user.id}>{renderPage()}</Layout>;
};

export default function App() {
  return (
    <AppProvider>
      <AppRouter />
    </AppProvider>
  );
}

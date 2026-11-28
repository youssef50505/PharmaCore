import React, { useEffect, useState } from 'react';
import {
  LayoutDashboard,
  ShoppingCart,
  Pill,
  Boxes,
  CalendarClock,
  Truck,
  Users,
  Wallet,
  UserCog,
  BarChart3,
  Bell,
  QrCode,
  Building2,
  ShieldCheck,
  Settings,
  Languages,
  LogOut,
  Menu,
  X,
  Clock,
  KeyRound,
  ArrowLeftRight,
  Hash,
  FileText,
  CircleHelp,
  Sun,
  Moon,
  AlertTriangle,
  RotateCcw,
} from 'lucide-react';
import { useApp } from '@/shared/state/AppContext';
import { apiRequest } from '@/shared/api/api';
import { DesktopEngineStatus, getDesktopBridge } from '@/shared/lib/desktop';
import { ChangePasswordModal } from '@/modules/auth/components/ChangePasswordModal';
import { SwitchUserModal } from '@/modules/auth/components/SwitchUserModal';
import { SetPinModal } from '@/modules/auth/components/SetPinModal';
import { HelpGuideModal } from '@/modules/dashboard/components/HelpGuideModal';
import { PageId } from '@/shared/types';
import { IdleLock } from '@/modules/auth/components/IdleLock';
import { PinNudge } from '@/modules/auth/components/PinNudge';
import { WhoIsOn } from '@/modules/hr/components/WhoIsOn';
import { NotificationBell } from '@/modules/notifications/components/NotificationBell';

interface NavItem {
  id: PageId;
  icon: React.ComponentType<{ className?: string }>;
  labelKey: string;
}

const NAV_ITEMS: NavItem[] = [
  { id: 'dashboard', icon: LayoutDashboard, labelKey: 'nav_dashboard' },
  { id: 'pos', icon: ShoppingCart, labelKey: 'nav_pos' },
  { id: 'medicines', icon: Pill, labelKey: 'nav_medicines' },
  { id: 'inventory', icon: Boxes, labelKey: 'nav_inventory' },
  { id: 'expirations', icon: CalendarClock, labelKey: 'nav_expirations' },
  { id: 'suppliers', icon: Truck, labelKey: 'nav_suppliers' },
  { id: 'customers', icon: Users, labelKey: 'nav_customers' },
  { id: 'finance', icon: Wallet, labelKey: 'nav_finance' },
  { id: 'employees', icon: UserCog, labelKey: 'nav_employees' },
  { id: 'reports', icon: BarChart3, labelKey: 'nav_reports' },
  { id: 'digest', icon: FileText, labelKey: 'nav_digest' },
  { id: 'notifications', icon: Bell, labelKey: 'nav_notifications' },
  { id: 'barcodes', icon: QrCode, labelKey: 'nav_barcodes' },
  { id: 'branches', icon: Building2, labelKey: 'nav_branches' },
  { id: 'security', icon: ShieldCheck, labelKey: 'nav_security' },
  { id: 'shifts', icon: Wallet, labelKey: 'nav_shifts' },
  { id: 'hours', icon: Clock, labelKey: 'nav_hours' },
  { id: 'advances', icon: Wallet, labelKey: 'nav_advances' },
  { id: 'rota', icon: CalendarClock, labelKey: 'nav_rota' },
  { id: 'settings', icon: Settings, labelKey: 'nav_settings' },
];

export const Layout: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const {
    user,
    lang,
    toggleLang,
    theme,
    toggleTheme,
    t,
    pick,
    page,
    setPage,
    branches,
    selectedBranchId,
    setSelectedBranchId,
    unreadNotifications,
    logout,
    notify,
  } = useApp();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [pwOpen, setPwOpen] = useState(false);
  const [pinOpen, setPinOpen] = useState(false);
  const [switchOpen, setSwitchOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [engineStatus, setEngineStatus] = useState<DesktopEngineStatus | null>(null);
  const [restartingEngine, setRestartingEngine] = useState(false);

  // Desktop Electron bridge integration: live engine status + tray/menu navigation
  useEffect(() => {
    const desktop = getDesktopBridge();
    if (!desktop) return;
    let active = true;
    desktop.getStatus?.().then((s) => { if (active) setEngineStatus(s); }).catch(() => {});
    const unsubStatus = desktop.onStatusChange?.((next) => {
      if (active) setEngineStatus(next);
    });
    const unsubNavigate = desktop.onNavigate?.((target) => {
      if (active && NAV_ITEMS.some((item) => item.id === target)) {
        setPage(target as PageId);
        setMobileOpen(false);
      }
    });
    return () => {
      active = false;
      unsubStatus?.();
      unsubNavigate?.();
    };
  }, [setPage]);

  const handleRestartEngine = async () => {
    const desktop = getDesktopBridge();
    if (!desktop || restartingEngine) return;
    setRestartingEngine(true);
    try {
      const res = await desktop.restartBackend();
      if (res.ok) {
        notify(lang === 'ar' ? 'تم إرسال أمر إعادة تشغيل المحرك' : 'Engine restart initiated', 'info');
      } else {
        notify(res.error || (lang === 'ar' ? 'تعذرت إعادة تشغيل المحرك' : 'Failed to restart engine'), 'error');
      }
    } catch (err: any) {
      notify(err?.message || (lang === 'ar' ? 'تعذرت إعادة تشغيل المحرك' : 'Failed to restart engine'), 'error');
    } finally {
      setRestartingEngine(false);
    }
  };

  // The idle lock screen asks for the switch screen with this event.
  useEffect(() => {
    const open = () => setSwitchOpen(true);
    window.addEventListener('pharmacore:switch-user', open);
    return () => window.removeEventListener('pharmacore:switch-user', open);
  }, []);

  // Reset viewport scroll to top whenever the active screen changes so navigating
  // from lower sidebar items never lands scrolled halfway down a new page.
  useEffect(() => {
    window.scrollTo({ top: 0, left: 0 });
  }, [page]);

  // Escape closes the mobile drawer
  useEffect(() => {
    if (!mobileOpen) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setMobileOpen(false); };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [mobileOpen]);

  const allowedPages = user?.permissions?.pages;
  const allowedNav = NAV_ITEMS.filter((item) => !allowedPages || allowedPages.includes(item.id));

  const handleAttendanceToggle = async () => {
    try {
      const res = await apiRequest<{ action: string }>('/api/attendance/toggle', { method: 'POST' });
      notify(
        lang === 'ar'
          ? `تم تحديث سجل الوردية: ${res.action === 'checked_in' ? 'تسجيل حضور' : 'تسجيل انصراف'}`
          : `Shift attendance updated: ${res.action.replace('_', ' ')}`,
        'info'
      );
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  return (
    <div className="min-h-screen flex bg-slate-50 text-slate-900">
      <a
        href="#main-content"
        onClick={(e) => {
          e.preventDefault();
          const m = document.getElementById('main-content');
          m?.focus();
          m?.scrollIntoView();
        }}
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:start-2 focus:z-[200] focus:px-4 focus:py-2 focus:rounded-xl focus:bg-teal-700 focus:text-white focus:text-sm focus:font-bold focus:shadow-lg"
      >
        {lang === 'ar' ? 'تخطي إلى المحتوى' : 'Skip to content'}
      </a>
      {/* Mobile Backdrop */}
      {mobileOpen && (
        <div
          className="fixed inset-0 bg-slate-900/50 z-40 lg:hidden"
          onClick={() => setMobileOpen(false)}
        />
      )}

      {/* Sidebar */}
      <aside
        className={`fixed lg:sticky lg:top-0 inset-y-0 start-0 z-50 h-screen lg:h-dvh w-64 shrink-0 bg-slate-900 text-slate-200 flex flex-col transition-transform duration-200 ${
          mobileOpen ? 'translate-x-0' : '-translate-x-full rtl:translate-x-full lg:translate-x-0 lg:rtl:translate-x-0'
        }`}
      >
        <div className="h-16 px-4 flex items-center justify-between border-b border-slate-800 shrink-0">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-teal-600 flex items-center justify-center shadow-sm">
              <Pill className="w-5 h-5 text-white" />
            </div>
            <div>
              <div className="font-bold text-white leading-tight text-base">{t('appName')}</div>
              <div className="text-[11px] text-teal-400 font-medium">v1.0 • Pharmacy ERP</div>
            </div>
          </div>
          <button
            aria-label={lang === 'ar' ? 'إغلاق القائمة' : 'Close menu'}
            className="lg:hidden p-1.5 rounded-lg hover:bg-slate-800 text-slate-400"
            onClick={() => setMobileOpen(false)}
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <nav aria-label={lang === 'ar' ? 'القائمة الرئيسية' : 'Main navigation'} className="flex-1 overflow-y-auto p-3 space-y-1">
          {allowedNav.map((item) => {
            const Icon = item.icon;
            const active = page === item.id;
            return (
              <button
                key={item.id}
                aria-current={active ? 'page' : undefined}
                onClick={() => {
                  setPage(item.id);
                  setMobileOpen(false);
                }}
                className={`w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-sm font-medium transition cursor-pointer ${
                  active
                    ? 'bg-teal-600 text-white shadow-sm'
                    : 'text-slate-300 hover:bg-slate-800 hover:text-white'
                }`}
              >
                <span className="flex items-center gap-3 truncate">
                  <Icon className={`w-4 h-4 shrink-0 ${active ? 'text-white' : 'text-slate-400'}`} />
                  <span className="truncate">{t(item.labelKey)}</span>
                </span>
                {item.id === 'notifications' && unreadNotifications > 0 && (
                  <span className="px-2 py-0.5 text-[11px] font-bold rounded-full bg-rose-500 text-white">
                    {unreadNotifications}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        {/* User Footer */}
        {user && (
          <div className="p-3 border-t border-slate-800 bg-slate-950/60 shrink-0 space-y-2">
            <div className="flex items-center justify-between gap-2 px-1">
              <div className="min-w-0 flex-1">
                <div className="text-xs font-bold text-white truncate">
                  {pick(user.full_name_en, user.full_name_ar)}
                </div>
                <div className="text-[11px] text-teal-400 truncate">{t(`role_${user.role}`)}</div>
              </div>
              <button
                onClick={logout}
                title={t('logout')}
                aria-label={t('logout')}
                className="p-2 rounded-lg text-slate-400 hover:text-rose-400 hover:bg-slate-800 transition cursor-pointer shrink-0"
              >
                <LogOut className="w-4 h-4" />
              </button>
            </div>
            <div className="grid grid-cols-4 gap-1 pt-1 border-t border-slate-800/80">
              <button
                onClick={() => setSwitchOpen(true)}
                title={lang === 'ar' ? 'تبديل المستخدم' : 'Switch user'}
                aria-label={lang === 'ar' ? 'تبديل المستخدم' : 'Switch user'}
                className="flex items-center justify-center p-1.5 rounded-lg text-slate-400 hover:text-teal-300 hover:bg-slate-800 transition cursor-pointer"
              >
                <ArrowLeftRight className="w-4 h-4" />
              </button>
              <button
                onClick={() => setPinOpen(true)}
                title={lang === 'ar' ? 'الرقم السري للتبديل' : 'Quick-switch PIN'}
                aria-label={lang === 'ar' ? 'الرقم السري للتبديل' : 'Quick-switch PIN'}
                className="flex items-center justify-center p-1.5 rounded-lg text-slate-400 hover:text-teal-300 hover:bg-slate-800 transition cursor-pointer"
              >
                <Hash className="w-4 h-4" />
              </button>
              <button
                onClick={() => setPwOpen(true)}
                title={lang === 'ar' ? 'تغيير كلمة المرور' : 'Change password'}
                aria-label={lang === 'ar' ? 'تغيير كلمة المرور' : 'Change password'}
                className="flex items-center justify-center p-1.5 rounded-lg text-slate-400 hover:text-teal-300 hover:bg-slate-800 transition cursor-pointer"
              >
                <KeyRound className="w-4 h-4" />
              </button>
              <button
                onClick={() => setHelpOpen(true)}
                title={lang === 'ar' ? 'دليل البدء السريع' : 'Quick-start guide'}
                aria-label={lang === 'ar' ? 'دليل البدء السريع' : 'Quick-start guide'}
                data-testid="help-open"
                className="flex items-center justify-center p-1.5 rounded-lg text-slate-400 hover:text-teal-300 hover:bg-slate-800 transition cursor-pointer"
              >
                <CircleHelp className="w-4 h-4" />
              </button>
            </div>
          </div>
        )}
      </aside>
      <IdleLock />
      <PinNudge />
      {pwOpen && <ChangePasswordModal onClose={() => setPwOpen(false)} />}
      {pinOpen && <SetPinModal onClose={() => setPinOpen(false)} />}
      {helpOpen && <HelpGuideModal onClose={() => setHelpOpen(false)} />}
      {switchOpen && <SwitchUserModal onClose={() => setSwitchOpen(false)} />}

      {/* Main Column */}
      <div className="flex-1 flex flex-col min-w-0">
        {/* Topbar */}
        <header className="h-16 bg-white border-b border-slate-200 px-4 lg:px-6 flex items-center justify-between gap-3 sticky top-0 z-30">
          <div className="flex items-center gap-3 min-w-0">
            <button
              onClick={() => setMobileOpen(true)}
              aria-label={lang === 'ar' ? 'فتح القائمة' : 'Open menu'}
              aria-expanded={mobileOpen}
              className="lg:hidden p-2 rounded-xl border border-slate-200 hover:bg-slate-100"
            >
              <Menu className="w-5 h-5" />
            </button>
            <h2 className="text-sm sm:text-lg font-bold leading-tight text-slate-900 line-clamp-2 sm:truncate">
              {t(`nav_${page}`)}
            </h2>
          </div>

          <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
            <WhoIsOn />
            {/* Branch Filter */}
            {page !== 'pos' && (!allowedPages || allowedPages.includes('dashboard')) && branches.length > 1 && (
            <select
              aria-label={t('allBranches')}
              value={selectedBranchId ?? ''}
              onChange={(e) => setSelectedBranchId(e.target.value ? Number(e.target.value) : null)}
              className="hidden sm:block text-xs font-semibold bg-slate-100 border border-slate-200 rounded-xl px-2.5 py-2 text-slate-700 outline-none focus:border-teal-600 whitespace-nowrap max-w-[155px] xl:max-w-[190px] shrink-0"
            >
              <option value="">{t('allBranches')}</option>
              {branches.map((b) => (
                <option key={b.id} value={b.id}>
                  {pick(b.name_en, b.name_ar)}
                </option>
              ))}
            </select>
            )}

            {/* Quick POS Button */}
            {page !== 'pos' && (!allowedPages || allowedPages.includes('pos')) && (
              <button
                onClick={() => setPage('pos')}
                className="hidden md:inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-semibold transition cursor-pointer whitespace-nowrap shrink-0"
              >
                <ShoppingCart className="w-3.5 h-3.5 shrink-0" />
                {lang === 'ar' ? 'نقطة البيع' : 'Quick POS'}
              </button>
            )}

            {/* Shift Toggle */}
            <button
              onClick={handleAttendanceToggle}
              title={t('checkInOut')}
              aria-label={t('checkInOut')}
              className="p-2 rounded-xl border border-slate-200 hover:bg-slate-100 text-slate-600 transition cursor-pointer shrink-0"
            >
              <Clock className="w-4 h-4" />
            </button>

            {/* Notifications Bell */}
            {(!allowedPages || allowedPages.includes('notifications')) && <NotificationBell />}

            {/* Theme Toggle */}
            <button
              type="button"
              onClick={toggleTheme}
              data-testid="theme-toggle"
              title={
                theme === 'dark'
                  ? (lang === 'ar' ? 'الوضع النهاري' : 'Light mode')
                  : (lang === 'ar' ? 'الوضع الليلي' : 'Dark mode')
              }
              aria-label={
                theme === 'dark'
                  ? (lang === 'ar' ? 'الوضع النهاري' : 'Light mode')
                  : (lang === 'ar' ? 'الوضع الليلي' : 'Dark mode')
              }
              aria-pressed={theme === 'dark'}
              className="p-2 rounded-xl border border-slate-200 hover:bg-slate-100 text-slate-600 transition cursor-pointer shrink-0"
            >
              {theme === 'dark' ? <Sun className="w-4 h-4 text-amber-400" /> : <Moon className="w-4 h-4 text-slate-600" />}
            </button>

            {/* Language / RTL Switch */}
            <button
              onClick={toggleLang}
              className="inline-flex items-center gap-1.5 px-2.5 sm:px-3 py-2 rounded-xl border border-slate-200 hover:bg-slate-100 text-xs font-bold text-slate-700 transition cursor-pointer whitespace-nowrap shrink-0"
            >
              <Languages className="w-4 h-4 text-teal-700 shrink-0" />
              {lang === 'en' ? 'عربي' : 'EN'}
            </button>
          </div>
        </header>

        {/* Desktop Engine Status Banner (only visible in Electron when restarting or errored) */}
        {(engineStatus?.state === 'restarting' || engineStatus?.state === 'error') && (
          <div
            role={engineStatus.state === 'error' ? 'alert' : 'status'}
            data-testid="desktop-engine-banner"
            className={`px-4 lg:px-6 py-2.5 border-b flex flex-wrap items-center justify-between gap-2 text-xs font-semibold ${
              engineStatus.state === 'error'
                ? 'bg-rose-50 border-rose-200 text-rose-700'
                : 'bg-amber-50 border-amber-200 text-amber-800'
            }`}
          >
            <div className="flex items-center gap-2 min-w-0">
              <AlertTriangle className="w-4 h-4 shrink-0" />
              <span className="truncate">
                {engineStatus.state === 'restarting'
                  ? lang === 'ar'
                    ? 'جاري إعادة تشغيل محرك فارما كور المحلي...'
                    : 'PharmaCore local engine is restarting...'
                  : lang === 'ar'
                  ? `تعذر تشغيل محرك فارما كور المحلي${engineStatus.lastError ? `: ${engineStatus.lastError}` : ''}`
                  : `PharmaCore local engine error${engineStatus.lastError ? `: ${engineStatus.lastError}` : ''}`}
              </span>
            </div>
            <button
              type="button"
              onClick={handleRestartEngine}
              disabled={restartingEngine}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white border border-slate-200 hover:bg-slate-50 text-slate-800 text-xs font-bold cursor-pointer disabled:opacity-60 shrink-0"
            >
              <RotateCcw className={`w-3.5 h-3.5 ${restartingEngine ? 'animate-spin' : ''}`} />
              {lang === 'ar' ? 'إعادة التشغيل' : 'Restart'}
            </button>
          </div>
        )}

        {/* Page Content */}
        <main id="main-content" tabIndex={-1} className="outline-none flex-1 p-4 lg:p-6 overflow-x-hidden max-w-[1600px] w-full mx-auto">
          {children}
        </main>
      </div>
    </div>
  );
};


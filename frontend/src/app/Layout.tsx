import React, { useEffect, useState } from 'react';
import {
  ShoppingCart,
  Languages,
  Menu,
  Clock,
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
import { NAV_ITEMS, Sidebar } from '@/app/Sidebar';
import { OfflineBanner } from '@/shared/ui/OfflineBanner';
import { LicenseBanner } from '@/modules/platform/components/LicenseBanner';

const SIDEBAR_COLLAPSE_KEY = 'pharmacore_sidebar_collapsed';

function readInitialCollapsed(): boolean {
  try {
    return localStorage.getItem(SIDEBAR_COLLAPSE_KEY) === '1';
  } catch {
    return false;
  }
}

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
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(readInitialCollapsed);
  const [pwOpen, setPwOpen] = useState(false);
  const [pinOpen, setPinOpen] = useState(false);
  const [switchOpen, setSwitchOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [engineStatus, setEngineStatus] = useState<DesktopEngineStatus | null>(null);
  const [restartingEngine, setRestartingEngine] = useState(false);

  const toggleSidebarCollapsed = () => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      try {
        localStorage.setItem(SIDEBAR_COLLAPSE_KEY, next ? '1' : '0');
      } catch {
        // ignore storage errors
      }
      return next;
    });
  };

  // Desktop Electron bridge integration: live engine status + tray/menu navigation
  // The menu offers every page, so a menu shortcut must clear the same permission check
  // the sidebar and the deep-link hash enforce: a page outside the person's list is refused.
  const userForMenu = React.useRef(user);
  userForMenu.current = user;
  useEffect(() => {
    const desktop = getDesktopBridge();
    if (!desktop) return;
    let active = true;
    desktop.getStatus?.().then((s) => { if (active) setEngineStatus(s); }).catch(() => {});
    const unsubStatus = desktop.onStatusChange?.((next) => {
      if (active) setEngineStatus(next);
    });
    const unsubNavigate = desktop.onNavigate?.((target) => {
      const pages = userForMenu.current?.permissions?.pages;
      if (pages && !pages.includes(target as PageId)) return;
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
    try {
      if (typeof window !== 'undefined' && typeof window.scrollTo === 'function') {
        window.scrollTo({ top: 0, left: 0 });
      }
    } catch {
      // jsdom does not implement scrollTo
    }
  }, [page]);

  // Auto-close the mobile drawer if the window expands to desktop width
  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia('(min-width: 1024px)');
    const onChange = (e: MediaQueryListEvent) => {
      if (e.matches) setMobileOpen(false);
    };
    mq.addEventListener?.('change', onChange);
    return () => mq.removeEventListener?.('change', onChange);
  }, []);

  // Lock body scroll and listen for Escape while mobile drawer is open
  useEffect(() => {
    if (!mobileOpen) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setMobileOpen(false); };
    document.addEventListener('keydown', onKey);
    return () => {
      document.body.style.overflow = prevOverflow;
      document.removeEventListener('keydown', onKey);
    };
  }, [mobileOpen]);

  const allowedPages = user?.permissions?.pages;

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
    <div className="h-[calc(100dvh/var(--app-zoom,1))] overflow-hidden flex bg-slate-50 text-slate-900">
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
      <Sidebar
        user={user}
        lang={lang}
        t={t}
        pick={pick}
        page={page}
        setPage={setPage}
        allowedPages={allowedPages}
        unreadNotifications={unreadNotifications}
        mobileOpen={mobileOpen}
        setMobileOpen={setMobileOpen}
        collapsed={sidebarCollapsed}
        onToggleCollapse={toggleSidebarCollapsed}
        onSwitchUser={() => setSwitchOpen(true)}
        onOpenPin={() => setPinOpen(true)}
        onOpenPassword={() => setPwOpen(true)}
        onOpenHelp={() => setHelpOpen(true)}
        onLogout={logout}
      />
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
        <main id="main-content" tabIndex={-1} className="outline-none flex min-h-0 flex-1 flex-col overflow-y-auto overflow-x-hidden p-4 lg:p-6 max-w-[1600px] w-full mx-auto">
          <OfflineBanner />
          <LicenseBanner />
          {children}
        </main>
      </div>
    </div>
  );
};


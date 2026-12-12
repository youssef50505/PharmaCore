import React from 'react';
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
  LogOut,
  X,
  Clock,
  KeyRound,
  ArrowLeftRight,
  ScrollText,
  OctagonAlert,
  Hash,
  FileText,
  BookOpen,
  CircleHelp,
  PanelLeftClose,
  PanelLeftOpen,
  Bike,
  HeartHandshake,
} from 'lucide-react';
import { AuthUser, PageId } from '@/shared/types';
import { localizeDigits } from '@/shared/i18n/i18n';
import { setZoom, stepZoom, ZOOM_MAX, ZOOM_MIN } from '@/shared/lib/zoom';
import { useZoom } from '@/shared/hooks/useZoom';

export interface NavItem {
  id: PageId;
  icon: React.ComponentType<{ className?: string }>;
  labelKey: string;
}

export interface NavGroup {
  id: string;
  labelAr: string;
  labelEn: string;
  items: NavItem[];
}

export const NAV_GROUPS: NavGroup[] = [
  {
    id: 'daily',
    labelAr: 'العمليات اليومية',
    labelEn: 'Daily Operations',
    items: [
      { id: 'dashboard', icon: LayoutDashboard, labelKey: 'nav_dashboard' },
      { id: 'pos', icon: ShoppingCart, labelKey: 'nav_pos' },
      { id: 'shifts', icon: Wallet, labelKey: 'nav_shifts' },
      { id: 'customers', icon: Users, labelKey: 'nav_customers' },
      { id: 'delivery', icon: Bike, labelKey: 'nav_delivery' },
      { id: 'insurance', icon: HeartHandshake, labelKey: 'nav_insurance' },
    ],
  },
  {
    id: 'pharmacy',
    labelAr: 'الأدوية والمخزون',
    labelEn: 'Pharmacy & Stock',
    items: [
      { id: 'medicines', icon: Pill, labelKey: 'nav_medicines' },
      { id: 'inventory', icon: Boxes, labelKey: 'nav_inventory' },
      { id: 'expirations', icon: CalendarClock, labelKey: 'nav_expirations' },
      { id: 'transfers', icon: ArrowLeftRight, labelKey: 'nav_transfers' },
      { id: 'stockledger', icon: ScrollText, labelKey: 'nav_stockledger' },
      { id: 'recalls', icon: OctagonAlert, labelKey: 'nav_recalls' },
      { id: 'controlled', icon: ShieldCheck, labelKey: 'nav_controlled' },
      { id: 'suppliers', icon: Truck, labelKey: 'nav_suppliers' },
      { id: 'barcodes', icon: QrCode, labelKey: 'nav_barcodes' },
    ],
  },
  {
    id: 'insights',
    labelAr: 'المالية والتقارير',
    labelEn: 'Finance & Reports',
    items: [
      { id: 'finance', icon: Wallet, labelKey: 'nav_finance' },
      { id: 'ledger', icon: BookOpen, labelKey: 'nav_ledger' },
      { id: 'reports', icon: BarChart3, labelKey: 'nav_reports' },
      { id: 'digest', icon: FileText, labelKey: 'nav_digest' },
      { id: 'notifications', icon: Bell, labelKey: 'nav_notifications' },
    ],
  },
  {
    id: 'team',
    labelAr: 'فريق العمل',
    labelEn: 'Team & HR',
    items: [
      { id: 'employees', icon: UserCog, labelKey: 'nav_employees' },
      { id: 'hours', icon: Clock, labelKey: 'nav_hours' },
      { id: 'rota', icon: CalendarClock, labelKey: 'nav_rota' },
      { id: 'advances', icon: Wallet, labelKey: 'nav_advances' },
      { id: 'payroll', icon: Wallet, labelKey: 'nav_payroll' },
    ],
  },
  {
    id: 'system',
    labelAr: 'النظام والإدارة',
    labelEn: 'System & Admin',
    items: [
      { id: 'branches', icon: Building2, labelKey: 'nav_branches' },
      { id: 'security', icon: ShieldCheck, labelKey: 'nav_security' },
      { id: 'settings', icon: Settings, labelKey: 'nav_settings' },
    ],
  },
];

export const NAV_ITEMS: NavItem[] = NAV_GROUPS.flatMap((g) => g.items);

function userInitials(name: string): string {
  const parts = (name || '')
    .replace(/^(د\.|Dr\.)\s*/i, '')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (parts.length === 0) return 'PC';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
}

interface SidebarProps {
  user: AuthUser | null;
  lang: 'en' | 'ar';
  t: (key: string) => string;
  pick: (en?: string | null, ar?: string | null) => string;
  page: PageId;
  setPage: (p: PageId) => void;
  allowedPages?: string[];
  unreadNotifications: number;
  mobileOpen: boolean;
  setMobileOpen: (open: boolean) => void;
  collapsed: boolean;
  onToggleCollapse: () => void;
  onSwitchUser: () => void;
  onOpenPin: () => void;
  onOpenPassword: () => void;
  onOpenHelp: () => void;
  onLogout: () => void;
}

export const Sidebar: React.FC<SidebarProps> = ({
  user,
  lang,
  t,
  pick,
  page,
  setPage,
  allowedPages,
  unreadNotifications,
  mobileOpen,
  setMobileOpen,
  collapsed,
  onToggleCollapse,
  onSwitchUser,
  onOpenPin,
  onOpenPassword,
  onOpenHelp,
  onLogout,
}) => {
  const visibleGroups = NAV_GROUPS.map((group) => ({
    ...group,
    items: group.items.filter((item) => !allowedPages || allowedPages.includes(item.id)),
  })).filter((group) => group.items.length > 0);

  const displayName = user ? pick(user.full_name_en, user.full_name_ar) : '';
  const initials = userInitials(displayName);
  const zoom = useZoom();
  const collapseLabel = collapsed
    ? lang === 'ar' ? 'توسيع القائمة الجانبية' : 'Expand sidebar'
    : lang === 'ar' ? 'طي القائمة الجانبية' : 'Collapse sidebar';

  return (
    <>
      {/* Mobile / Tablet Backdrop */}
      {mobileOpen && (
        <div
          aria-hidden="true"
          className="fixed inset-0 bg-slate-950/60 backdrop-blur-[2px] z-40 lg:hidden transition-opacity"
          onClick={() => setMobileOpen(false)}
        />
      )}

      {/* Responsive Sidebar: Off-canvas drawer on <lg, sticky collapsible rail on >=lg */}
      <aside
        data-collapsed={collapsed ? 'true' : 'false'}
        className={`sidebar-shell fixed lg:sticky lg:top-0 inset-y-0 start-0 z-50 h-screen lg:h-[calc(100dvh/var(--app-zoom,1))] w-[272px] max-w-[85vw] ${
          collapsed ? 'lg:w-[74px]' : 'lg:w-[268px]'
        } shrink-0 bg-slate-900 text-slate-200 border-e border-slate-800/80 flex flex-col transition-[transform,width] duration-200 ease-out shadow-2xl lg:shadow-none ${
          mobileOpen
            ? 'translate-x-0 pointer-events-auto'
            : '-translate-x-full rtl:translate-x-full pointer-events-none lg:pointer-events-auto lg:translate-x-0 lg:rtl:translate-x-0'
        }`}
      >
        {/* Brand Header */}
        <div
          className={`h-16 px-3.5 flex items-center ${
            collapsed ? 'justify-between lg:justify-center lg:px-2' : 'justify-between'
          } border-b border-slate-800/90 shrink-0 gap-2`}
        >
          <div className={`flex items-center gap-2.5 min-w-0 ${collapsed ? 'lg:hidden' : ''}`}>
            <div className="w-9 h-9 rounded-xl bg-teal-600 flex items-center justify-center shadow-sm shadow-teal-950/50 shrink-0 ring-1 ring-white/10">
              <Pill className="w-5 h-5 text-white" />
            </div>
            <div className="min-w-0">
              <div className="font-extrabold text-white leading-tight text-base truncate">{t('appName')}</div>
              <div className="flex items-center gap-1.5 mt-0.5">
                <span className="inline-block px-1.5 py-px rounded bg-teal-500/15 text-teal-300 text-[11px] font-bold tracking-wide">
                  v2.0
                </span>
                <span className="text-[11px] text-slate-400 font-medium truncate">
                  {lang === 'ar' ? 'نظام صيدليات' : 'Pharmacy ERP'}
                </span>
              </div>
            </div>
          </div>

          {/* #2693: the staff who cannot read this bar should not have to hunt in the View menu. A- / A+ with the level
              they are on, in the header so it stays reachable at any zoom and on every page. */}
          <div className="hidden lg:flex items-center gap-0.5 rounded-lg bg-slate-800/60 p-0.5 shrink-0" role="group" aria-label={lang === 'ar' ? 'حجم الواجهة' : 'Interface size'}>
            <button
              type="button"
              onClick={() => setZoom(stepZoom(zoom, -1))}
              disabled={zoom <= ZOOM_MIN}
              title={lang === 'ar' ? 'تصغير الواجهة' : 'Make the interface smaller'}
              aria-label={lang === 'ar' ? 'تصغير الواجهة' : 'Zoom out'}
              data-testid="zoom-out"
              className="flex items-center justify-center w-7 h-7 rounded-md text-[11px] font-bold text-slate-300 hover:text-white hover:bg-slate-700 transition cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
            >
              A-
            </button>
            <span data-testid="zoom-level" aria-live="polite" className="px-0.5 text-[10px] font-bold text-slate-300 tabular-nums">
              {localizeDigits(String(zoom), lang)}%
            </span>
            <button
              type="button"
              onClick={() => setZoom(stepZoom(zoom, 1))}
              disabled={zoom >= ZOOM_MAX}
              title={lang === 'ar' ? 'تكبير الواجهة' : 'Make the interface bigger'}
              aria-label={lang === 'ar' ? 'تكبير الواجهة' : 'Zoom in'}
              data-testid="zoom-in"
              className="flex items-center justify-center w-7 h-7 rounded-md text-[11px] font-bold text-slate-300 hover:text-white hover:bg-slate-700 transition cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
            >
              A+
            </button>
          </div>

          {/* Desktop Collapse / Expand Toggle */}
          <button
            type="button"
            onClick={onToggleCollapse}
            title={collapseLabel}
            aria-label={collapseLabel}
            aria-pressed={collapsed}
            data-testid="sidebar-collapse-toggle"
            className="hidden lg:inline-flex items-center justify-center w-8 h-8 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800/90 transition cursor-pointer shrink-0"
          >
            {collapsed ? (
              <PanelLeftOpen className="w-4 h-4 rtl:scale-x-[-1]" />
            ) : (
              <PanelLeftClose className="w-4 h-4 rtl:scale-x-[-1]" />
            )}
          </button>

          {/* Mobile Close Button */}
          <button
            type="button"
            aria-label={lang === 'ar' ? 'إغلاق القائمة' : 'Close menu'}
            className="lg:hidden p-2 rounded-xl hover:bg-slate-800 text-slate-400 hover:text-white transition cursor-pointer shrink-0"
            onClick={() => setMobileOpen(false)}
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Grouped Navigation */}
        <nav
          aria-label={lang === 'ar' ? 'القائمة الرئيسية' : 'Main navigation'}
          className={`flex-1 overflow-y-auto overflow-x-hidden py-3 ${
            collapsed ? 'px-3 lg:px-2' : 'px-3'
          } space-y-3.5`}
        >
          {visibleGroups.map((group, groupIdx) => (
            <div key={group.id} className="space-y-1">
              {/* Group Label (Full mode) / Subtle Divider (Desktop Mini-Rail) */}
              <div
                className={`px-2.5 pt-1 pb-1.5 text-[13px] font-bold uppercase tracking-wider text-slate-300 select-none ${
                  collapsed ? 'lg:hidden' : ''
                }`}
              >
                {lang === 'ar' ? group.labelAr : group.labelEn}
              </div>
              {groupIdx > 0 && collapsed && (
                <div className="hidden lg:block mx-2 my-1.5 border-t border-slate-800/90" aria-hidden="true" />
              )}

              {group.items.map((item) => {
                const Icon = item.icon;
                const active = page === item.id;
                const label = t(item.labelKey);
                const showBadge = item.id === 'notifications' && unreadNotifications > 0;
                return (
                  <button
                    key={item.id}
                    type="button"
                    aria-current={active ? 'page' : undefined}
                    title={label}
                    onClick={() => {
                      setPage(item.id);
                      setMobileOpen(false);
                    }}
                    className={`group relative w-full flex items-center ${
                      collapsed ? 'justify-between lg:justify-center lg:px-0' : 'justify-between'
                    } px-2.5 py-2.5 min-h-[44px] rounded-xl text-[17px] font-semibold transition-all duration-150 cursor-pointer ${
                      active
                        ? 'bg-teal-600 text-white shadow-sm shadow-teal-950/40'
                        : 'text-slate-300 hover:bg-slate-800/80 hover:text-white'
                    }`}
                  >
                    {active && (
                      <span
                        aria-hidden="true"
                        className="absolute inset-y-2 start-0.5 w-1 rounded-full bg-white/80"
                      />
                    )}
                    <span
                      className={`flex items-center gap-2.5 min-w-0 ${
                        collapsed ? 'lg:gap-0 lg:justify-center' : ''
                      }`}
                    >
                      <Icon
                        className={`w-5 h-5 shrink-0 transition-colors ${
                          active ? 'text-white' : 'text-slate-400 group-hover:text-teal-300'
                        }`}
                      />
                      <span className={`truncate ${collapsed ? 'lg:hidden' : ''}`}>{label}</span>
                    </span>
                    {showBadge && (
                      <>
                      <span
                        aria-hidden="true"
                        className={`${
                          collapsed
                            ? 'px-1.5 py-0.5 lg:absolute lg:top-1 lg:end-1.5 lg:px-1 lg:py-0 lg:min-w-[16px] lg:h-4 lg:flex lg:items-center lg:justify-center'
                            : 'px-2 py-0.5'
                        } text-[11px] font-bold rounded-full bg-rose-500 text-white leading-tight shrink-0`}
                      >
                        {localizeDigits(unreadNotifications > 99 ? '99+' : String(unreadNotifications), lang)}
                      </span>
                      {/* The badge is a number glued to the label, so a screen reader read the button as
                          "التنبيهات والإشعارات٧". The count is announced in words instead. */}
                      <span className="sr-only">
                        {lang === 'ar'
                          ? `، ${localizeDigits(String(unreadNotifications), lang)} غير مقروء`
                          : `, ${unreadNotifications} unread`}
                      </span>
                      </>
                    )}
                  </button>
                );
              })}
            </div>
          ))}
        </nav>

        {/* User Footer Card */}
        {user && (
          <div className={`p-2.5 border-t border-slate-800/90 bg-slate-950/60 shrink-0 ${collapsed ? 'lg:px-2' : ''}`}>
            <div className="rounded-xl bg-slate-900/90 border border-slate-800/90 p-2 space-y-2">
              <div
                className={`flex items-center gap-2.5 ${
                  collapsed ? 'justify-between lg:flex-col lg:gap-2' : 'justify-between'
                }`}
              >
                <div className={`flex items-center gap-2.5 min-w-0 flex-1 ${collapsed ? 'lg:flex-none' : ''}`}>
                  <div
                    title={`${displayName} — ${t(`role_${user.role}`)}`}
                    className="relative w-8 h-8 rounded-lg bg-teal-600/20 border border-teal-500/30 text-teal-300 text-xs font-extrabold flex items-center justify-center shrink-0"
                  >
                    {initials}
                    <span
                      aria-hidden="true"
                      className="absolute -bottom-0.5 -end-0.5 w-2.5 h-2.5 rounded-full bg-emerald-400 ring-2 ring-slate-900"
                    />
                  </div>
                  <div className={`min-w-0 flex-1 ${collapsed ? 'lg:hidden' : ''}`}>
                    <div className="text-sm font-bold text-white truncate">{displayName}</div>
                    <div className="text-xs text-teal-400 truncate">{t(`role_${user.role}`)}</div>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={onLogout}
                  title={t('logout')}
                  aria-label={t('logout')}
                  className="p-2 rounded-lg text-slate-400 hover:text-rose-400 hover:bg-rose-500/10 transition cursor-pointer shrink-0"
                >
                  <LogOut className="w-[18px] h-[18px]" />
                </button>
              </div>

              <div className={`grid grid-cols-4 gap-1 pt-1.5 border-t border-slate-800/80 ${collapsed ? 'lg:hidden' : ''}`}>
                <button
                  type="button"
                  onClick={onSwitchUser}
                  title={lang === 'ar' ? 'تبديل المستخدم' : 'Switch user'}
                  aria-label={lang === 'ar' ? 'تبديل المستخدم' : 'Switch user'}
                  className="flex items-center justify-center min-h-[36px] p-2 rounded-lg text-slate-400 hover:text-teal-300 hover:bg-slate-800 transition cursor-pointer"
                >
                  <ArrowLeftRight className="w-[18px] h-[18px]" />
                </button>
                <button
                  type="button"
                  onClick={onOpenPin}
                  title={lang === 'ar' ? 'الرقم السري للتبديل' : 'Quick-switch PIN'}
                  aria-label={lang === 'ar' ? 'الرقم السري للتبديل' : 'Quick-switch PIN'}
                  className="flex items-center justify-center min-h-[36px] p-2 rounded-lg text-slate-400 hover:text-teal-300 hover:bg-slate-800 transition cursor-pointer"
                >
                  <Hash className="w-[18px] h-[18px]" />
                </button>
                <button
                  type="button"
                  onClick={onOpenPassword}
                  title={lang === 'ar' ? 'تغيير كلمة المرور' : 'Change password'}
                  aria-label={lang === 'ar' ? 'تغيير كلمة المرور' : 'Change password'}
                  className="flex items-center justify-center min-h-[36px] p-2 rounded-lg text-slate-400 hover:text-teal-300 hover:bg-slate-800 transition cursor-pointer"
                >
                  <KeyRound className="w-[18px] h-[18px]" />
                </button>
                <button
                  type="button"
                  onClick={onOpenHelp}
                  title={lang === 'ar' ? 'دليل البدء السريع' : 'Quick-start guide'}
                  aria-label={lang === 'ar' ? 'دليل البدء السريع' : 'Quick-start guide'}
                  data-testid="help-open"
                  className="flex items-center justify-center min-h-[36px] p-2 rounded-lg text-slate-400 hover:text-teal-300 hover:bg-slate-800 transition cursor-pointer"
                >
                  <CircleHelp className="w-[18px] h-[18px]" />
                </button>
              </div>
            </div>
          </div>
        )}
      </aside>
    </>
  );
};

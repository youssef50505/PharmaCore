import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { apiRequest, clearEtags, getStoredToken, setActiveUserId, setStoredToken } from '@/shared/api/api';
import { formatEGP, Lang, pickLang, translate } from '@/shared/i18n/i18n';
import { AuthUser, BranchItem, PageId } from '@/shared/types';
import { restoreDrafts, stashDrafts } from '@/shared/lib/userDrafts';
import { clearPageHash, pageFromHash, writePageHash } from '@/shared/lib/routeHash';
import { DIALOG_TOAST_LAYER, TOAST_LAYER } from '@/shared/ui/layers';
import { dialogToastPlacement } from '@/shared/ui/dialogPresence';
import { useDialogBox } from '@/shared/ui/useDialogBox';

interface Toast {
  id: number;
  message: string;
  type: 'success' | 'error' | 'info';
}

export type ThemeMode = 'light' | 'dark';
export type AccentPalette = 'teal' | 'emerald' | 'sapphire';

interface AppContextValue {
  user: AuthUser | null;
  authLoading: boolean;
  /** The server could not be reached on the last boot. The session is kept; the screen offers a retry. */
  serverUnreachable: boolean;
  retryBoot: () => void;
  lang: Lang;
  setLang: (l: Lang) => void;
  toggleLang: () => void;
  theme: ThemeMode;
  setTheme: (t: ThemeMode) => void;
  toggleTheme: () => void;
  accent: AccentPalette;
  setAccent: (a: AccentPalette) => void;
  t: (key: string) => string;
  pick: (en?: string | null, ar?: string | null) => string;
  money: (val?: number | null) => string;
  page: PageId;
  setPage: (p: PageId) => void;
  branches: BranchItem[];
  selectedBranchId: number | null;
  setSelectedBranchId: (id: number | null) => void;
  unreadNotifications: number;
  refreshGlobal: () => Promise<void>;
  loginSuccess: (token: string, user: AuthUser) => void;
  logout: () => void;
  switchUser: (userId: number, cred: { pin?: string; password?: string }) => Promise<void>;
  /** `ttl` is how long the toast stays up, in milliseconds: a refusal the cashier has to read and act on asks for
   *  longer than the default, a confirmation does not. */
  notify: (message: string, type?: 'success' | 'error' | 'info', ttl?: number) => void;
  posQuickBarcode: string | null;
  setPosQuickBarcode: (code: string | null) => void;
}

// First page a user may open (the delivery role has only "hours").
const firstPage = (u: AuthUser | null): PageId => {
  const pages = u?.permissions?.pages;
  if (!pages || pages.includes('dashboard')) return 'dashboard';
  return (pages[0] as PageId) || 'hours';
};

// A deep link (#/pos) wins over the default landing page, but only for a page this person may open:
// pasting someone else's link must not skip the permission check the sidebar enforces.
const landingPage = (u: AuthUser | null): PageId => {
  const linked = pageFromHash(typeof window === 'undefined' ? '' : window.location.hash);
  const pages = u?.permissions?.pages;
  if (linked && (!pages || pages.includes(linked))) return linked;
  return firstPage(u);
};

const AppContext = createContext<AppContextValue | null>(null);

export const AppProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [serverUnreachable, setServerUnreachable] = useState(false);
  const [bootNonce, setBootNonce] = useState(0);
  // Arabic-first product: a brand-new browser starts in Arabic; the toggle persists per browser.
  const [lang, setLangState] = useState<Lang>(() => (localStorage.getItem('pharmacore_lang') === 'en' ? 'en' : 'ar'));
  // Light-first default for visual baseline compatibility; persists per browser.
  const [theme, setThemeState] = useState<ThemeMode>(() => (localStorage.getItem('pharmacore_theme') === 'dark' ? 'dark' : 'light'));
  const [accent, setAccentState] = useState<AccentPalette>(() => {
    const saved = localStorage.getItem('pharmacore_accent');
    return saved === 'emerald' || saved === 'sapphire' ? saved : 'teal';
  });
  // Deep links: the page lives in the URL hash, so a refresh (or a desktop reload) keeps the screen
  // the person was on instead of dropping them back on the dashboard.
  const [page, setPageState] = useState<PageId>(() =>
    (typeof window === 'undefined' ? null : pageFromHash(window.location.hash)) ?? 'dashboard'
  );
  const [branches, setBranches] = useState<BranchItem[]>([]);
  const [selectedBranchId, setSelectedBranchId] = useState<number | null>(null);
  const [unreadNotifications, setUnreadNotifications] = useState(0);
  const [toasts, setToasts] = useState<Toast[]>([]);
  // While a dialog is open the toast is shown inside it: readable at full strength, clear of its action row.
  const dialogBox = useDialogBox(toasts.length > 0);
  const [posQuickBarcode, setPosQuickBarcode] = useState<string | null>(null);

  // One dismiss timer per message, so a repeat can restart the toast's life instead of leaving it on the first
  // attempt's clock (#1852).
  const toastTimers = useRef<Map<string, ReturnType<typeof setTimeout>>>(new Map());
  useEffect(() => () => { toastTimers.current.forEach((t) => clearTimeout(t)); }, []);

  const notify = useCallback((message: string, type: 'success' | 'error' | 'info' = 'success', ttl = 3800) => {
    const id = Date.now() + Math.random();
    // One refusal is one toast (#1852): a validator that runs twice for the same event - a state updater React
    // invokes more than once, a field and the cart both rejecting the same value - used to stack the same sentence
    // twice, doubling the area the stack covers and reading as two separate problems. The same message already on
    // screen is the same problem still being reported, so it is not added again.
    setToasts((prev) => (prev.some((t) => t.message === message) ? prev : [...prev, { id, message, type }]));
    // ...but its life starts from the last attempt (#1852): a cashier scanning the same wrong strip again must not
    // watch the sentence vanish while they are still trying, which is what a timer still bound to the first attempt
    // did (measured: gone 3194ms after the repeat).
    const timers = toastTimers.current;
    const pending = timers.get(message);
    if (pending) clearTimeout(pending);
    timers.set(message, setTimeout(() => {
      timers.delete(message);
      setToasts((prev) => prev.filter((x) => x.message !== message));
    }, ttl));
  }, []);

  const setLang = useCallback((next: Lang) => {
    setLangState(next);
    localStorage.setItem('pharmacore_lang', next);
  }, []);

  const toggleLang = useCallback(() => {
    setLang(lang === 'en' ? 'ar' : 'en');
  }, [lang, setLang]);

  useEffect(() => {
    document.documentElement.lang = lang;
    document.documentElement.dir = lang === 'ar' ? 'rtl' : 'ltr';
  }, [lang]);

  const setTheme = useCallback((next: ThemeMode) => {
    setThemeState(next);
    localStorage.setItem('pharmacore_theme', next);
  }, []);

  const toggleTheme = useCallback(() => {
    setThemeState((prev) => {
      const next: ThemeMode = prev === 'dark' ? 'light' : 'dark';
      localStorage.setItem('pharmacore_theme', next);
      return next;
    });
  }, []);

  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark');
    document.documentElement.style.colorScheme = theme;
  }, [theme]);

  const setAccent = useCallback((next: AccentPalette) => {
    setAccentState(next);
    localStorage.setItem('pharmacore_accent', next);
  }, []);

  useEffect(() => {
    if (accent === 'teal') {
      document.documentElement.removeAttribute('data-accent');
    } else {
      document.documentElement.setAttribute('data-accent', accent);
    }
  }, [accent]);

  const setPage = useCallback((next: PageId) => {
    setPageState(next);
    writePageHash(next);
  }, []);

  // Back/forward and a hand-edited hash change the page without going through setPage.
  const userForHash = React.useRef<AuthUser | null>(null);
  userForHash.current = user;
  useEffect(() => {
    const onHashChange = () => {
      const linked = pageFromHash(window.location.hash);
      if (!linked) return;
      const pages = userForHash.current?.permissions?.pages;
      // A link to a page this person may not open leaves them where they are rather than blanking the screen.
      if (pages && !pages.includes(linked)) return;
      setPageState(linked);
    };
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, []);

  const refreshGlobal = useCallback(async () => {
    if (!getStoredToken()) return;
    try {
      const [brList, notifs] = await Promise.all([
        apiRequest<BranchItem[]>('/api/branches'),
        apiRequest<any[]>('/api/notifications?unread_only=true'),
      ]);
      setBranches(brList);
      setUnreadNotifications(notifs.length);
    } catch {
      // ignore background refresh errors
    }
  }, []);

  useEffect(() => {
    const init = async () => {
      const token = getStoredToken();
      if (!token) {
        setAuthLoading(false);
        return;
      }
      try {
        const me = await apiRequest<AuthUser>('/api/auth/me');
        setUser(me);
        setServerUnreachable(false);
        const landing = landingPage(me);
        setPageState(landing);
        writePageHash(landing, 'replace');
        await refreshGlobal();
      } catch (err: any) {
        // "Your session ended" and "the server is not there" are different events. Only the first signs the person
        // out; a network drop keeps the session and says so, because signing a cashier out mid-shift for a lost
        // connection reads as "you were removed from the system" and leaves them nothing to do but guess.
        if (err?.status === 401 || err?.status === 403) {
          setStoredToken(null);
          setUser(null);
        } else {
          setServerUnreachable(true);
        }
      } finally {
        setAuthLoading(false);
      }
    };
    init();

    const onUnauthorized = () => {
      setUser((prev) => {
        stashDrafts(prev?.id);
        return null;
      });
    };
    // Another tab switched the person on this shared device: show who is really logged in now.
    const onMismatch = async () => {
      try {
        const me = await apiRequest<AuthUser>('/api/auth/me');
        setActiveUserId(me.id);
        setUser(me);
        const landing = landingPage(me);
        setPageState(landing);
        writePageHash(landing, 'replace');
        notify(translate(localStorage.getItem('pharmacore_lang') === 'en' ? 'en' : 'ar', 'user_changed_notice'), 'error');
      } catch {
        setUser(null);
      }
    };
    window.addEventListener('pharmacore:unauthorized', onUnauthorized);
    window.addEventListener('pharmacore:user-mismatch', onMismatch);
    return () => {
      window.removeEventListener('pharmacore:unauthorized', onUnauthorized);
      window.removeEventListener('pharmacore:user-mismatch', onMismatch);
    };
  }, [refreshGlobal, notify, bootNonce]);

  useEffect(() => {
    setActiveUserId(user ? user.id : null);
  }, [user]);

  // Keep the bell badge and branch figures fresh: poll once a minute while the tab is visible, and
  // refetch the moment the tab gets focus or becomes visible again (a cashier leaves the tab open all day).
  const signedIn = !!user;
  useEffect(() => {
    if (!signedIn) return;
    const tick = () => { if (!document.hidden) refreshGlobal(); };
    const onVisible = () => { if (!document.hidden) refreshGlobal(); };
    const id = window.setInterval(tick, 60_000);
    window.addEventListener('focus', onVisible);
    document.addEventListener('visibilitychange', onVisible);
    // signed out in another tab: this tab must not keep showing a session that is gone
    const onStorage = (e: StorageEvent) => {
      if (e.key === 'pharmacore_token' && !e.newValue) window.dispatchEvent(new Event('pharmacore:unauthorized'));
    };
    window.addEventListener('storage', onStorage);
    return () => {
      window.clearInterval(id);
      window.removeEventListener('focus', onVisible);
      document.removeEventListener('visibilitychange', onVisible);
      window.removeEventListener('storage', onStorage);
    };
  }, [signedIn, refreshGlobal]);

  const loginSuccess = useCallback(
    (token: string, u: AuthUser) => {
      setStoredToken(token);
      restoreDrafts(u.id);
      setUser(u);
      const landing = landingPage(u);
      setPageState(landing);
      writePageHash(landing, 'replace');
      setSelectedBranchId(null);
      clearEtags();
      refreshGlobal();
    },
    [refreshGlobal]
  );

  const userRef = React.useRef<AuthUser | null>(null);
  userRef.current = user;

  const switchUser = useCallback(
    async (userId: number, cred: { pin?: string; password?: string }) => {
      const res = await apiRequest<{ access_token: string; user: AuthUser }>('/api/auth/switch', {
        method: 'POST',
        body: JSON.stringify({ user_id: userId, ...cred }),
      });
      stashDrafts(userRef.current?.id);
      setStoredToken(res.access_token);
      restoreDrafts(res.user.id);
      setUser(res.user);
      const landing = landingPage(res.user);
      setPageState(landing);
      writePageHash(landing, 'replace');
      setSelectedBranchId(null);
      clearEtags();
      refreshGlobal();
    },
    [refreshGlobal]
  );

  const logout = useCallback(() => {
    stashDrafts(userRef.current?.id);
    // Tell the server so the work session (and the counted hours) ends now, not at the idle sweep.
    const token = getStoredToken();
    if (token) {
      fetch('/api/auth/logout', { method: 'POST', headers: { Authorization: `Bearer ${token}` }, keepalive: true }).catch(() => {});
    }
    setStoredToken(null);
    setUser(null);
    setPageState('dashboard');
    clearPageHash();
    setSelectedBranchId(null);
    clearEtags();
  }, []);

  const t = useCallback((k: string) => translate(lang, k), [lang]);
  const pick = useCallback((en?: string | null, ar?: string | null) => pickLang(lang, en, ar), [lang]);
  const money = useCallback((val?: number | null) => formatEGP(val, lang), [lang]);

  // Memoized: a fresh value object per provider render would re-render every useApp() consumer
  // (e.g. all POS cart rows) on unrelated state changes like toasts. Consumers now only re-render
  // when one of these values actually changes.
  const value = useMemo(
    () => ({
      user, authLoading, serverUnreachable, retryBoot: () => { setAuthLoading(true); setServerUnreachable(false); setBootNonce((n) => n + 1); },
      lang, setLang, toggleLang, theme, setTheme, toggleTheme, accent, setAccent,
      t, pick, money, page, setPage, branches, selectedBranchId, setSelectedBranchId,
      unreadNotifications, refreshGlobal, loginSuccess, logout, switchUser, notify,
      posQuickBarcode, setPosQuickBarcode,
    }),
    [
      user, authLoading, serverUnreachable, lang, setLang, toggleLang, theme, setTheme, toggleTheme, accent, setAccent,
      t, pick, money, page, setPage, branches, selectedBranchId, setSelectedBranchId,
      unreadNotifications, refreshGlobal, loginSuccess, logout, switchUser, notify,
      posQuickBarcode, setPosQuickBarcode,
    ]
  );

  const toastItems = toasts.map((toast) => (
    <div
      key={toast.id}
      role={toast.type === 'error' ? 'alert' : undefined}
      className={`px-4 py-3 rounded-xl shadow-lg text-sm font-medium text-white transition-all ${
        toast.type === 'error' ? 'bg-rose-600' : toast.type === 'info' ? 'bg-slate-800' : 'bg-teal-700'
      }`}
    >
      {toast.message}
    </div>
  ));

  return (
    <AppContext.Provider
      value={value}
    >
      {children}
      {/* Global Toast Stack: inside the open dialog when there is one, otherwise in the corner. A toast has to be
          readable at the moment it lands, and a dialog's action row has to stay reachable. */}
      {dialogBox ? (
        <div
          role="status"
          aria-live="polite"
          data-toast-layer="dialog"
          className={`fixed ${DIALOG_TOAST_LAYER} flex flex-col gap-2`}
          style={{ ...dialogToastPlacement(dialogBox), transform: 'translateX(-50%)' }}
        >
          {toastItems}
        </div>
      ) : (
        <div
          role="status"
          aria-live="polite"
          data-toast-layer="corner"
          className={`fixed end-4 ${TOAST_LAYER} flex flex-col gap-2 max-w-sm`}
          /* Clear of the till's tender bar, whose height it publishes as --tender-bar-h (#1851): the change due is the
             figure the cashier reads while taking money, and a toast must never sit on it. Outside the till the
             variable is unset and the stack keeps its usual corner. */
          style={{ bottom: 'calc(var(--tender-bar-h, 0px) + 1rem)' }}
        >
          {toastItems}
        </div>
      )}
    </AppContext.Provider>
  );
};

export function useApp() {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error('useApp must be used inside AppProvider');
  return ctx;
}

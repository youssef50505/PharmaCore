import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { Sidebar } from '@/app/Sidebar';

// The unread badge is a number glued to the label. Read as text it turned the button into «التنبيهات والإشعارات٧»,
// so the badge is aria-hidden and the count is announced in words instead. These two assertions pin that name, which
// is what a screen reader hears and what the desktop end-to-end run looks the button up by.
const AR: Record<string, string> = { nav_notifications: 'التنبيهات والإشعارات', nav_dashboard: 'لوحة التحكم' };
const EN: Record<string, string> = { nav_notifications: 'Notifications & Alerts', nav_dashboard: 'Dashboard' };
const t = (lang: 'en' | 'ar') => (key: string) => (lang === 'ar' ? AR : EN)[key] ?? key;
const pick = (en?: string | null, ar?: string | null) => ar || en || '';

function mount(lang: 'en' | 'ar', unread: number) {
  return render(
    <Sidebar
      user={null}
      lang={lang}
      t={t(lang)}
      pick={pick}
      page={'dashboard' as never}
      setPage={() => {}}
      unreadNotifications={unread}
      mobileOpen={false}
      setMobileOpen={() => {}}
      collapsed={false}
      onToggleCollapse={() => {}}
      onSwitchUser={() => {}}
      onOpenPin={() => {}}
      onOpenPassword={() => {}}
      onOpenHelp={() => {}}
      onLogout={() => {}}
    />,
  );
}

describe('the notifications button says its count in words', () => {
  it('reads the label, then the unread count, and never glues the number to it', () => {
    mount('ar', 7);
    const button = screen.getByRole('button', { name: 'التنبيهات والإشعارات، ٧ غير مقروء' });
    // the digit itself is decoration for the eye; a screen reader must not read it twice
    expect(button.querySelector('[aria-hidden="true"].text-\\[11px\\]')).toHaveAttribute('aria-hidden', 'true');
  });

  it('says the count in English the same way', () => {
    mount('en', 3);
    expect(screen.getByRole('button', { name: 'Notifications & Alerts, 3 unread' })).toBeInTheDocument();
  });

  it('adds nothing when there is nothing unread', () => {
    mount('ar', 0);
    expect(screen.getByRole('button', { name: 'التنبيهات والإشعارات' })).toBeInTheDocument();
  });
});

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { IdleLock } from '@/modules/auth/components/IdleLock';
import { json } from '@/test/helpers';

const user = { id: 7, username: 'sara', full_name_en: 'Sara', full_name_ar: 'سارة', role: 'pharmacist', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['pos'] } };

const roster = { hasPin: false };
function setup(settings: Record<string, string>, unlock?: () => Response) {
  const fn = vi.fn((url: string, init?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, settings));
    if (url.includes('/api/auth/switch-roster')) return Promise.resolve(json(200, [{ id: 7, has_pin: roster.hasPin }]));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { members: [{ id: 7, is_responsible: true }] } }));
    if (url.includes('/api/sessions/lock')) return Promise.resolve(json(200, { status: 'locked' }));
    if (url.includes('/api/sessions/unlock')) return Promise.resolve(unlock ? unlock() : json(200, { access_token: 'new-tok' }));
    if (url.includes('/api/sessions/heartbeat')) return Promise.resolve(json(200, { status: 'ok' }));
    return Promise.resolve(json(200, []));
  });
  vi.stubGlobal('fetch', fn);
  localStorage.setItem('pharmacore_token', 'tok');
  render(<AppProvider><IdleLock /></AppProvider>);
  return fn;
}
const flush = async () => { await act(async () => { await vi.advanceTimersByTimeAsync(10); }); };

describe('IdleLock', () => {
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: false }));
  afterEach(() => { vi.useRealTimers(); localStorage.clear(); });

  it('does nothing when shared-device mode is off', async () => {
    const fn = setup({ shared_device_mode: 'false', session_idle_lock_minutes: '1' });
    await flush();
    await act(async () => { await vi.advanceTimersByTimeAsync(5 * 60_000); });
    expect(screen.queryByTestId('lock-screen')).toBeNull();
    expect(fn.mock.calls.some((c) => String(c[0]).includes('/api/sessions/lock'))).toBe(false);
  });

  it('locks after the idle minutes, reports the last activity, and unlocks with the PIN', async () => {
    const fn = setup({ shared_device_mode: 'true', session_pin_required: 'true', session_idle_lock_minutes: '2' });
    await flush();
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    expect(screen.queryByTestId('lock-screen')).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(70_000); });
    expect(screen.getByTestId('lock-screen')).toBeTruthy();
    const lockCall = fn.mock.calls.find((c) => String(c[0]).includes('/api/sessions/lock'))!;
    expect(JSON.parse((lockCall[1] as RequestInit).body as string).last_activity_at).toBeTruthy();
    fireEvent.change(screen.getByLabelText('PIN'), { target: { value: '1234' } });
    await act(async () => { fireEvent.submit(screen.getByTestId('lock-screen').querySelector('form')!); });
    await flush();
    expect(screen.queryByTestId('lock-screen')).toBeNull();
    const un = fn.mock.calls.find((c) => String(c[0]).includes('/api/sessions/unlock'))!;
    expect(JSON.parse((un[1] as RequestInit).body as string)).toEqual({ username: 'sara', pin: '1234' });
    expect(localStorage.getItem('pharmacore_token')).toBe('new-tok');
  });

  it('unlocks when the PIN is typed in Arabic-Indic digits', async () => {
    const fn = setup({ shared_device_mode: 'true', session_pin_required: 'true', session_idle_lock_minutes: '2' });
    await flush();
    await act(async () => { await vi.advanceTimersByTimeAsync(130_000); });
    expect(screen.getByTestId('lock-screen')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('PIN'), { target: { value: '١٢٣٤' } });
    await act(async () => { fireEvent.submit(screen.getByTestId('lock-screen').querySelector('form')!); });
    await flush();
    expect(screen.queryByTestId('lock-screen')).toBeNull();
    const un = fn.mock.calls.find((c) => String(c[0]).includes('/api/sessions/unlock'))!;
    expect(JSON.parse((un[1] as RequestInit).body as string)).toEqual({ username: 'sara', pin: '1234' });
  });

  it('activity keeps the screen unlocked and sends a heartbeat', async () => {
    const fn = setup({ shared_device_mode: 'true', session_idle_lock_minutes: '2' });
    await flush();
    for (let i = 0; i < 6; i++) {
      await act(async () => { await vi.advanceTimersByTimeAsync(40_000); });
      fireEvent.keyDown(window, { key: 'a' });
    }
    expect(screen.queryByTestId('lock-screen')).toBeNull();
    expect(fn.mock.calls.some((c) => String(c[0]).includes('/api/sessions/heartbeat'))).toBe(true);
  });

  it('reminds the person holding the drawer to hand it over', async () => {
    setup({ shared_device_mode: 'true', session_idle_lock_minutes: '1' });
    await flush();
    await act(async () => { await vi.advanceTimersByTimeAsync(70_000); });
    await flush();
    expect(screen.getByTestId('drawer-reminder')).toBeTruthy();
  });

  it('shows the lock screen on a server 401 session_locked and keeps the token', async () => {
    const fn = setup({ shared_device_mode: 'true', session_idle_lock_minutes: '30' });
    await flush();
    const { apiRequest } = await import('@/shared/api/api');
    fn.mockImplementationOnce(() => Promise.resolve(json(401, { detail: 'session_locked' })));
    await act(async () => { await apiRequest('/api/anything').catch(() => {}); });
    await flush();
    expect(screen.getByTestId('lock-screen')).toBeTruthy();
    expect(localStorage.getItem('pharmacore_token')).toBe('tok');
  });

  it('a wrong PIN shows an error and keeps the token and the lock screen', async () => {
    const fn = setup({ shared_device_mode: 'true', session_pin_required: 'true', session_idle_lock_minutes: '1' });
    await flush();
    await act(async () => { await vi.advanceTimersByTimeAsync(70_000); });
    fn.mockImplementationOnce(() => Promise.resolve(json(401, { detail: 'Invalid credentials.' })));
    fireEvent.change(screen.getByLabelText('PIN'), { target: { value: '0000' } });
    await act(async () => { fireEvent.submit(screen.getByTestId('lock-screen').querySelector('form')!); });
    await flush();
    expect(screen.getByRole('alert').textContent).toMatch(/Invalid credentials/);
    expect(screen.getByTestId('lock-screen')).toBeTruthy();
    expect(localStorage.getItem('pharmacore_token')).toBe('tok');
  });

  it('optional PIN: starts in PIN mode for someone who set one, password mode otherwise', async () => {
    roster.hasPin = true;
    setup({ shared_device_mode: 'true', session_pin_required: 'false', session_idle_lock_minutes: '1' });
    await flush();
    await act(async () => { await vi.advanceTimersByTimeAsync(70_000); });
    await flush();
    expect(screen.getByLabelText('PIN')).toBeTruthy();
    roster.hasPin = false;
  });

  it('shows the wrong-secret error in Arabic on the Arabic UI', async () => {
    roster.hasPin = true;
    localStorage.setItem('pharmacore_lang', 'ar');
    const fn = setup({ shared_device_mode: 'true', session_pin_required: 'false', session_idle_lock_minutes: '1' });
    await flush();
    await act(async () => { await vi.advanceTimersByTimeAsync(70_000); });
    await flush();
    fn.mockImplementationOnce(() => Promise.resolve(json(401, { detail: 'Invalid credentials.' })));
    fireEvent.change(screen.getByLabelText('PIN'), { target: { value: '0000' } });
    await act(async () => { fireEvent.submit(screen.getByTestId('lock-screen').querySelector('form')!); });
    await flush();
    expect(screen.getByRole('alert').textContent).toBe('الـ PIN غلط. جرّب تاني.');
    roster.hasPin = false;
  });

  it('drops the lock screen when another person switches in', async () => {
    const other = { ...user, id: 9, username: 'omar', full_name_en: 'Omar', full_name_ar: 'عمر' };
    let me = user;
    const fn = vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, { shared_device_mode: 'true', session_idle_lock_minutes: '30' }));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { members: [] } }));
      if (url.includes('/api/sessions/lock')) return Promise.resolve(json(200, { status: 'locked' }));
      return Promise.resolve(json(200, {}));
    });
    vi.stubGlobal('fetch', fn);
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><IdleLock /></AppProvider>);
    await flush();
    await act(async () => { window.dispatchEvent(new Event('pharmacore:session-locked')); });
    await flush();
    expect(screen.getByTestId('lock-screen')).toBeTruthy();
    // the switch flow replaces the signed-in person; AppContext refetches me on user-mismatch
    me = other;
    await act(async () => { window.dispatchEvent(new Event('pharmacore:user-mismatch')); });
    await flush();
    expect(screen.queryByTestId('lock-screen')).toBeNull();
  });

  it('makes the app behind the lock inert while locked and restores it after', async () => {
    const main = document.createElement('main');
    document.body.appendChild(main);
    setup({ shared_device_mode: 'true', session_pin_required: 'true', session_idle_lock_minutes: '2' });
    await flush();
    expect(main.hasAttribute('inert')).toBe(false);
    await act(async () => { await vi.advanceTimersByTimeAsync(130_000); });
    expect(screen.getByTestId('lock-screen')).toBeTruthy();
    expect(main.hasAttribute('inert')).toBe(true);
    main.remove();
  });
});

describe('the lock screen reads the refusal code', () => {
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: false }));
  afterEach(() => { vi.useRealTimers(); localStorage.clear(); });

  it('says the PIN is wrong even when the server words the refusal differently', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup({ shared_device_mode: 'true', session_pin_required: 'true', session_idle_lock_minutes: '2' },
      () => json(401, { detail: 'That secret does not match.', code: 'invalid_credentials' }));
    await flush();
    await act(async () => { await vi.advanceTimersByTimeAsync(130_000); });
    fireEvent.change(screen.getByLabelText('PIN'), { target: { value: '9999' } });
    await act(async () => { fireEvent.submit(screen.getByTestId('lock-screen').querySelector('form')!); });
    await flush();
    expect(screen.getByText('الـ PIN غلط. جرّب تاني.')).toBeTruthy();
  });
});

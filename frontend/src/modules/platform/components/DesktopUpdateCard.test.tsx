import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { DesktopUpdateCard } from './DesktopUpdateCard';
import type { DesktopUpdateState } from '@/shared/lib/desktop';

function renderCard(state: DesktopUpdateState, overrides: Partial<React.ComponentProps<typeof DesktopUpdateCard>> = {}) {
  const props = {
    state,
    lang: 'en' as const,
    busy: false,
    canInstall: true,
    onCheck: vi.fn(),
    onDownload: vi.fn(),
    onInstall: vi.fn(),
    ...overrides,
  };
  render(<DesktopUpdateCard {...props} />);
  return props;
}

describe('DesktopUpdateCard', () => {
  it('offers the download once an update is available, with the release notes', async () => {
    const user = userEvent.setup();
    const props = renderCard({
      state: 'available',
      currentVersion: '2.0.0',
      version: '2.1.0',
      notes: 'إصلاحات الطابعة\nPrinter fixes',
    });
    expect(screen.getByTestId('desktop-update-result')).toHaveTextContent('Update v2.1.0 available');
    expect(screen.getByText(/Printer fixes/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Download update/i }));
    expect(props.onDownload).toHaveBeenCalledTimes(1);
  });

  it('shows download progress and promises nothing restarts by itself', () => {
    renderCard({ state: 'downloading', currentVersion: '2.0.0', version: '2.1.0', percent: 42 });
    const bar = screen.getByRole('progressbar');
    expect(bar).toHaveAttribute('aria-valuenow', '42');
    expect(bar.firstElementChild).toHaveStyle({ width: '42%' });
    expect(screen.getByText(/Nothing restarts until you choose to/i)).toBeInTheDocument();
  });

  it('restarts only when the user asks, after the download finished', async () => {
    const user = userEvent.setup();
    const props = renderCard({ state: 'downloaded', currentVersion: '2.0.0', version: '2.1.0', percent: 100 });
    await user.click(screen.getByRole('button', { name: /Restart and update/i }));
    expect(props.onInstall).toHaveBeenCalledTimes(1);
    expect(props.onDownload).not.toHaveBeenCalled();
  });

  it('does not offer a restart while the download is still running', () => {
    renderCard({ state: 'downloading', currentVersion: '2.0.0', version: '2.1.0', percent: 10 });
    expect(screen.queryByRole('button', { name: /Restart and update/i })).not.toBeInTheDocument();
  });

  it('shows the error with a retry', async () => {
    const user = userEvent.setup();
    const props = renderCard({ state: 'error', currentVersion: '2.0.0', error: 'offline' });
    expect(screen.getByText('offline')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Try again/i }));
    expect(props.onCheck).toHaveBeenCalledTimes(1);
  });

  it('shows a friendly localized line for a known error code and keeps the raw detail', () => {
    renderCard({ state: 'error', currentVersion: '2.0.0', errorCode: 'offline', error: 'net::ERR_INTERNET_DISCONNECTED' });
    expect(screen.getByText(/No internet connection/i)).toBeInTheDocument();
    expect(screen.getByText('net::ERR_INTERNET_DISCONNECTED')).toBeInTheDocument();
  });

  it('localizes the friendly line in Arabic', () => {
    renderCard({ state: 'error', currentVersion: '2.0.0', errorCode: 'feed', error: '404' }, { lang: 'ar' });
    expect(screen.getByText(/تعذر الوصول إلى خادم التحديثات/)).toBeInTheDocument();
  });

  it('falls back to a generic line when the code is unknown', () => {
    renderCard({ state: 'error', currentVersion: '2.0.0', error: 'weird' });
    expect(screen.getByText(/The update check failed/i)).toBeInTheDocument();
  });

  it('says the app is current and offers another check', async () => {
    const user = userEvent.setup();
    const props = renderCard({ state: 'none', currentVersion: '2.0.0' });
    expect(screen.getByTestId('desktop-update-result')).toHaveTextContent('You are on the latest version (v2.0.0)');
    await user.click(screen.getByRole('button', { name: /Check again/i }));
    expect(props.onCheck).toHaveBeenCalledTimes(1);
  });

  it('falls back to the release page on a build that cannot install in place', () => {
    renderCard(
      { state: 'available', currentVersion: '2.0.0', version: '2.1.0' },
      { canInstall: false, releaseUrl: 'https://example.test/releases/v2.1.0' },
    );
    expect(screen.queryByRole('button', { name: /Download update/i })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Open Release Page/i })).toHaveAttribute('href', 'https://example.test/releases/v2.1.0');
  });

  it('is written in Arabic when the app is', () => {
    renderCard({ state: 'downloaded', currentVersion: '2.0.0', version: '2.1.0' }, { lang: 'ar' });
    expect(screen.getByRole('button', { name: /إعادة التشغيل والتحديث/ })).toBeInTheDocument();
  });
});

import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { VersionMismatchBanner } from '@/modules/pos/components/VersionMismatchBanner';

// The sentence belongs to the shell (desktop/src/server/versionGate.ts). The banner shows it verbatim, so there is
// one wording on the counter and in the log, and this test pins that: whatever `detail` says is what the cashier
// reads - the screen does not rebuild the sentence from the two numbers.
const SHELL_SENTENCE = 'السيرفر على إصدار 2.1.0 والبرنامج على إصدار 2.0.10. حدّث البرنامج أو كلّم مسؤول النظام.';

function mockState(body: unknown, ok = true) {
  const fetchMock = vi.fn(async () => ({ ok, json: async () => body }) as unknown as Response);
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

describe('VersionMismatchBanner', () => {
  it('shows the shell sentence verbatim when the builds are incompatible', async () => {
    mockState({ state: 'version_mismatch', serverVersion: '2.1.0', clientVersion: '2.0.10', detail: SHELL_SENTENCE });
    render(<VersionMismatchBanner />);
    expect(await screen.findByTestId('pos-version-banner')).toHaveTextContent(SHELL_SENTENCE);
  });

  it('says nothing while the server is online', async () => {
    mockState({ state: 'online', serverVersion: '2.0.10', clientVersion: '2.0.10', detail: 'ok' });
    render(<VersionMismatchBanner />);
    await waitFor(() => expect(screen.queryByTestId('pos-version-banner')).toBeNull());
  });

  // The two allowed-but-different states. A test that only proved "selling continues" would leave the line
  // unguarded: the point of these two is that the cashier can SEE the pair of numbers while nothing is blocked.
  it('a patch gap keeps selling and shows the quiet line naming both sides', async () => {
    mockState({
      state: 'version_note',
      serverVersion: '2.0.10',
      clientVersion: '2.0.11',
      detail: 'different patch: server 2.0.10, client 2.0.11; selling allowed',
      noteAr: 'السيرفر 2.0.10، والتيرمنال 2.0.11 — البيع شغال، الفرق في رقم الـpatch.',
      noteEn: 'Server 2.0.10, terminal 2.0.11. Selling is allowed; only the patch number differs.',
    });
    render(<VersionMismatchBanner />);
    const line = await screen.findByTestId('pos-version-banner');
    expect(line).toHaveAttribute('data-kind', 'version_note');
    expect(line).toHaveTextContent('السيرفر 2.0.10');
    expect(line).toHaveTextContent('التيرمنال 2.0.11');
    // Arabic first, English under it in the smaller type, so the Arabic reader is not handed an English block
    const en = line.querySelector('[dir="ltr"]');
    expect(en).not.toBeNull();
    expect(en).toHaveTextContent('Server 2.0.10, terminal 2.0.11');
    expect(en).toHaveClass('text-[10px]');
    const ar = line.querySelector('.text-xs');
    expect(ar?.compareDocumentPosition(en!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('a server that declares no version keeps selling and says so on the counter', async () => {
    mockState({
      state: 'version_note',
      serverVersion: null,
      clientVersion: '2.0.11',
      detail: 'server declares no version (client 2.0.11); selling allowed',
      noteAr: 'السيرفر مش معلن إصداره، والتيرمنال 2.0.11 — البيع شغال.',
      noteEn: 'The server declares no version; this terminal is 2.0.11. Selling is allowed.',
    });
    render(<VersionMismatchBanner />);
    const line = await screen.findByTestId('pos-version-banner');
    expect(line).toHaveAttribute('data-kind', 'version_note');
    expect(line).toHaveTextContent('مش معلن إصداره');
    expect(line).toHaveTextContent('2.0.11');
  });

  it('the refusal block and the quiet line are different states, never the same thing', async () => {
    mockState({ state: 'version_mismatch', serverVersion: '2.1.0', clientVersion: '2.0.10', detail: SHELL_SENTENCE });
    render(<VersionMismatchBanner />);
    expect(await screen.findByTestId('pos-version-banner')).toHaveAttribute('data-kind', 'version_mismatch');
  });

  it('says nothing when the snapshot has no sentence, instead of inventing one', async () => {
    mockState({ state: 'version_mismatch', serverVersion: '2.1.0', clientVersion: '2.0.10', detail: '   ' });
    render(<VersionMismatchBanner />);
    await waitFor(() => expect(screen.queryByTestId('pos-version-banner')).toBeNull());
  });

  it('stays silent in a browser, where the shell endpoint does not exist', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new Error('no shell'); }));
    render(<VersionMismatchBanner />);
    await waitFor(() => expect(screen.queryByTestId('pos-version-banner')).toBeNull());
  });
});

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

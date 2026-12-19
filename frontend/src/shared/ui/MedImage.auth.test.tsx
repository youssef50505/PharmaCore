import { act, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MedImage, medImageRetryDelays, resetMedImageCacheForTests } from './MedImage';
import { setStoredToken } from '@/shared/api/api';

// The medicine picture lives behind the bearer token (GET /api/medicines/{id}/image), so the screen
// fetches the bytes and shows an object URL. These tests pin the three things that make that safe and
// bearable on a slow pharmacy LAN: the token is sent, the same picture is fetched once however many
// rows show it, and a picture that failed because the session ended comes back when the token does.
const PICTURE = '/api/medicines/7/image?v=1700000000';

function servedImage() {
  return { ok: true, status: 200, blob: async () => new Blob(['jpeg-bytes'], { type: 'image/jpeg' }) };
}

function refused(status: number) {
  return { ok: false, status, blob: async () => new Blob([]) };
}

let objectUrls = 0;

beforeEach(() => {
  resetMedImageCacheForTests();
  objectUrls = 0;
  localStorage.clear();
  localStorage.setItem('pharmacore_token', 'tok-first');
  (URL as any).createObjectURL = vi.fn(() => `blob:picture-${++objectUrls}`);
  (URL as any).revokeObjectURL = vi.fn();
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('MedImage with a server picture', () => {
  it('fetches with the bearer token and shows the object URL', async () => {
    const fetchMock = vi.fn().mockResolvedValue(servedImage());
    vi.stubGlobal('fetch', fetchMock);

    const { container } = render(<MedImage src={PICTURE} name="Panadol" />);

    await waitFor(() => expect(container.querySelector('img')).not.toBeNull());
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [calledUrl, init] = fetchMock.mock.calls[0];
    expect(calledUrl).toBe(PICTURE);
    expect((init as any).headers.Authorization).toBe('Bearer tok-first');
    expect(container.querySelector('img')!.getAttribute('src')).toBe('blob:picture-1');
  });

  it('fetches one picture once for every row that shows it', async () => {
    const fetchMock = vi.fn().mockResolvedValue(servedImage());
    vi.stubGlobal('fetch', fetchMock);

    const first = render(<MedImage src={PICTURE} name="Panadol" />);
    const second = render(<MedImage src={PICTURE} name="Panadol" />);
    await waitFor(() => expect(first.container.querySelector('img')).not.toBeNull());
    await waitFor(() => expect(second.container.querySelector('img')).not.toBeNull());

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(first.container.querySelector('img')!.getAttribute('src')).toBe(
      second.container.querySelector('img')!.getAttribute('src')
    );
  });

  it('retries after a 401 and shows the picture once the session answers', async () => {
    medImageRetryDelays.delays = [0];
    const fetchMock = vi.fn().mockResolvedValueOnce(refused(401)).mockResolvedValueOnce(servedImage());
    vi.stubGlobal('fetch', fetchMock);

    const { container } = render(<MedImage src={PICTURE} name="Panadol" />);

    await waitFor(() => expect(container.querySelector('img')).not.toBeNull());
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('shows the placeholder for a medicine with no picture, without retrying', async () => {
    const fetchMock = vi.fn().mockResolvedValue(refused(404));
    vi.stubGlobal('fetch', fetchMock);

    const { container } = render(<MedImage src={PICTURE} name="Panadol" />);

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(container.querySelector('img')).toBeNull());
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('fetches again when the token changes, so a picture that gave up comes back', async () => {
    medImageRetryDelays.delays = []; // no timed retries: the picture gives up at once
    const fetchMock = vi.fn().mockResolvedValueOnce(refused(401)).mockResolvedValueOnce(servedImage());
    vi.stubGlobal('fetch', fetchMock);

    const { container } = render(<MedImage src={PICTURE} name="Panadol" />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(container.querySelector('img')).toBeNull());

    act(() => setStoredToken('tok-second'));

    await waitFor(() => expect(container.querySelector('img')).not.toBeNull());
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect((fetchMock.mock.calls[1][1] as any).headers.Authorization).toBe('Bearer tok-second');
  });

  it('never fetches a data URL or an outside URL', async () => {
    const fetchMock = vi.fn().mockResolvedValue(servedImage());
    vi.stubGlobal('fetch', fetchMock);

    const data = render(<MedImage src="data:image/jpeg;base64,xx" name="Panadol" />);
    const outside = render(<MedImage src="https://cdn.example/p.png" name="Panadol" />);

    await waitFor(() => expect(data.container.querySelector('img')).not.toBeNull());
    await waitFor(() => expect(outside.container.querySelector('img')).not.toBeNull());
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

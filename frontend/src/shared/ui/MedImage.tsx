import React, { useEffect, useState } from 'react';
import { Pill } from 'lucide-react';
import { getStoredToken, TOKEN_CHANGED_EVENT } from '@/shared/api/api';

interface Props {
  src?: string | null;
  name: string;
  size?: number;
  className?: string;
}

// Only sources we expect ever reach the <img>: data URLs from shrinkImage, same-origin
// paths, or plain http(s) URLs. Anything else (a javascript: or data:text/html URL typed
// into a medicine's picture field, say) falls back to the placeholder.
export function safeImageSrc(src: string | null | undefined): string | undefined {
  if (!src) return undefined;
  // A URL never needs a raw HTML meta-character; removing them up front keeps an
  // injected string from ever becoming markup.
  const value = src.trim().replace(/[<>"']/g, '');
  if (!value) return undefined;
  if (value.startsWith('data:image/') || value.startsWith('/')) return value;
  try {
    const url = new URL(value);
    if (url.protocol === 'https:' || url.protocol === 'http:') return value;
  } catch {
    /* not a URL: rejected below */
  }
  return undefined;
}

// A picture the server serves behind the bearer token (/api/medicines/7/image?v=...). The <img> tag
// cannot send that header, so the screen fetches the bytes itself and shows an object URL. Anything
// else - a data URL from shrinkImage, an http(s) URL - still goes straight into <img> untouched.
const SERVER_PICTURE_PREFIX = '/api/';

/** How long to wait before fetching a picture again after a 401/403, in milliseconds, one entry per
 *  try. Exported so a test does not have to wait nine seconds; production keeps these. */
export const medImageRetryDelays = { delays: [1000, 3000, 8000] };

// One blob URL per picture URL. The key includes ?v=<stamp>, so a replaced photo is a different key
// and the old picture can never be shown under the new one. Bounded: a till left open all day scrolls
// through hundreds of boxes, and every blob holds memory until it is revoked.
const PICTURE_CACHE_LIMIT = 300;
const pictureCache = new Map<string, string>();
const inFlight = new Map<string, Promise<number>>();

function isServerPicture(src: string): boolean {
  return src.startsWith(SERVER_PICTURE_PREFIX);
}

function revokeQuietly(url: string) {
  try {
    URL.revokeObjectURL(url);
  } catch {
    /* an environment without object URLs: nothing was created, nothing to revoke */
  }
}

function remember(src: string, url: string) {
  if (pictureCache.size >= PICTURE_CACHE_LIMIT) {
    const oldest = pictureCache.keys().next();
    if (!oldest.done) {
      const evicted = pictureCache.get(oldest.value);
      pictureCache.delete(oldest.value);
      if (evicted) revokeQuietly(evicted);
    }
  }
  pictureCache.set(src, url);
}

/** One fetch per picture URL, however many rows show the same box. Resolves with the HTTP status
 *  (0 when the network or the browser refused); a 200 leaves the object URL in the cache. */
function loadPicture(src: string): Promise<number> {
  const running = inFlight.get(src);
  if (running) return running;
  const token = getStoredToken();
  const job = (async () => {
    try {
      const res = await fetch(src, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        credentials: 'same-origin',
      });
      if (!res.ok) return res.status;
      const blob = await res.blob();
      let url = '';
      try {
        url = URL.createObjectURL(blob);
      } catch {
        url = '';
      }
      if (!url) return 0;
      remember(src, url);
      return 200;
    } catch {
      return 0;
    } finally {
      inFlight.delete(src);
    }
  })();
  inFlight.set(src, job);
  return job;
}

/** Tests only: forget every cached picture and every running fetch. */
export function resetMedImageCacheForTests() {
  for (const url of pictureCache.values()) revokeQuietly(url);
  pictureCache.clear();
  inFlight.clear();
  medImageRetryDelays.delays = [1000, 3000, 8000];
}

// Box picture of a medicine. Shows a clean placeholder when there is no picture or it fails to load.
export const MedImage: React.FC<Props> = ({ src, name, size = 40, className = '' }) => {
  const safeSrc = safeImageSrc(src);
  const fromServer = !!safeSrc && isServerPicture(safeSrc);
  const [objectUrl, setObjectUrl] = useState<string | undefined>(() =>
    fromServer && safeSrc ? pictureCache.get(safeSrc) : undefined
  );
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const initials = (name || '?').trim().slice(0, 2).toUpperCase();

  useEffect(() => {
    if (!safeSrc || !isServerPicture(safeSrc)) {
      setObjectUrl(undefined);
      setFailed(false);
      return;
    }
    const cached = pictureCache.get(safeSrc);
    if (cached) {
      setObjectUrl(cached);
      setFailed(false);
      return;
    }
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    loadPicture(safeSrc).then((status) => {
      if (!live) return;
      if (status === 200) {
        setObjectUrl(pictureCache.get(safeSrc));
        setFailed(false);
        return;
      }
      if (status === 401 || status === 403) {
        // The token ended, or the screen is between two users. Keep trying for a few seconds instead
        // of leaving a broken box: signing in again fires TOKEN_CHANGED_EVENT, which retries at once.
        const delay = medImageRetryDelays.delays[attempt];
        if (delay === undefined) {
          setFailed(true);
          return;
        }
        timer = setTimeout(() => setAttempt((n) => n + 1), delay);
        return;
      }
      setFailed(true); // 404: this medicine simply has no picture
    });
    return () => {
      live = false;
      if (timer) clearTimeout(timer);
    };
  }, [safeSrc, attempt]);

  // A new token means the 401 above may have been an expired session, not a missing picture.
  useEffect(() => {
    const onTokenChange = () => {
      setFailed(false);
      setAttempt((n) => n + 1);
    };
    window.addEventListener(TOKEN_CHANGED_EVENT, onTokenChange);
    return () => window.removeEventListener(TOKEN_CHANGED_EVENT, onTokenChange);
  }, []);

  const shown = fromServer ? objectUrl : safeSrc;
  if (shown && !failed) {
    return (
      <img
        src={shown}
        alt={name}
        loading="lazy"
        onError={() => setFailed(true)}
        style={{ width: size, height: size }}
        className={`rounded-lg object-contain bg-white border border-slate-200 ${className}`}
      />
    );
  }
  return (
    <div
      style={{ width: size, height: size }}
      className={`rounded-lg bg-gradient-to-br from-teal-50 to-slate-100 border border-slate-200 flex flex-col items-center justify-center text-teal-700 shrink-0 ${className}`}
      title={name}
    >
      <Pill style={{ width: size * 0.4, height: size * 0.4 }} />
      {size >= 56 && <span className="text-[10px] font-bold text-slate-400 leading-none mt-0.5">{initials}</span>}
    </div>
  );
};

// Shrinks a photo in the browser to max 320px and returns a small JPEG data URL (under ~100 KB).
export async function shrinkImage(file: File, maxSide = 320): Promise<string> {
  const bitmapUrl = URL.createObjectURL(file);
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const i = new Image();
      i.onload = () => resolve(i);
      i.onerror = () => reject(new Error('Cannot read image'));
      i.src = bitmapUrl;
    });
    const scale = Math.min(1, maxSide / Math.max(img.width, img.height));
    const w = Math.round(img.width * scale);
    const h = Math.round(img.height * scale);
    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext('2d')!;
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, w, h);
    ctx.drawImage(img, 0, 0, w, h);
    let q = 0.85;
    let out = canvas.toDataURL('image/jpeg', q);
    while (out.length > 130000 && q > 0.4) {
      q -= 0.1;
      out = canvas.toDataURL('image/jpeg', q);
    }
    return out;
  } finally {
    URL.revokeObjectURL(bitmapUrl);
  }
}

const API_BASE = '';

export function getStoredToken(): string | null {
  return localStorage.getItem('pharmacore_token');
}

export function setStoredToken(token: string | null) {
  if (token) localStorage.setItem('pharmacore_token', token);
  else localStorage.removeItem('pharmacore_token');
}

// The person this screen shows. Sent on every call so the server can refuse a write when another
// person has switched the shared device from a different tab (stale screen, someone else's token).
let activeUserId: number | null = null;
export function setActiveUserId(id: number | null) {
  activeUserId = id;
}

export async function apiRequest<T = any>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    ...(options.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
    // tell the backend which language to answer errors in (app UI language, not the browser's)
    'Accept-Language': localStorage.getItem('pharmacore_lang') === 'en' ? 'en' : 'ar',
    ...(options.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
    if (activeUserId != null) headers['X-Active-User-Id'] = String(activeUserId);
  }

  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      ...options,
      headers,
    });
  } catch {
    // network down / server unreachable: say it in Arabic, pages toast this message as-is
    throw new Error('مشكلة في الاتصال بالسيرفر. اتأكد من الشبكة وحاول تاني.');
  }

  if (res.status === 401 && token !== getStoredToken()) {
    // the answer belongs to a token that was replaced meanwhile (user switch or unlock): ignore it
  } else if (res.status === 401) {
    let code = '';
    try {
      code = String((await res.clone().json())?.detail || '');
    } catch {
      // not json
    }
    if (path === '/api/sessions/unlock') {
      // a wrong PIN or password on the lock screen must not log the person out
    } else if (code === 'session_locked') {
      // keep the token and the screen state (cart!): the lock screen takes over until the person unlocks
      window.dispatchEvent(new Event('pharmacore:session-locked'));
    } else if (token && getStoredToken() !== token) {
      // a request sent with the previous person's token (in flight during a user switch) must not sign the new person out
    } else {
      setStoredToken(null);
      window.dispatchEvent(new Event('pharmacore:unauthorized'));
    }
  }

  if (res.status === 409) {
    const peek = await res.clone().json().catch(() => null);
    if (peek?.detail === 'active_user_mismatch') window.dispatchEvent(new Event('pharmacore:user-mismatch'));
  }

  if (!res.ok) {
    let msg = '';
    try {
      const data = await res.json();
      if (data?.detail) msg = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail);
    } catch {
      // ignore json parse error
    }
    if (!msg) {
      // Arabic-friendly fallback when the server gave no readable detail
      msg = res.status >= 500
        ? 'حصلت خطأ في السيرفر. حاول تاني.'
        : `فشل الطلب (${res.status}). حاول تاني.`;
    }
    throw new Error(msg);
  }

  // someone started or stopped working (shift open/close/handover, switch, lock, logout): refresh the "who is on" chip now
  if ((options.method || 'GET').toUpperCase() === 'POST' && /^\/api\/(shifts\/(open|\d+\/(close|reopen|handover))|auth\/(switch|logout)|sessions\/(lock|unlock))/.test(path)) {
    window.dispatchEvent(new Event('pharmacore:sessions-changed'));
  }

  const contentType = res.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    return res.json() as Promise<T>;
  }
  return (await res.text()) as unknown as T;
}

export async function apiDownload(path: string, fallbackFilename: string) {
  const token = getStoredToken();
  const headers: Record<string, string> = {};
  if (token) headers['Authorization'] = `Bearer ${token}`;

  const res = await fetch(`${API_BASE}${path}`, { headers });
  if (!res.ok) {
    throw new Error(`Download failed (${res.status})`);
  }
  const blob = await res.blob();
  const disp = res.headers.get('content-disposition') || '';
  const match = disp.match(/filename=([^;]+)/i);
  const filename = match ? match[1].replace(/['"]/g, '').trim() : fallbackFilename;

  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

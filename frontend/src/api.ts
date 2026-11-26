const API_BASE = '';

export function getStoredToken(): string | null {
  return localStorage.getItem('pharmacore_token');
}

export function setStoredToken(token: string | null) {
  if (token) localStorage.setItem('pharmacore_token', token);
  else localStorage.removeItem('pharmacore_token');
}

export async function apiRequest<T = any>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    ...(options.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
    ...(options.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  });

  if (res.status === 401) {
    let code = '';
    try {
      code = String((await res.clone().json())?.detail || '');
    } catch {
      // not json
    }
    if (code === 'session_locked') {
      // keep the token and the screen state (cart!): the lock screen takes over until the person unlocks
      window.dispatchEvent(new Event('pharmacore:session-locked'));
    } else {
      setStoredToken(null);
      window.dispatchEvent(new Event('pharmacore:unauthorized'));
    }
  }

  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data?.detail) msg = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail);
    } catch {
      // ignore json parse error
    }
    throw new Error(msg);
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

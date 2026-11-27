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

// Versions of records as this screen last loaded them (list responses carry an `etag` per row).
// A later PUT/PATCH/DELETE of the same record sends it as If-Match, so the server refuses (412) when
// someone else saved in between instead of silently overwriting their work.
const etags = new Map<string, string>();
export function clearEtags() {
  etags.clear();
}
const ETAG_SOURCES: { list: RegExp; rows: (d: any) => any; item: (id: number | string) => string }[] = [
  { list: /^\/api\/users$/, rows: (d) => d, item: (id) => `/api/users/${id}` },
  { list: /^\/api\/branches$/, rows: (d) => d, item: (id) => `/api/branches/${id}` },
  { list: /^\/api\/medicines$/, rows: (d) => d, item: (id) => `/api/medicines/${id}` },
  { list: /^\/api\/suppliers$/, rows: (d) => d, item: (id) => `/api/suppliers/${id}` },
  { list: /^\/api\/customers$/, rows: (d) => d, item: (id) => `/api/customers/${id}` },
  { list: /^\/api\/finance\/summary$/, rows: (d) => d?.expenses, item: (id) => `/api/finance/expenses/${id}` },
];
function rememberEtags(path: string, data: any) {
  const clean = path.split('?')[0];
  for (const src of ETAG_SOURCES) {
    if (!src.list.test(clean)) continue;
    const rows = src.rows(data);
    if (Array.isArray(rows)) for (const r of rows) if (r && r.id != null && typeof r.etag === 'string') etags.set(src.item(r.id), r.etag);
  }
}

const IDEMPOTENT_PATHS = /^\/api\/(suppliers\/payments|purchases|purchases\/\d+\/receive|advances|advances\/settle|finance\/expenses|shifts\/\d+\/cash-out)$/;

export function newIdempotencyKey(): string {
  const c: any = globalThis.crypto;
  if (c?.randomUUID) return c.randomUUID();
  return `k-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}

export async function apiRequest<T = any>(
  path: string,
  options: RequestInit = {},
  // optional out-parameter: filled with the X-Total-Count header of paginated lists
  meta?: { total?: number }
): Promise<T> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    ...(options.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
    // tell the backend which language to answer errors in (app UI language, not the browser's)
    'Accept-Language': localStorage.getItem('pharmacore_lang') === 'en' ? 'en' : 'ar',
    ...(options.headers as Record<string, string> | undefined),
  };
  const method = (options.method || 'GET').toUpperCase();
  const cleanPath = path.split('?')[0];
  if (['PUT', 'PATCH', 'DELETE'].includes(method) && !Object.keys(headers).some((k) => k.toLowerCase() === 'if-match')) {
    const tag = etags.get(cleanPath);
    if (tag) headers['If-Match'] = tag;
  }
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
    if (activeUserId != null) headers['X-Active-User-Id'] = String(activeUserId);
  }

  // Money-moving writes carry one Idempotency-Key per submit, so if the same request is ever sent again
  // (double click, a retry after a dropped connection) the server replays the first answer instead of
  // recording it twice. Callers that retry must reuse the headers (same key); a caller may also pass its own key.
  if ((options.method || 'GET').toUpperCase() === 'POST' && IDEMPOTENT_PATHS.test(path) && !headers['Idempotency-Key']) {
    headers['Idempotency-Key'] = newIdempotencyKey();
  }

  // A request that never answers must not hang the screen forever: give up after a while.
  // Writes get longer, and the message warns that the write may have gone through.
  const isWrite = (options.method || 'GET').toUpperCase() !== 'GET';
  const timeoutMs = options.body instanceof FormData ? 120_000 : isWrite ? 60_000 : 30_000;
  const ctl = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => { timedOut = true; ctl.abort(); }, timeoutMs);
  const outer = options.signal;
  const onOuterAbort = () => ctl.abort();
  if (outer) {
    if (outer.aborted) ctl.abort();
    else outer.addEventListener('abort', onOuterAbort, { once: true });
  }

  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, { ...options, headers, signal: ctl.signal });
    // Reads are safe to repeat: one quiet retry on a proxy/gateway hiccup. Writes are never retried automatically
    // (the server has no idempotency key, so a retry could record a payment twice).
    if (!isWrite && [502, 503, 504].includes(res.status) && !ctl.signal.aborted) {
      await new Promise((r) => setTimeout(r, 600));
      if (!ctl.signal.aborted) res = await fetch(`${API_BASE}${path}`, { ...options, headers, signal: ctl.signal });
    }
  } catch (e) {
    clearTimeout(timer);
    outer?.removeEventListener('abort', onOuterAbort);
    // the caller left the screen / cancelled on purpose: not an error to show
    if (outer?.aborted) throw e;
    if (timedOut) {
      throw new Error(isWrite
        ? 'السيرفر تأخر في الرد. ممكن العملية تكون اتسجلت، راجع القائمة قبل ما تعيدها.'
        : 'السيرفر تأخر في الرد. حاول تاني.');
    }
    // network down / server unreachable: say it in Arabic, pages toast this message as-is
    throw new Error('مشكلة في الاتصال بالسيرفر. اتأكد من الشبكة وحاول تاني.');
  }
  clearTimeout(timer);
  outer?.removeEventListener('abort', onOuterAbort);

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
      if (data?.detail) {
        msg = typeof data.detail === 'string'
          ? data.detail
          : Array.isArray(data.detail)
            ? data.detail.map((d: any) => (typeof d === 'string' ? d : d?.msg || '')).filter(Boolean).join('، ')
            : '';
      }
    } catch {
      // ignore json parse error
    }
    if (!msg) {
      // Arabic-friendly fallback when the server gave no readable detail
      msg = res.status >= 500
        ? 'السيرفر مش متاح أو حصل فيه خطأ. حاول تاني بعد شوية.'
        : `فشل الطلب (${res.status}). حاول تاني.`;
    }
    throw new Error(msg);
  }

  // someone started or stopped working (shift open/close/handover, switch, lock, logout): refresh the "who is on" chip now
  if ((options.method || 'GET').toUpperCase() === 'POST' && /^\/api\/(shifts\/(open|\d+\/(close|reopen|handover))|auth\/(switch|logout)|sessions\/(lock|unlock))/.test(path)) {
    window.dispatchEvent(new Event('pharmacore:sessions-changed'));
  }

  if (meta) {
    const total = Number(res.headers.get('X-Total-Count'));
    if (res.headers.get('X-Total-Count') != null && Number.isFinite(total)) meta.total = total;
  }

  const contentType = res.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    try {
      const data = await res.json();
      if (method === 'GET') rememberEtags(path, data);
      else if (method === 'DELETE') etags.delete(cleanPath);
      else if (typeof data?.etag === 'string' && etags.has(cleanPath)) etags.set(cleanPath, data.etag);
      else etags.delete(cleanPath);
      return data as T;
    } catch {
      throw new Error('رد غير مفهوم من السيرفر. حاول تاني.');
    }
  }
  return (await res.text()) as unknown as T;
}

export const MEDICINES_PAGE_SIZE = 100;
const MEDICINES_MAX_PAGE = 500;

/**
 * Every medicine, for screens that need the whole catalogue (POS, pickers). The list endpoint is paged,
 * so this reads it page by page (500 at a time) until a short page comes back.
 */
export async function fetchAllMedicines<T = any>(query = '', options: RequestInit = {}): Promise<T[]> {
  const all: T[] = [];
  for (let offset = 0; ; offset += MEDICINES_MAX_PAGE) {
    const qs = new URLSearchParams(query);
    qs.set('limit', String(MEDICINES_MAX_PAGE));
    qs.set('offset', String(offset));
    const page = await apiRequest<T[]>(`/api/medicines?${qs.toString()}`, options);
    all.push(...page);
    if (!Array.isArray(page) || page.length < MEDICINES_MAX_PAGE) break;
  }
  return all;
}

export async function apiDownload(path: string, fallbackFilename: string) {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    'Accept-Language': localStorage.getItem('pharmacore_lang') === 'en' ? 'en' : 'ar',
  };
  if (token) headers['Authorization'] = `Bearer ${token}`;

  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, { headers });
  } catch {
    throw new Error('مشكلة في الاتصال بالسيرفر. اتأكد من الشبكة وحاول تاني.');
  }
  if (!res.ok) {
    if (res.status === 401 && token && token === getStoredToken()) {
      setStoredToken(null);
      window.dispatchEvent(new Event('pharmacore:unauthorized'));
    }
    let msg = '';
    try {
      const data = await res.json();
      if (typeof data?.detail === 'string') msg = data.detail;
    } catch {
      // not json
    }
    throw new Error(res.status === 401 ? 'انتهت الجلسة. سجّل دخول تاني.' : msg || `فشل التحميل (${res.status}). حاول تاني.`);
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

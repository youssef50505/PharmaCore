import { DELIVERY_ERRORS } from './deliveryErrors';
import { ERROR_MESSAGES } from '@/shared/api/errorMessages';
import { INVENTORY_ERRORS } from './inventoryErrors';
const API_BASE = '';

// How long a write may take before the client gives up on it and says the server took too long. The money
// writers bound their own wait on a held record well inside this number (backend/app/shared/dedupe.py,
// SERIALIZE_WAIT_SECONDS), so their named message arrives first instead of the generic one, which tells a
// pharmacist the money may have moved and invites the retry that re-hits the same lock.
// `test_the_ceiling_fails_before_the_client_gives_up` reads this constant and pins the two numbers together.
export const WRITE_TIMEOUT_MS = 60_000;
export const FORM_TIMEOUT_MS = 120_000;

export function getStoredToken(): string | null {
  return localStorage.getItem('pharmacore_token');
}

/** Fired on the window when the stored token changes: sign-in, sign-out, switch user.
 *  Anything that fetched with the old token (a medicine picture, a stream) listens for it and
 *  fetches again instead of staying broken until the screen is reloaded. */
export const TOKEN_CHANGED_EVENT = 'pharmacore:token-changed';

export function setStoredToken(token: string | null) {
  if (token) localStorage.setItem('pharmacore_token', token);
  else localStorage.removeItem('pharmacore_token');
  try {
    window.dispatchEvent(new Event(TOKEN_CHANGED_EVENT));
  } catch {
    // no window (a test in a bare context): nobody is listening, and the token is stored either way
  }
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
  { list: /^\/api\/insurance\/companies$/, rows: (d) => d, item: (id) => `/api/insurance/companies/${id}` },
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

/** Is this header already set, whatever casing the caller spelled it in? */
function hasHeader(headers: Record<string, string>, name: string): boolean {
  return Object.keys(headers).some((k) => k.toLowerCase() === name.toLowerCase());
}

export function newIdempotencyKey(): string {
  const c: any = globalThis.crypto;
  if (c?.randomUUID) return c.randomUUID();
  return `k-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}

/** One Idempotency-Key per distinct submit. The key is kept in `store` under the request's signature until the server
 *  confirms it, so a second tap after a dropped connection (the server may already have saved the first one) carries
 *  the same key and the server replays the first answer instead of recording the money move twice. A different body
 *  is a different signature and gets a new key. A failed (4xx) request is never stored by the server, so reusing its
 *  key after the person fixed nothing and tapped again is safe. Delete the entry when the request succeeds. */
export function retryKeyFor(store: Record<string, string>, sig: string): string {
  return (store[sig] ||= newIdempotencyKey());
}

/**
 * The salt a POST's retry key is derived from, one slot per (method, path, body) in this tab.
 *
 * Why a salt and not the body alone: the key must change after a success, otherwise two identical sales in a row -
 * two boxes of the same medicine, the same amount, the same minute, which is an everyday counter, not an edge case -
 * would share a key and the server would replay the first sale instead of recording the second. A sale that silently
 * disappears is worse than the double submit this key exists to stop.
 *
 * Why the tab and not a module variable: a reload in the middle of an attempt must keep the same key, so the retry is
 * recognised as the same document. The salt changes on a confirmed answer only, never on a failure - a key that moved
 * after a dropped connection would record the retry as a second document.
 */
const SALT_PREFIX = 'pharmacore_idem_salt:';

/** The tab's own storage, or null where the browser/desktop context refuses it (then a fresh key per request). */
function tabStorage(): Storage | null {
  try {
    const s = globalThis.sessionStorage;
    if (!s) return null;
    const probe = `${SALT_PREFIX}probe`;
    s.setItem(probe, '1');
    s.removeItem(probe);
    return s;
  } catch {
    return null;
  }
}

/** FNV-1a over the attempt's shape: short, stable, and no dependency on a crypto API for a non-secret value. */
function fingerprint(s: string): string {
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return (h >>> 0).toString(16);
}

/** The shape of one attempt: a FormData body cannot be fingerprinted, so it keeps the old per-request key. */
function attemptShape(method: string, path: string, body: unknown): string | null {
  return typeof body === 'string' ? `${method} ${path} ${body}` : null;
}

/** The key for this attempt: the same one for as long as its salt lives, a new one after the server confirmed it. */
export function attemptKeyFor(method: string, path: string, body: unknown): string | null {
  const shape = attemptShape(method, path, body);
  const store = tabStorage();
  if (!shape || !store) return null;
  const slot = SALT_PREFIX + fingerprint(shape);
  let salt = store.getItem(slot);
  if (!salt) {
    salt = newIdempotencyKey();
    store.setItem(slot, salt);
  }
  return `k-${fingerprint(`${salt}|${shape}`)}`;
}

/** The server confirmed this attempt (or told us its key already belongs to another document): retire the salt. */
export function forgetAttemptKey(method: string, path: string, body: unknown): void {
  const shape = attemptShape(method, path, body);
  const store = tabStorage();
  if (!shape || !store) return;
  try {
    store.removeItem(SALT_PREFIX + fingerprint(shape));
  } catch {
    // a storage that refuses the removal costs a retry, not the sale: the server still dedupes by the key it holds
  }
}

/** Client-side error text in the screen language (Arabic unless the person chose English). */
const say = (ar: string, en: string) => (localStorage.getItem('pharmacore_lang') === 'en' ? en : ar);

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
  if (['PUT', 'PATCH', 'DELETE'].includes(method) && !hasHeader(headers, 'If-Match')) {
    const tag = etags.get(cleanPath);
    if (tag) headers['If-Match'] = tag;
  }
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
    if (activeUserId != null) headers['X-Active-User-Id'] = String(activeUserId);
  }

  // Every POST leaves with one Idempotency-Key, so a double tap or a retry after a dropped connection is replayed
  // by the server instead of recorded twice. The list of paths that use it lives on the server alone: it ignores
  // the header everywhere else, and a second copy here had already drifted.
  // A screen that derives a stable key from what it is sending (the till's basket, the open return form, the open
  // payment form) passes its own header or body key and is left exactly as it is - that key is what makes the
  // second tap a replay rather than a second record.
  if (method === 'POST' && !hasHeader(headers, 'Idempotency-Key')) {
    headers['Idempotency-Key'] = attemptKeyFor(method, cleanPath, options.body) || newIdempotencyKey();
  }

  // A request that never answers must not hang the screen forever: give up after a while.
  // Writes get longer, and the message warns that the write may have gone through.
  const isWrite = (options.method || 'GET').toUpperCase() !== 'GET';
  const timeoutMs = options.body instanceof FormData ? FORM_TIMEOUT_MS : isWrite ? WRITE_TIMEOUT_MS : 30_000;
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
    // (a retry is only safe for the money paths that carry an Idempotency-Key, and the caller decides that).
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
        ? say('السيرفر تأخر في الرد. ممكن العملية تكون اتسجلت، راجع القائمة قبل ما تعيدها.', 'The server took too long to answer. The action may have been saved, check the list before repeating it.')
        : say('السيرفر تأخر في الرد. حاول تاني.', 'The server took too long to answer. Try again.'));
    }
    // network down / server unreachable: say it in Arabic, pages toast this message as-is
    throw new Error(say('مشكلة في الاتصال بالسيرفر. اتأكد من الشبكة وحاول تاني.', 'Cannot reach the server. Check the network and try again.'));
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

  // The server confirmed this attempt: the next one is a new document even if it looks exactly the same.
  if (res.ok) forgetAttemptKey(method, cleanPath, options.body);

  if (res.status === 409) {
    const peek = await res.clone().json().catch(() => null);
    // the envelope's own code, with the bare-code detail as the fallback for an older server
    if (peek?.code === 'active_user_mismatch' || peek?.detail === 'active_user_mismatch') window.dispatchEvent(new Event('pharmacore:user-mismatch'));
  }

  if (!res.ok) {
    let msg = '';
    let code = '';
    // the refusal's own fields (two prices, the percentage, the limit it broke) ride at the top level of the
    // envelope; a screen that draws the sentence itself needs them as numbers, not as a sentence to parse
    let envelope: any = null;
    let data: any = null;
    try {
      data = await res.json();
      envelope = data;
      if (data?.detail) {
        msg = typeof data.detail === 'string'
          ? data.detail
          : Array.isArray(data.detail)
            ? data.detail.map((d: any) => (typeof d === 'string' ? d : d?.msg || '')).filter(Boolean).join('، ')
            : typeof data.detail?.message === 'string'
              ? data.detail.message // structured error {code, message} (catalog import)
              : '';
        if (typeof data.detail?.code === 'string') code = data.detail.code;
      }
      if (typeof data?.code === 'string') code = data.code;
      // The desktop's LAN proxy answers with cashier-facing text in both languages, and says when a save may
      // already have been recorded. Prefer it over `detail`, which there is diagnostic and carries the server
      // URL: a cashier must be told to check the sale before repeating it, not shown an IP address.
      // `detail_ar` is the server's own Arabic for this refusal: it wins over any table line here, so there is one
      // text per refusal and it cannot go stale on this side.
      if (typeof data?.detail_ar === 'string' && data.detail_ar.trim()) {
        msg = say(String(data.detail_ar), String(data?.detail || data.detail_ar));
      } else if (typeof data?.error_ar === 'string' || typeof data?.error_en === 'string') {
        msg = say(String(data.error_ar || data.error_en || ''), String(data.error_en || data.error_ar || ''));
      }
    } catch {
      // ignore json parse error
    }
    // this key already belongs to a document the server recorded with a different body: retire it, so the retry
    // leaves with a fresh key instead of being refused again forever
    if (code === 'idempotency_key_reused') forgetAttemptKey(method, cleanPath, options.body);
    // a refusal the till can actually hand a cashier: said in the reader's language, not the server's English
    const known = ERROR_MESSAGES[code];
    // The catalogue's own sentence for a stopped line names the medicine and both ways out, which the generic
    // mapping cannot: there the server's Arabic detail wins and the mapping is the fallback (#1471).
    const serverNamesTheItem = code === 'medicine_inactive' && /[\u0600-\u06FF]/.test(msg);
    if (known && !serverNamesTheItem) msg = say(known.ar, known.en);
    if (code === 'shift_required') {
      msg = say('لازم تفتح شيفت للفرع قبل ما تسجل أي فاتورة.', 'Open a shift for this branch before recording a sale.');
    }
    // The tax rate refusal carries the shop's rate and the rate the sale stated inside the server's own sentence:
    // keep that sentence, because a line written here could not carry the two numbers.
    if (code === 'tax_rate_missing' && !msg) {
      msg = say('الفاتورة جاية بنسبة ضريبة غير اللي المحل بيحسبها. سيب خانة النسبة فاضية عشان تتحسب نسبة المحل.',
        'This sale states a tax rate the shop does not charge. Leave the rate out to use the shop rate.');
    }
    // Cash drawers: the refusal names the drawer problem, so it is said in the reader's language here
    // instead of showing the server's English sentence.
    if (code === 'shift_ambiguous') {
      msg = say('أكتر من درج مفتوح في الفرع. اشتغل من درج أنت عضو فيه، أو اقفل واحد منهم الأول.',
        'More than one drawer is open in this branch. Work from a drawer you are a member of, or close one first.');
    }
    if (code === 'stocktake_needs_approval') {
      msg = say('الفرق في الجرد أكبر من حد المالك. ابعته كجرد بالسكان عشان المالك يوافق عليه.', 'This count differs by more than the owner\'s limit. Send it as a stock count so the owner can approve it.');
    }
    if (code === 'adjustment_needs_approval') {
      msg = say('التسوية دي بتحرّك مخزون بقيمة أكبر من حد المالك. لازم المالك يسجّلها بنفسه.', 'This adjustment moves more stock value than the owner\'s limit. The owner has to record it.');
    }
    if (code === 'count_not_awaiting_approval') {
      msg = say('الجرد ده مش في انتظار موافقة (يمكن حد وافق عليه أو رجّعه).', 'This count is not waiting for approval (someone may have already approved or sent it back).');
    }
    if (code === 'delivery_not_delivered') msg = say('السائق بيسلّم الكاش بعد ما الطلب يتعلّم متسلّم.', 'The driver hands the cash over after the order is marked delivered.');
    if (code === 'delivery_no_cash_due') msg = say('فلوس الطلب ده اتاخدت على الكاشير، مفيش حاجة تتسلّم.', 'This order was paid at the register; there is nothing to hand over.');
    if (code === 'delivery_shortfall_needs_customer') msg = say('السائق خد أقل من الفاتورة والطلب ملوش عميل يتسجل عليه الفرق. أضف عميل للطلب أو حصّل المبلغ كامل.', 'The driver took less than the bill and this order has no customer to carry the difference. Add a customer or take the full amount.');
    if (code === 'delivery_cash_not_remitted') msg = say('السائق لسه شايل كاش الطلب ده. استلم الكاش منه الأول.', 'The driver still holds this order\'s cash. Collect it from him first.');
    if (code === 'collect_at_door_needs_cash') msg = say('الدفع عند التسليم كاش بس، من غير تقسيم دفع.', 'Pay on delivery is cash only, with no split payment.');
    if (DELIVERY_ERRORS[code]) msg = say(...DELIVERY_ERRORS[code]);
    // The server's own sentence wins and the table is the fallback (#1493): the till's refusal names the medicine and
    // how many tablets are left, and overwriting it with the inventory table's line left the cashier reading "batch"
    // on a sale, with no name and no number. A code with no sentence still gets its line from the table.
    if (INVENTORY_ERRORS[code] && !msg) msg = say(...INVENTORY_ERRORS[code]);
    if (code === 'register_required') {
      msg = say('الفرع فيه أكتر من درج. اختار الدرج اللي هتفتح عليه الشفت.', 'This branch has more than one drawer. Choose the drawer for this shift.');
    }
    if (code === 'register_name_taken') {
      msg = say('في درج بنفس الاسم في الفرع ده. اختار اسم تاني.', 'A drawer with that name already exists in this branch. Pick another name.');
    }
    if (code === 'register_inactive') {
      msg = say('الدرج ده متوقف. شغّله أو اختار درج تاني.', 'That drawer is deactivated. Reactivate it or choose another one.');
    }
    if (code === 'register_forbidden') {
      msg = say('إضافة درج جديد للمالك بس.', 'Only the owner can add a cash drawer.');
    }
    if (!msg) {
      // Arabic-friendly fallback when the server gave no readable detail
      msg = res.status >= 500
        ? say('السيرفر مش متاح أو حصل فيه خطأ. حاول تاني بعد شوية.', 'The server is unavailable or hit an error. Try again in a moment.')
        : say(`فشل الطلب (${res.status}). حاول تاني.`, `Request failed (${res.status}). Try again.`);
    }
    // `code` lets a screen react to a known refusal (for example file_changed) without matching message text, and
    // `status` rides along because "422 with this code" and "500 with this code" are different answers: the screen
    // should not have to guess the kind of refusal from the sentence
    // A retry that is safe to offer, and one that is not: "same key" is a request that is still running (the screen
    // may repeat it), "new key" is an outcome nobody knows (only a deliberate resend with a fresh key is safe).
    const retry = code === 'idempotency_request_in_progress' ? 'same-key'
      : code === 'idempotency_outcome_unknown' ? 'new-key'
      : undefined;
    // `recorded` means the server is telling us this request already went through (a reused key): the screen must
    // send the person to look at what was recorded, never resend - a new key would make a second sale.
    const recorded = code === 'idempotency_key_reused';
    // The 499 answer also carries where the first attempt went and when it was created. `retry_at` is the first
    // attempt's timestamp, not a time to retry at, so it travels as `firstAttemptAt` and no screen may present it
    // as "retry at ...". `request_id` is what support traces the call by.
    const extra = code === 'idempotency_outcome_unknown'
      ? {
          ...(typeof data?.retry_path === 'string' ? { retryPath: data.retry_path } : {}),
          ...(typeof data?.retry_at === 'string' ? { firstAttemptAt: data.retry_at } : {}),
        }
      : {};
    throw Object.assign(
      new Error(msg),
      { status: res.status },
      code ? { code } : {},
      retry ? { retry } : {},
      recorded ? { recorded } : {},
      typeof data?.request_id === 'string' ? { requestId: data.request_id } : {},
      extra,
      envelope ? { detail: envelope } : {},
    );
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
      throw new Error(say('رد غير مفهوم من السيرفر. حاول تاني.', 'Unreadable answer from the server. Try again.'));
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

/** File name from a Content-Disposition header: RFC 5987 `filename*=UTF-8''...` first, then plain `filename=`. */
export function filenameFromDisposition(disp: string, fallback: string): string {
  const star = disp.match(/filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)/);
  if (star) {
    try {
      const v = decodeURIComponent(star[1].trim().replace(/^"|"$/g, ''));
      if (v) return v;
    } catch {
      // fall through to the plain name
    }
  }
  const plain = disp.match(/filename\s*=\s*("([^"]*)"|[^;]+)/i);
  const v = plain ? (plain[2] ?? plain[1]).replace(/['"]/g, '').trim() : '';
  return v || fallback;
}

/** Whole seconds from a Retry-After header; null when the header is missing or not a positive number. */
function retryAfterSeconds(value: string | null): number | null {
  if (!value) return null;
  const seconds = Number(value.trim());
  return Number.isFinite(seconds) && seconds > 0 ? Math.ceil(seconds) : null;
}

export async function apiDownload(path: string, fallbackFilename: string) {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    'Accept-Language': localStorage.getItem('pharmacore_lang') === 'en' ? 'en' : 'ar',
  };
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
    if (activeUserId != null) headers['X-Active-User-Id'] = String(activeUserId);
  }

  // like apiRequest: a download that never answers must not leave the button busy forever
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 120_000);
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, { headers, signal: ctl.signal });
  } catch {
    clearTimeout(timer);
    throw new Error(say('مشكلة في الاتصال بالسيرفر. اتأكد من الشبكة وحاول تاني.', 'Cannot reach the server. Check the network and try again.'));
  }
  clearTimeout(timer);
  if (!res.ok) {
    let msg = '';
    let code = '';
    try {
      const data = await res.json();
      if (typeof data?.detail === 'string') msg = code = data.detail;
      // the envelope always carries a code, and it outlives any rewording of the detail this branch reads below
      if (typeof data?.code === 'string') code = data.code;
    } catch {
      // not json
    }
    // the same catalog the JSON path uses: a refused download is the same refusal, and the screen has one language
    const known = ERROR_MESSAGES[code];
    if (known) msg = say(known.ar, known.en);
    // #2433: the export guard sends Retry-After: <seconds>. A cashier told only to "wait a moment" retries at
    // once and is refused again, so say the number the server sent; a missing or unusable header keeps the line above.
    if (code === 'export_rate_limited') {
      const wait = retryAfterSeconds(res.headers.get('retry-after'));
      if (wait !== null) {
        msg = say(
          `طلبات التصدير كتير في وقت قصير. استنى ${wait} ثانية وحاول تاني.`,
          `Too many exports in a short time. Wait ${wait} seconds and try again.`,
        );
      }
    }
    if (res.status === 401 && token && token === getStoredToken()) {
      if (code === 'session_locked') {
        // the screen is only locked: keep the token, the lock screen takes over (same as apiRequest)
        window.dispatchEvent(new Event('pharmacore:session-locked'));
      } else {
        setStoredToken(null);
        window.dispatchEvent(new Event('pharmacore:unauthorized'));
      }
    }
    if (res.status === 409 && code === 'active_user_mismatch') window.dispatchEvent(new Event('pharmacore:user-mismatch'));
    throw new Error(
      res.status === 401
        ? say('انتهت الجلسة. سجّل دخول تاني.', 'Your session ended. Sign in again.')
        : msg || say(`فشل التحميل (${res.status}). حاول تاني.`, `Download failed (${res.status}). Try again.`),
    );
  }
  const blob = await res.blob();
  const filename = filenameFromDisposition(res.headers.get('content-disposition') || '', fallbackFilename);

  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  // revoke later: some browsers start reading the blob after click() returns
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

const API = import.meta.env.VITE_API_URL ?? '/api/v1';
export const API_ROOT = API;
export const SESSION_EVENT = 'peaops:session';

export type Session = { token: string; refresh: string; companyId: number; username: string; permissions: string[]; expiresAt: number; mustChangePassword: boolean };
const KEY = 'peaops.session.v1';

export const loadSession = (): Session | null => {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return null;
    const s = JSON.parse(raw) as Session;
    if (!s.token || !s.refresh || !s.companyId || typeof s.expiresAt !== 'number' || !Array.isArray(s.permissions)) { clearSession(); return null; }
    if (Date.now() >= s.expiresAt) return s; // allow silent refresh via tryRefresh
    return s;
  } catch { clearSession(); return null; }
};
export const saveSession = (s: Session) => {
  try { localStorage.setItem(KEY, JSON.stringify(s)); window.dispatchEvent(new Event(SESSION_EVENT)); }
  catch { /* storage may be disabled; in-memory session still works */ }
};
export const clearSession = () => {
  try { localStorage.removeItem(KEY); } catch { /* ignore */ }
  window.dispatchEvent(new Event(SESSION_EVENT));
};

const SKEW_MS = 30_000;
let refreshInFlight: Promise<Session | null> | null = null;

async function tryRefresh(s: Session): Promise<Session | null> {
  if (refreshInFlight) return refreshInFlight;
  refreshInFlight = (async () => {
    try {
      const res = await fetch(`${API}/auth/refresh`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: s.refresh }),
      });
      if (!res.ok) return null;
      const data = await res.json() as { access_token: string; refresh_token?: string; expires_in: number };
      const fresh: Session = { ...s, token: data.access_token, refresh: data.refresh_token ?? s.refresh, expiresAt: Date.now() + data.expires_in * 1000 };
      saveSession(fresh);
      return fresh;
    } catch {
      return null;
    }
  })();
  try { return await refreshInFlight; } finally { refreshInFlight = null; }
}

async function ensureFresh(s: Session | null): Promise<Session | null> {
  if (!s) return null;
  if (Date.now() < s.expiresAt - SKEW_MS) return s;
  return tryRefresh(s);
}

const expireToLogin = () => {
  clearSession();
  window.location.hash = '';
};

function formatDetail(body: unknown): string | null {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    return detail.map(d => {
      const item = d as { loc?: unknown; msg?: unknown };
      const loc = Array.isArray(item?.loc) ? item.loc.filter(x => x !== 'body').join('.') : '';
      const msg = typeof item?.msg === 'string' ? item.msg : 'Invalid value';
      return loc ? `${loc}: ${msg}` : msg;
    }).join('; ');
  }
  return null;
}

async function authenticatedFetch(path: string, init: RequestInit = {}): Promise<Response> {
  let s = await ensureFresh(loadSession());
  if (!s) { expireToLogin(); throw new Error('Session expired — sign in again'); }
  const doFetch = () => fetch(`${API}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(s ? { Authorization: `Bearer ${s.token}` } : {}), ...(init.headers || {}) },
  });
  let res = await doFetch();
  if (res.status === 401 && s) {
    s = await tryRefresh(s);
    if (!s) { expireToLogin(); throw new Error('Session expired — sign in again'); }
    res = await doFetch();
  }
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try { const b = await res.json(); const formatted = formatDetail(b); if (formatted) detail = formatted; } catch { /* non-JSON error */ }
    if (res.status === 401) expireToLogin();
    throw new Error(detail);
  }
  return res;
}

async function request<T>(path: string, init: RequestInit = {}, auth = true): Promise<T> {
  if (!auth) {
    const res = await fetch(`${API}${path}`, { ...init, headers: { 'Content-Type': 'application/json', ...(init.headers || {}) } });
    if (!res.ok) {
      let detail = `${res.status} ${res.statusText}`;
      try { const b = await res.json(); const formatted = formatDetail(b); if (formatted) detail = formatted; } catch { /* ignore */ }
      throw new Error(detail);
    }
    if (res.status === 204) return undefined as T;
    const ct = res.headers.get('content-type') ?? '';
    return (ct.includes('application/json') ? await res.json() : await res.text()) as T;
  }
  const res = await authenticatedFetch(path, init);
  if (res.status === 204) return undefined as T;
  const ct = res.headers.get('content-type') ?? '';
  return (ct.includes('application/json') ? await res.json() : await res.text()) as T;
}

export const api = <T>(path: string, init: RequestInit = {}, auth = true) => request<T>(path, init, auth);

/** Authenticated binary fetch — used for PDF/XLSX downloads and previews. */
export async function apiBlob(path: string): Promise<Blob> {
  const res = await authenticatedFetch(path);
  return res.blob();
}

/** Download a protected endpoint to disk (Bearer token is sent). */
export async function apiDownload(path: string, filename: string): Promise<void> {
  const blob = await apiBlob(path);
  const href = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = href; a.download = filename; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(href), 2000);
}

/** Open a protected PDF in a new tab through a short-lived blob URL. */
export async function apiPreview(path: string): Promise<void> {
  const blob = await apiBlob(path);
  const href = URL.createObjectURL(blob);
  window.open(href, '_blank', 'noopener');
  setTimeout(() => URL.revokeObjectURL(href), 60_000);
}

export async function logout(): Promise<void> {
  const s = loadSession();
  if (s?.refresh) {
    try { await api('/auth/logout', { method: 'POST', body: JSON.stringify({ refresh_token: s.refresh }) }); }
    catch { /* revocation is best-effort; always clear local session */ }
  }
  clearSession();
  window.location.hash = '';
}

export type Row = Record<string, unknown>;
export const money = (v: unknown) => Number(v ?? 0).toLocaleString('en-IN', { style: 'currency', currency: 'INR' });

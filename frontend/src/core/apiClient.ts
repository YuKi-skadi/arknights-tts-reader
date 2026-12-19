let _apiBase = '';
let _sessionToken = '';

export function configureApi(baseUrl: string, token: string): void {
  _apiBase = baseUrl.replace(/\/$/, '');
  _sessionToken = token;
}

export function getSessionToken(): string {
  return _sessionToken;
}

export function assetUrl(relativePath: string): string {
  if (!relativePath) return '';
  if (relativePath.startsWith('http://') || relativePath.startsWith('https://')) {
    return relativePath;
  }
  const sep = relativePath.includes('?') ? '&' : '?';
  const tokenPart = _sessionToken ? `${sep}token=${encodeURIComponent(_sessionToken)}` : '';
  return `${_apiBase}${relativePath}${tokenPart}`;
}

export function wsEventsUrl(): string {
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const host = _apiBase ? new URL(_apiBase).host : window.location.host;
  return `${proto}//${host}/ws/events?token=${encodeURIComponent(_sessionToken)}`;
}

export async function apiRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers || {});
  if (_sessionToken) {
    headers.set('X-Session-Token', _sessionToken);
  }
  if (init?.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  const resp = await fetch(`${_apiBase}${path}`, {
    ...init,
    headers,
  });
  if (!resp.ok) {
    let msg = `请求失败 (HTTP ${resp.status})`;
    try {
      const data = await resp.json();
      msg = data?.error?.message || data?.detail?.error?.message || data?.detail || msg;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return (await resp.json()) as T;
}

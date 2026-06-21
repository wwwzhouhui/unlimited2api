export type UpstreamKeyView = {
  id: number;
  label: string | null;
  enabled: boolean;
  masked: string;
  fail_count: number;
  cooldown_until: number | null;
  last_used_at: number | null;
  last_error: string | null;
  created_at: number;
};

export type ProxyKeyView = {
  id: number;
  label: string | null;
  enabled: boolean;
  key_value: string;
  masked: string;
  created_at: number;
  last_used_at: number | null;
};

export type AdminConfig = {
  settings: {
    upstream_base_url: string;
    proxy_auth_enabled: boolean;
    log_retention_days: number;
    default_upstream_label: string;
    request_timeout_seconds: number;
    cors_origins: string[];
  };
  upstream_keys: { count: number; items: UpstreamKeyView[] };
  proxy_keys: { count: number; items: ProxyKeyView[] };
  admin: { username: string; using_default_password: boolean };
  service: { data_dir: string };
};

export type SettingsState = {
  proxy_auth_enabled: boolean;
  log_retention_days: number;
  default_upstream_label: string;
};

export type RequestLog = {
  id: number;
  ts: number;
  client_ip: string | null;
  proxy_key_id: number | null;
  proxy_key_label: string | null;
  upstream_key_id: number | null;
  upstream_key_label: string | null;
  endpoint: string;
  method: string;
  model: string | null;
  status_code: number;
  duration_ms: number | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
  stream: number;
  upstream_retries: number;
  error: string | null;
};

export type LogListResponse = {
  items: RequestLog[];
  total: number;
  limit: number;
  offset: number;
  endpoints: string[];
};

export type StatsResponse = {
  window_seconds: number;
  total_requests: number;
  success_rate: number;
  avg_latency_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  upstream_keys: number;
  upstream_enabled: number;
  upstream_cooling: number;
  proxy_keys: number;
  proxy_enabled: number;
};

const TOKEN_KEY = 'unlimited2api-admin-token';

export function getToken() {
  return localStorage.getItem(TOKEN_KEY) || '';
}
export function setToken(token: string) {
  localStorage.setItem(TOKEN_KEY, token);
}
export function clearToken() {
  localStorage.removeItem(TOKEN_KEY);
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...((init.headers as Record<string, string>) || {}),
  };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;

  const response = await fetch(path, { ...init, headers });
  const data = await response.json().catch(() => ({}));

  if (response.status === 401) {
    if (path === '/admin/api/login') {
      throw new Error(data.detail || '用户名或密码不正确');
    }
    clearToken();
    throw new Error('登录已过期，请重新登录');
  }
  if (!response.ok) {
    throw new Error(data.detail || `HTTP ${response.status}`);
  }
  return data as T;
}

export async function login(username: string, password: string) {
  const data = await request<{ token: string; expires_in: number }>(
    '/admin/api/login',
    { method: 'POST', body: JSON.stringify({ username, password }) },
  );
  setToken(data.token);
  return data;
}

export async function logout() {
  try {
    await request('/admin/api/logout', { method: 'POST' });
  } catch (_) {
    // ignore — we clear locally anyway
  }
  clearToken();
}

export async function getConfig() {
  return request<AdminConfig>('/admin/api/config');
}

export async function getStats() {
  return request<StatsResponse>('/admin/api/stats');
}

export async function addUpstreamKey(key_value: string, label?: string) {
  return request<AdminConfig>('/admin/api/upstream-keys', {
    method: 'POST',
    body: JSON.stringify({ key_value, label }),
  });
}

export async function updateUpstreamKey(
  id: number,
  payload: { enabled?: boolean; label?: string | null; reset_cooldown?: boolean },
) {
  return request<AdminConfig>(`/admin/api/upstream-keys/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  });
}

export async function deleteUpstreamKey(id: number) {
  return request<AdminConfig>(`/admin/api/upstream-keys/${id}`, { method: 'DELETE' });
}

export async function testUpstreamKey(id: number) {
  return request<{ ok: boolean; status_code: number; detail: string }>(
    `/admin/api/upstream-keys/${id}/test`,
    { method: 'POST' },
  );
}

export async function addProxyKey(key_value?: string, label?: string) {
  return request<AdminConfig>('/admin/api/proxy-keys', {
    method: 'POST',
    body: JSON.stringify({ key_value, label }),
  });
}

export async function generateProxyKey() {
  return request<{ key: string } & AdminConfig>('/admin/api/proxy-keys/generate', {
    method: 'POST',
  });
}

export async function updateProxyKey(id: number, payload: { enabled?: boolean; label?: string | null }) {
  return request<AdminConfig>(`/admin/api/proxy-keys/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  });
}

export async function deleteProxyKey(id: number) {
  return request<AdminConfig>(`/admin/api/proxy-keys/${id}`, { method: 'DELETE' });
}

export async function getSettings() {
  return request<SettingsState>('/admin/api/settings');
}

export async function updateSettings(payload: Partial<SettingsState>) {
  return request<SettingsState>('/admin/api/settings', {
    method: 'PUT',
    body: JSON.stringify(payload),
  });
}

export async function changePassword(old_password: string, new_password: string) {
  return request<{ message: string }>('/admin/api/password', {
    method: 'PUT',
    body: JSON.stringify({ old_password, new_password }),
  });
}

export async function getLogs(params: {
  limit?: number;
  offset?: number;
  endpoint?: string;
  status?: string;
  since?: number;
  q?: string;
} = {}) {
  const sp = new URLSearchParams();
  if (params.limit) sp.set('limit', String(params.limit));
  if (params.offset) sp.set('offset', String(params.offset));
  if (params.endpoint) sp.set('endpoint', params.endpoint);
  if (params.status) sp.set('status', params.status);
  if (params.since) sp.set('since', String(params.since));
  if (params.q) sp.set('q', params.q);
  const qs = sp.toString();
  return request<LogListResponse>(`/admin/api/logs${qs ? `?${qs}` : ''}`);
}

export async function pruneLogs() {
  return request<{ removed: number }>('/admin/api/logs/prune', { method: 'POST' });
}

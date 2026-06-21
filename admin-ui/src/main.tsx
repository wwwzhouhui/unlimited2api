import React, { useEffect, useMemo, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  Activity,
  AlertTriangle,
  Clipboard,
  Clock,
  Copy,
  Eye,
  EyeOff,
  Gauge,
  KeyRound,
  LayoutDashboard,
  ListChecks,
  LockKeyhole,
  LogOut,
  PlugZap,
  RefreshCw,
  Save,
  ScrollText,
  Server,
  Settings as SettingsIcon,
  Shield,
  Sparkles,
  Trash2,
  WandSparkles,
} from 'lucide-react';
import * as api from './api';
import type {
  AdminConfig,
  ProxyKeyView,
  RequestLog,
  StatsResponse,
  UpstreamKeyView,
} from './api';
import './style.css';

type Page = 'dashboard' | 'upstream' | 'access' | 'logs' | 'settings' | 'security';

const emptyConfig: AdminConfig = {
  settings: {
    upstream_base_url: '',
    proxy_auth_enabled: true,
    log_retention_days: 30,
    default_upstream_label: '',
    request_timeout_seconds: 120,
    cors_origins: ['*'],
  },
  upstream_keys: { count: 0, items: [] },
  proxy_keys: { count: 0, items: [] },
  admin: { username: 'admin', using_default_password: true },
  service: { data_dir: 'data' },
};

function fmtTime(ts: number | null) {
  if (!ts) return '-';
  return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false });
}

function fmtDuration(ms: number | null | undefined) {
  if (ms == null) return '-';
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(2)} s`;
}

function CopyButton({ value, label = '复制' }: { value: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1100);
    } catch (_) {
      // ignore clipboard errors
    }
  }
  return (
    <button className="icon-button" onClick={copy} title="复制">
      {copied ? <Copy size={15} /> : <Clipboard size={15} />}
      {copied ? '已复制' : label}
    </button>
  );
}

function statusClass(code: number) {
  if (code < 300) return 'ok';
  if (code < 500) return 'client';
  return 'server';
}

function StatusPill({ code }: { code: number }) {
  return <span className={`status-pill ${statusClass(code)}`}>{code}</span>;
}

function Login({ onLogin }: { onLogin: () => Promise<void> }) {
  const [username, setUsername] = useState('admin');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setError('');
    try {
      await api.login(username, password);
      await onLogin();
    } catch (err: any) {
      setError(err.message || '登录失败');
    }
  }

  return (
    <div className="login-page">
      <form className="login-card" onSubmit={submit}>
        <div className="brand-block">
          <Shield size={40} />
          <div>
            <h1>unlimited2api</h1>
            <p>管理上游 Key、对外代理 Key 与请求日志</p>
          </div>
        </div>
        <label>
          用户名
          <input value={username} onChange={e => setUsername(e.target.value)} autoComplete="username" />
        </label>
        <label>
          密码
          <input type="password" value={password} onChange={e => setPassword(e.target.value)} autoComplete="current-password" />
        </label>
        {error && <div className="alert error">{error}</div>}
        <button className="primary full" type="submit">
          <LockKeyhole size={17} />登录
        </button>
        <p style={{ marginTop: 14, fontSize: 12 }}>
          默认账号 admin / admin123，首次登录后请尽快修改密码。
        </p>
      </form>
    </div>
  );
}

function App() {
  const [authed, setAuthed] = useState(Boolean(api.getToken()));
  const [config, setConfig] = useState<AdminConfig>(emptyConfig);
  const [stats, setStats] = useState<StatsResponse | null>(null);
  const [loading, setLoading] = useState(Boolean(api.getToken()));

  async function load() {
    setLoading(true);
    try {
      const [cfg, st] = await Promise.all([
        api.getConfig(),
        api.getStats().catch(() => null),
      ]);
      setConfig(cfg);
      setStats(st);
      setAuthed(true);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (!api.getToken()) return;
    load().catch(() => {
      api.clearToken();
      setAuthed(false);
      setLoading(false);
    });
  }, []);

  if (loading) return <div className="loading">加载中...</div>;
  if (!authed) return <Login onLogin={load} />;
  return (
    <Layout
      config={config}
      stats={stats}
      setConfig={setConfig}
      refresh={load}
      logout={() => {
        api.logout().finally(() => setAuthed(false));
      }}
    />
  );
}

function Layout({
  config,
  stats,
  setConfig,
  refresh,
  logout,
}: {
  config: AdminConfig;
  stats: StatsResponse | null;
  setConfig: (cfg: AdminConfig) => void;
  refresh: () => Promise<void>;
  logout: () => void;
}) {
  const [page, setPage] = useState<Page>('dashboard');
  const [toast, setToast] = useState('');

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(''), 2500);
    return () => window.clearTimeout(t);
  }, [toast]);

  const nav = [
    ['dashboard', LayoutDashboard, '仪表盘'],
    ['upstream', KeyRound, '上游 Key'],
    ['access', PlugZap, '对外代理 Key'],
    ['logs', ScrollText, '请求日志'],
    ['settings', SettingsIcon, '运行配置'],
    ['security', LockKeyhole, '账号安全'],
  ] as const;

  return (
    <div className="app-shell">
      {toast && <button className="toast" onClick={() => setToast('')}>{toast}</button>}
      <aside>
        <div className="side-title">
          <Shield size={24} />
          <span>unlimited2api</span>
        </div>
        <nav>
          {nav.map(([id, Icon, label]) => (
            <button key={id} className={page === id ? 'active' : ''} onClick={() => setPage(id)}>
              <Icon size={18} />
              {label}
            </button>
          ))}
        </nav>
        <div className="side-user">
          <strong>{config.admin.username}</strong>
          <span>管理员</span>
          <button onClick={logout}>
            <LogOut size={17} />退出登录
          </button>
        </div>
      </aside>
      <main>
        <div className="page-title">
          <div>
            <Activity size={24} />
            <div>
              <h1>{nav.find(item => item[0] === page)?.[2]}</h1>
              <p>OpenAI / Anthropic / Responses 兼容代理</p>
            </div>
          </div>
          <div className="table-actions">
            <button className="ghost" onClick={() => refresh().catch((err: any) => setToast(err.message))}>
              <RefreshCw size={16} />刷新
            </button>
          </div>
        </div>

        {config.admin.using_default_password && (
          <div className="alert warn banner">
            <strong>当前使用默认密码 admin123，</strong>请前往「账号安全」修改。
          </div>
        )}

        {page === 'dashboard' && <Dashboard config={config} stats={stats} />}
        {page === 'upstream' && <UpstreamPage config={config} setConfig={setConfig} setToast={setToast} />}
        {page === 'access' && <AccessPage config={config} setConfig={setConfig} setToast={setToast} />}
        {page === 'logs' && <LogsPage setToast={setToast} />}
        {page === 'settings' && <SettingsPage config={config} setConfig={setConfig} setToast={setToast} />}
        {page === 'security' && <SecurityPage setToast={setToast} />}
      </main>
    </div>
  );
}

function Dashboard({ config, stats }: { config: AdminConfig; stats: StatsResponse | null }) {
  const baseUrl = `${window.location.origin}/v1`;
  return (
    <>
      <div className="cards">
        <div className={`card ${stats && stats.total_requests > 0 ? 'ok' : ''}`}>
          <span><Gauge size={18} />24h 请求</span>
          <strong>{stats?.total_requests ?? '-'}</strong>
        </div>
        <div className={`card ${stats && stats.success_rate >= 0.95 ? 'ok' : stats && stats.success_rate < 0.8 ? 'bad' : 'warn'}`}>
          <span><Activity size={18} />成功率</span>
          <strong>{stats ? `${(stats.success_rate * 100).toFixed(1)}%` : '-'}</strong>
        </div>
        <div className="card">
          <span><Clock size={18} />平均延迟</span>
          <strong>{stats ? fmtDuration(Math.round(stats.avg_latency_ms)) : '-'}</strong>
        </div>
        <div className="card">
          <span><ListChecks size={18} />24h Tokens</span>
          <strong>{stats?.total_tokens ?? '-'}</strong>
        </div>
      </div>
      <div className="cards">
        <div className="card">
          <span><KeyRound size={18} />上游 Key</span>
          <strong>{stats?.upstream_keys ?? config.upstream_keys.count}</strong>
        </div>
        <div className={`card ${stats && stats.upstream_cooling > 0 ? 'warn' : 'ok'}`}>
          <span><AlertTriangle size={18} />冷却中</span>
          <strong>{stats?.upstream_cooling ?? 0}</strong>
        </div>
        <div className="card">
          <span><Shield size={18} />代理 Key</span>
          <strong>{stats?.proxy_keys ?? config.proxy_keys.count}</strong>
        </div>
        <div className="card">
          <span><Server size={18} />代理鉴权</span>
          <strong>{config.settings.proxy_auth_enabled ? '已开启' : '关闭'}</strong>
        </div>
      </div>
      <div className="grid-two">
        <section className="panel">
          <div className="toolbar">
            <h2>客户端接入</h2>
            <span className="chip ok">OpenAI 兼容</span>
          </div>
          <div className="info-row">
            <span>API 地址</span>
            <code>{baseUrl}</code>
            <CopyButton value={baseUrl} />
          </div>
          <div className="info-row">
            <span>上游地址</span>
            <code>{config.settings.upstream_base_url}</code>
            <span />
          </div>
          <div className="info-row">
            <span>数据目录</span>
            <code>{config.service.data_dir}</code>
            <span />
          </div>
        </section>
        <section className="panel">
          <div className="toolbar">
            <h2>OpenAI 客户端示例</h2>
            <CopyButton value={`OPENAI_BASE_URL=${baseUrl}\nOPENAI_API_KEY=<your proxy key>`} />
          </div>
          <pre>{`OPENAI_BASE_URL=${baseUrl}
OPENAI_API_KEY=<your proxy key>

# Chat
curl ${baseUrl}/chat/completions \\
  -H "Authorization: Bearer <your proxy key>" \\
  -H "Content-Type: application/json" \\
  -d '{"model":"gpt-4o","messages":[{"role":"user","content":"hi"}]}'`}</pre>
        </section>
      </div>
    </>
  );
}

type PageProps = {
  config: AdminConfig;
  setConfig: (cfg: AdminConfig) => void;
  setToast: (s: string) => void;
};

function UpstreamPage({ config, setConfig, setToast }: PageProps) {
  const [newValue, setNewValue] = useState('');
  const [newLabel, setNewLabel] = useState('');
  const [busyId, setBusyId] = useState<number | null>(null);

  async function add() {
    const v = newValue.trim();
    if (!v) {
      setToast('请输入上游 API Key');
      return;
    }
    try {
      const cfg = await api.addUpstreamKey(v, newLabel.trim() || undefined);
      setConfig(cfg);
      setNewValue('');
      setNewLabel('');
      setToast('上游 Key 已添加');
    } catch (err: any) {
      setToast(err.message);
    }
  }

  async function toggle(item: UpstreamKeyView) {
    try {
      const cfg = await api.updateUpstreamKey(item.id, { enabled: !item.enabled });
      setConfig(cfg);
    } catch (err: any) {
      setToast(err.message);
    }
  }

  async function resetCooldown(item: UpstreamKeyView) {
    try {
      const cfg = await api.updateUpstreamKey(item.id, { reset_cooldown: true });
      setConfig(cfg);
      setToast('冷却已重置');
    } catch (err: any) {
      setToast(err.message);
    }
  }

  async function remove(item: UpstreamKeyView) {
    if (!window.confirm(`确认删除上游 Key ${item.masked} ?`)) return;
    try {
      const cfg = await api.deleteUpstreamKey(item.id);
      setConfig(cfg);
      setToast('上游 Key 已删除');
    } catch (err: any) {
      setToast(err.message);
    }
  }

  async function test(item: UpstreamKeyView) {
    setBusyId(item.id);
    try {
      const r = await api.testUpstreamKey(item.id);
      setToast(`${item.masked}: ${r.detail} (HTTP ${r.status_code || '-'})`);
    } catch (err: any) {
      setToast(err.message);
    } finally {
      setBusyId(null);
    }
  }

  const now = Date.now() / 1000;
  return (
    <>
      <section className="panel">
        <div className="toolbar">
          <h2>上游 Key 列表</h2>
          <span className="chip">{config.upstream_keys.count} 个</span>
        </div>
        {config.upstream_keys.items.length === 0 ? (
          <div className="empty">尚未配置上游 Key。轮询 + 失败重试需要至少 1 个启用中的 Key。</div>
        ) : (
          <div className="key-list">
            {config.upstream_keys.items.map(item => {
              const cooling = item.cooldown_until && item.cooldown_until > now;
              return (
                <div className="key-item" key={item.id}>
                  <div>
                    <code>{item.masked}</code>
                    <div className="meta">
                      <span className={`chip ${item.enabled ? 'ok' : 'muted'}`}>
                        {item.enabled ? '启用' : '已禁用'}
                      </span>
                      {item.label && <span className="chip muted">{item.label}</span>}
                      <span>失败 {item.fail_count}</span>
                      {cooling && (
                        <span className="chip warn">
                          冷却至 {fmtTime(item.cooldown_until)}
                        </span>
                      )}
                      <span>上次使用 {fmtTime(item.last_used_at)}</span>
                    </div>
                    {item.last_error && (
                      <div style={{ marginTop: 6, color: '#fca5a5', fontSize: 12 }}>
                        {item.last_error}
                      </div>
                    )}
                  </div>
                  <div className="table-actions">
                    <button className="ghost" disabled={busyId === item.id} onClick={() => test(item)}>
                      <Sparkles size={15} />测试
                    </button>
                    <button className="ghost" onClick={() => toggle(item)}>
                      {item.enabled ? <EyeOff size={15} /> : <Eye size={15} />}
                      {item.enabled ? '禁用' : '启用'}
                    </button>
                    {cooling && (
                      <button className="ghost" onClick={() => resetCooldown(item)}>
                        <RefreshCw size={15} />重置冷却
                      </button>
                    )}
                    <button className="ghost danger" onClick={() => remove(item)}>
                      <Trash2 size={15} />删除
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      <section className="panel">
        <h2 style={{ marginBottom: 14 }}>添加上游 Key</h2>
        <div className="form-grid">
          <label>
            API Key
            <input value={newValue} onChange={e => setNewValue(e.target.value)} placeholder="ua_..." autoComplete="off" />
          </label>
          <label>
            备注 (可选)
            <input value={newLabel} onChange={e => setNewLabel(e.target.value)} placeholder="例如：账号 A" autoComplete="off" />
          </label>
        </div>
        <button className="primary" onClick={add}>
          <Save size={16} />添加
        </button>
      </section>
    </>
  );
}

function AccessPage({ config, setConfig, setToast }: PageProps) {
  const [newValue, setNewValue] = useState('');
  const [newLabel, setNewLabel] = useState('');

  async function generate() {
    try {
      const r = await api.generateProxyKey();
      setConfig(r);
      setToast(`已生成代理 Key：${r.key}`);
    } catch (err: any) {
      setToast(err.message);
    }
  }

  async function add() {
    try {
      const cfg = await api.addProxyKey(newValue.trim() || undefined, newLabel.trim() || undefined);
      setConfig(cfg);
      setNewValue('');
      setNewLabel('');
      setToast('代理 Key 已添加');
    } catch (err: any) {
      setToast(err.message);
    }
  }

  async function toggle(item: ProxyKeyView) {
    try {
      const cfg = await api.updateProxyKey(item.id, { enabled: !item.enabled });
      setConfig(cfg);
    } catch (err: any) {
      setToast(err.message);
    }
  }

  async function remove(item: ProxyKeyView) {
    if (!window.confirm(`确认删除代理 Key ${item.masked} ?`)) return;
    try {
      const cfg = await api.deleteProxyKey(item.id);
      setConfig(cfg);
      setToast('代理 Key 已删除');
    } catch (err: any) {
      setToast(err.message);
    }
  }

  return (
    <>
      <section className="panel">
        <div className="toolbar">
          <h2>对外代理 Key 列表</h2>
          <div className="table-actions">
            <button className="primary" onClick={generate}>
              <WandSparkles size={16} />随机生成
            </button>
          </div>
        </div>
        <p style={{ marginBottom: 14 }}>
          客户端使用这些 Key 鉴权，任选其一即可。轮询策略由后端的上游 Key 控制。
        </p>
        {config.proxy_keys.items.length === 0 ? (
          <div className="empty">尚未配置代理 Key。点击「随机生成」创建一个。</div>
        ) : (
          <div className="key-list">
            {config.proxy_keys.items.map(item => (
              <div className="key-item" key={item.id}>
                <div>
                  <code>{item.key_value}</code>
                  <div className="meta">
                    <span className={`chip ${item.enabled ? 'ok' : 'muted'}`}>
                      {item.enabled ? '启用' : '已禁用'}
                    </span>
                    {item.label && <span className="chip muted">{item.label}</span>}
                    <span>创建 {fmtTime(item.created_at)}</span>
                    <span>上次使用 {fmtTime(item.last_used_at)}</span>
                  </div>
                </div>
                <div className="table-actions">
                  <CopyButton value={item.key_value} />
                  <button className="ghost" onClick={() => toggle(item)}>
                    {item.enabled ? <EyeOff size={15} /> : <Eye size={15} />}
                    {item.enabled ? '禁用' : '启用'}
                  </button>
                  <button className="ghost danger" onClick={() => remove(item)}>
                    <Trash2 size={15} />删除
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="panel">
        <h2 style={{ marginBottom: 14 }}>手动添加代理 Key</h2>
        <div className="form-grid">
          <label>
            Key (留空则自动生成)
            <input value={newValue} onChange={e => setNewValue(e.target.value)} placeholder="sk-..." autoComplete="off" />
          </label>
          <label>
            备注 (可选)
            <input value={newLabel} onChange={e => setNewLabel(e.target.value)} placeholder="例如：移动端" autoComplete="off" />
          </label>
        </div>
        <button className="primary" onClick={add}>
          <Save size={16} />添加
        </button>
      </section>
    </>
  );
}

function LogsPage({ setToast }: { setToast: (s: string) => void }) {
  const [items, setItems] = useState<RequestLog[]>([]);
  const [total, setTotal] = useState(0);
  const [limit] = useState(50);
  const [offset, setOffset] = useState(0);
  const [endpoint, setEndpoint] = useState('');
  const [status, setStatus] = useState('');
  const [q, setQ] = useState('');
  const [endpoints, setEndpoints] = useState<string[]>([]);
  const [expanded, setExpanded] = useState<number | null>(null);

  async function reload() {
    try {
      const r = await api.getLogs({ limit, offset, endpoint: endpoint || undefined, status: status || undefined, q: q || undefined });
      setItems(r.items);
      setTotal(r.total);
      setEndpoints(r.endpoints);
    } catch (err: any) {
      setToast(err.message);
    }
  }

  useEffect(() => {
    reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [offset, endpoint, status]);

  return (
    <>
      <section className="panel">
        <div className="toolbar">
          <h2>请求日志</h2>
          <div className="table-actions">
            <button className="ghost" onClick={reload}>
              <RefreshCw size={16} />刷新
            </button>
            <button
              className="ghost"
              onClick={async () => {
                if (!window.confirm('确认按保留策略清理过期日志？')) return;
                try {
                  const r = await api.pruneLogs();
                  setToast(`已清理 ${r.removed} 条`);
                  reload();
                } catch (err: any) {
                  setToast(err.message);
                }
              }}
            >
              <Trash2 size={16} />清理过期
            </button>
          </div>
        </div>

        <div className="filters">
          <label>
            Endpoint
            <select value={endpoint} onChange={e => { setEndpoint(e.target.value); setOffset(0); }}>
              <option value="">全部</option>
              {endpoints.map(ep => (
                <option key={ep} value={ep}>{ep}</option>
              ))}
            </select>
          </label>
          <label>
            状态
            <select value={status} onChange={e => { setStatus(e.target.value); setOffset(0); }}>
              <option value="">全部</option>
              <option value="success">2xx 成功</option>
              <option value="client_error">4xx 客户端错误</option>
              <option value="server_error">5xx 服务端错误</option>
            </select>
          </label>
          <label>
            关键字
            <input value={q} onChange={e => setQ(e.target.value)} placeholder="model / IP / error" />
          </label>
          <label>
            &nbsp;
            <button className="primary" onClick={() => { setOffset(0); reload(); }}>
              <Sparkles size={15} />搜索
            </button>
          </label>
        </div>

        {items.length === 0 ? (
          <div className="empty">暂无符合条件的日志</div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="logs">
              <thead>
                <tr>
                  <th>时间</th>
                  <th>Endpoint</th>
                  <th>Model</th>
                  <th>状态</th>
                  <th>延迟</th>
                  <th>上游 Key</th>
                  <th>代理 Key</th>
                  <th>Tokens</th>
                  <th>重试</th>
                </tr>
              </thead>
              <tbody>
                {items.map(log => (
                  <React.Fragment key={log.id}>
                    <tr
                      className={log.status_code >= 500 ? 'row-error' : ''}
                      style={{ cursor: log.error ? 'pointer' : 'default' }}
                      onClick={() => log.error && setExpanded(expanded === log.id ? null : log.id)}
                    >
                      <td>{fmtTime(log.ts)}</td>
                      <td><code style={{ display: 'inline', background: 'transparent', padding: 0 }}>{log.endpoint}</code></td>
                      <td>{log.model || '-'}</td>
                      <td><StatusPill code={log.status_code} /></td>
                      <td>{fmtDuration(log.duration_ms)}</td>
                      <td>{log.upstream_key_label || '-'}</td>
                      <td>{log.proxy_key_label || '-'}</td>
                      <td>{log.total_tokens ?? '-'}</td>
                      <td>{log.upstream_retries || 0}</td>
                    </tr>
                    {expanded === log.id && log.error && (
                      <tr className="row-error">
                        <td colSpan={9} style={{ whiteSpace: 'pre-wrap' }}>
                          {log.error}
                        </td>
                      </tr>
                    )}
                  </React.Fragment>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <div className="pager">
          <span style={{ color: '#94a3b8' }}>共 {total} 条</span>
          <div className="table-actions">
            <button
              className="ghost"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - limit))}
            >
              上一页
            </button>
            <span style={{ color: '#94a3b8' }}>
              {offset + 1} - {Math.min(offset + limit, total)}
            </span>
            <button
              className="ghost"
              disabled={offset + limit >= total}
              onClick={() => setOffset(offset + limit)}
            >
              下一页
            </button>
          </div>
        </div>
      </section>
    </>
  );
}

function SettingsPage({ config, setConfig, setToast }: PageProps) {
  const [proxyAuth, setProxyAuth] = useState(config.settings.proxy_auth_enabled);
  const [retention, setRetention] = useState(String(config.settings.log_retention_days));
  const [defaultLabel, setDefaultLabel] = useState(config.settings.default_upstream_label);

  useEffect(() => {
    setProxyAuth(config.settings.proxy_auth_enabled);
    setRetention(String(config.settings.log_retention_days));
    setDefaultLabel(config.settings.default_upstream_label);
  }, [config]);

  async function save() {
    try {
      const r = await api.updateSettings({
        proxy_auth_enabled: proxyAuth,
        log_retention_days: Number(retention),
        default_upstream_label: defaultLabel,
      });
      // refresh config so header card updates
      const cfg = await api.getConfig();
      setConfig(cfg);
      setToast(`运行配置已保存 (proxy_auth=${r.proxy_auth_enabled})`);
    } catch (err: any) {
      setToast(err.message);
    }
  }

  return (
    <section className="panel narrow">
      <h2>运行配置</h2>
      <div className="info-row">
        <span>上游地址</span>
        <code>{config.settings.upstream_base_url}</code>
        <span style={{ color: '#94a3b8', fontSize: 12 }}>来自 .env</span>
      </div>
      <div className="info-row">
        <span>请求超时</span>
        <code>{config.settings.request_timeout_seconds} s</code>
        <span style={{ color: '#94a3b8', fontSize: 12 }}>来自 .env</span>
      </div>

      <label className="check" style={{ marginTop: 14 }}>
        <label className="toggle">
          <input type="checkbox" checked={proxyAuth} onChange={e => setProxyAuth(e.target.checked)} />
          <span className="slider" />
        </label>
        <span>开启代理 Key 鉴权（关闭后客户端可任意调用，仅用于内网调试）</span>
      </label>

      <label>
        日志保留天数
        <input value={retention} onChange={e => setRetention(e.target.value)} type="number" min={1} />
      </label>
      <label>
        默认上游 Key 备注（可选，仅展示用）
        <input value={defaultLabel} onChange={e => setDefaultLabel(e.target.value)} placeholder="例如：主账号" />
      </label>

      <button className="primary" onClick={save}>
        <Save size={16} />保存配置
      </button>
    </section>
  );
}

function SecurityPage({ setToast }: { setToast: (s: string) => void }) {
  const [oldPwd, setOldPwd] = useState('');
  const [newPwd, setNewPwd] = useState('');
  const [confirmPwd, setConfirmPwd] = useState('');

  async function save() {
    if (newPwd.length < 8) {
      setToast('新密码至少 8 个字符');
      return;
    }
    if (newPwd !== confirmPwd) {
      setToast('两次输入的新密码不一致');
      return;
    }
    try {
      await api.changePassword(oldPwd, newPwd);
      setToast('密码已修改');
      setOldPwd('');
      setNewPwd('');
      setConfirmPwd('');
    } catch (err: any) {
      setToast(err.message);
    }
  }

  return (
    <section className="panel narrow">
      <div className="toolbar">
        <h2>修改管理员密码</h2>
        <span className="chip warn">建议立即修改默认密码</span>
      </div>
      <label>
        当前密码
        <input type="password" value={oldPwd} onChange={e => setOldPwd(e.target.value)} autoComplete="current-password" />
      </label>
      <label>
        新密码（至少 8 位）
        <input type="password" value={newPwd} onChange={e => setNewPwd(e.target.value)} autoComplete="new-password" />
      </label>
      <label>
        确认新密码
        <input type="password" value={confirmPwd} onChange={e => setConfirmPwd(e.target.value)} autoComplete="new-password" />
      </label>
      <button className="primary" onClick={save}>
        <LockKeyhole size={16} />保存新密码
      </button>
    </section>
  );
}

createRoot(document.getElementById('root')!).render(<App />);

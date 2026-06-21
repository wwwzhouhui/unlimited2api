# unlimited2api

OpenAI / Anthropic 兼容 API 转发网关，将 `unlimited.surf` 上游服务转换为标准兼容接口，附带 Web 管理端。

[![License](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/wwwzhouhui/unlimited2api/blob/main/LICENSE)
[![Docker](https://img.shields.io/badge/docker-ready-brightgreen.svg)](https://hub.docker.com/r/wwwzhouhui569/unlimited2api)
[![Python](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-green.svg)](https://fastapi.tiangolo.com/)

## 功能清单

| 功能 | 说明 |
|------|------|
| OpenAI 兼容 | `/v1/chat/completions`、`/v1/responses`、`/v1/models`、`/v1/files` |
| Anthropic 兼容 | `/v1/messages`、`/anthropic/v1/messages`、`/anthropic/v1/models` |
| 上游原始代理 | `/api/*` 路径直接透传 |
| Web Search / Merge AI | `/api/search`、`/api/merge` 可通过原始代理使用 |
| 文件提取 | `/v1/files` 转发到上游 `/api/attachments/extract` |
| SSE 流式响应 | 完整支持流式转发 |
| Web 管理界面 | 可视化管理上游 Key、代理 Key、请求日志 |
| 多上游 Key 轮询 | 自动轮询 + 失败重试（429/5xx 指数退避冷却） |
| 多代理 Key 管理 | 灵活生成/增删对外提供给客户端的 API Key |
| 请求日志 | 元数据级记录（时间、endpoint、model、状态码、延迟、token 数等） |
| Docker 部署 | 支持 Docker Compose 一键启动，数据持久化 |

## 快速开始

### Docker Compose（推荐）

```bash
cp .env.example .env          # 编辑 .env 填写配置
docker compose up -d           # 拉取镜像并启动
```

访问 `http://localhost:8000/admin/` 进入管理端。

默认账号 `admin` / `admin123`，首次登录后请尽快修改密码。

数据持久化通过 Docker Volume `unlimited2api-data`，SQLite 数据库存储在容器内 `/app/data/app.db`。

常用命令：

```bash
docker compose logs -f         # 查看日志
docker compose down            # 停止
docker compose pull            # 更新镜像
docker compose up -d           # 重新启动（使用新镜像）
```

### Docker 手动运行

```bash
docker run -d \
  --name unlimited2api \
  -p 8000:8000 \
  -v unlimited2api-data:/app/data \
  -e UNLIMITED_SURF_API_KEY=你的上游key \
  -e SECRET_KEY=一个随机字符串 \
  wwwzhouhui569/unlimited2api:latest
```

### 本地开发

```bash
python -m venv .venv
.venv\Scripts\activate       # Windows
# source .venv/bin/activate  # Linux/macOS
pip install -e .[dev]
cp .env.example .env         # 编辑 .env
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

## 管理界面

启动后访问 `http://localhost:8000/admin/` 进入管理端。

默认账号：`admin` / `admin123`（首次登录后请尽快修改密码）。

| 页面 | 功能 |
|------|------|
| **仪表盘** | 24h 请求量、成功率、平均延迟、Key 统计、客户端接入示例 |
| **上游 Key** | 增删/启禁/测试/重置冷却，查看失败计数和冷却倒计时 |
| **对外代理 Key** | 随机生成 `sk-u2a-xxx` 或手动添加，客户端任选其一鉴权 |
| **请求日志** | 按 endpoint / 状态码 / 关键字筛选，分页浏览，点击展开错误详情 |
| **运行配置** | 代理鉴权开关、日志保留天数 |
| **账号安全** | 修改管理员密码，默认密码警告 |

### 前端开发模式

```bash
cd admin-ui
npm install
npm run dev    # 访问 http://localhost:5173/admin/
```

Vite 自动代理 `/admin/api`、`/v1`、`/health` 到后端 `:8000`。

### 前端构建

```bash
cd admin-ui
npm install
npm run build  # 产物输出到 ../admin-static/
```

构建后 `uvicorn` 自动在 `/admin/` 路径下托管静态资源。需要 Node.js 18+。

Docker 镜像已包含前端构建步骤，无需单独构建。

## 环境变量

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `UPSTREAM_BASE_URL` | 上游服务地址 | `https://unlimited.surf` |
| `UNLIMITED_SURF_API_KEY` | 上游 API Key（首次启动迁移到 SQLite） | - |
| `WORKER_API_KEY` | 对外代理 Key（首次启动迁移到 SQLite） | - |
| `REQUEST_TIMEOUT_SECONDS` | 上游请求超时（秒） | `120` |
| `CORS_ALLOW_ORIGINS` | CORS 允许的源，逗号分隔 | `*` |
| `DATA_DIR` | SQLite 数据目录 | `data` |
| `SECRET_KEY` | Admin token 签名密钥，**务必修改** | `change-this-to-a-random-string` |
| `ADMIN_TOKEN_TTL_SECONDS` | Admin 登录 token 有效期（秒） | `3600` |
| `LOG_RETENTION_DAYS` | 请求日志保留天数 | `30` |
| `PORT` | 服务端口（Docker Compose 使用） | `8000` |

**说明**：`.env` 中的 `UNLIMITED_SURF_API_KEY` 和 `WORKER_API_KEY` 仅在首次启动时自动迁移到 SQLite 数据库，之后通过管理端管理。`UPSTREAM_BASE_URL`、`CORS_ALLOW_ORIGINS`、`REQUEST_TIMEOUT_SECONDS` 继续从 `.env` 读取。

## API 端点

### 代理接口

| 路径 | 说明 |
|------|------|
| `GET /health` | 健康检查 |
| `GET /v1/models` | 模型列表（OpenAI 格式） |
| `POST /v1/chat/completions` | Chat Completions（OpenAI 格式） |
| `POST /v1/responses` | Responses API（OpenAI 格式） |
| `POST /v1/messages` | Messages API（Anthropic 格式） |
| `GET /anthropic/v1/models` | 模型列表（Anthropic 格式） |
| `POST /anthropic/v1/messages` | Messages API（Anthropic 路径） |
| `POST /v1/files` | 文件提取 |
| `/api/{path}` | 上游原始代理 |

### 管理接口

所有管理接口前缀 `/admin/api`，除 `POST /login` 外需 `Authorization: Bearer <token>`。

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/login` | 管理员登录，返回 token |
| POST | `/logout` | 退出登录 |
| GET | `/config` | 完整配置（Key 掩码展示） |
| GET | `/upstream-keys` | 上游 Key 列表（掩码） |
| POST | `/upstream-keys` | 添加上游 Key |
| PATCH | `/upstream-keys/{id}` | 更新（启禁/标签/重置冷却） |
| DELETE | `/upstream-keys/{id}` | 删除上游 Key |
| POST | `/upstream-keys/{id}/test` | 测试上游 Key 连通性 |
| GET | `/proxy-keys` | 代理 Key 列表（明文） |
| POST | `/proxy-keys` | 添加代理 Key（留空自动生成） |
| POST | `/proxy-keys/generate` | 随机生成代理 Key |
| PATCH | `/proxy-keys/{id}` | 更新（启禁/标签） |
| DELETE | `/proxy-keys/{id}` | 删除代理 Key |
| GET/PUT | `/settings` | 运行配置 |
| PUT | `/password` | 修改管理员密码 |
| GET | `/logs` | 请求日志（分页+筛选） |
| GET | `/stats` | 24h 统计汇总 |
| POST | `/logs/prune` | 清理过期日志 |

## 验证

```bash
# 健康检查
curl http://localhost:8000/health

# 使用代理 Key 请求
curl http://localhost:8000/v1/models \
  -H "Authorization: Bearer <proxy-key>"

curl http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer <proxy-key>" \
  -H "Content-Type: application/json" \
  -d '{"model":"gpt-4o-mini","messages":[{"role":"user","content":"hi"}]}'
```

## 项目结构

```
unlimited2api/
├── app/                          # 后端 Python 模块
│   ├── main.py                   # FastAPI 入口 + 路由
│   ├── config.py                 # pydantic-settings 配置
│   ├── auth.py                   # 客户端鉴权 + 上游 Key 获取
│   ├── upstream.py               # 上游 HTTP 通信 + 重试逻辑
│   ├── compat.py                 # OpenAI/Anthropic 响应格式转换
│   ├── db.py                     # SQLite 连接 + Schema 引导
│   ├── store.py                  # 数据访问层（CRUD）
│   ├── security.py               # 密码哈希 + Admin Token
│   ├── key_rotation.py           # 上游 Key 轮询 + 冷却管理
│   ├── admin.py                  # 管理 API 路由
│   ├── admin_auth.py             # 管理端鉴权依赖
│   ├── logging_middleware.py     # ASGI 请求日志中间件
│   └── request_context.py        # ContextVar 请求上下文
├── admin-ui/                     # React 前端源码
│   ├── src/
│   │   ├── api.ts                # API 调用 + 类型定义
│   │   ├── main.tsx              # 页面组件
│   │   └── style.css             # 深色主题样式
│   ├── package.json
│   ├── vite.config.ts
│   └── tsconfig.json
├── admin-static/                 # 前端构建产物（gitignore）
├── data/                         # SQLite 数据库（gitignore）
├── tests/                        # 测试套件
├── Dockerfile                    # 多阶段构建（Node + Python）
├── docker-compose.yml            # Docker Compose 编排
├── .env.example                  # 环境变量模板
└── pyproject.toml                # Python 项目配置
```

## 技术栈

| 技术 | 版本 | 用途 |
|------|------|------|
| Python | 3.10+ | 后端运行时 |
| FastAPI | 0.115+ | Web 框架 |
| httpx | 0.28+ | 异步 HTTP 客户端 |
| SQLite | WAL 模式 | 数据持久化 |
| pydantic-settings | 2.x | 配置管理 |
| React | 18 | 管理端前端 |
| TypeScript | 5.x | 前端类型安全 |
| Vite | 5.x | 前端构建工具 |
| lucide-react | latest | 图标库 |
| Docker | - | 容器化部署 |

## 常见问题

<details>
<summary>启动后访问管理端提示登录失败？</summary>

默认账号 `admin` / `admin123`，请确认未修改过密码。如果忘记密码，删除 `data/app.db` 重新启动会重置为默认账号。

</details>

<details>
<summary>如何添加多个上游 Key？</summary>

登录管理端 → 上游 Key 页面 → 点击"添加"，输入上游 API Key 和可选标签。系统会自动轮询所有启用的 Key，失败时自动切换到下一个。

</details>

<details>
<summary>上游 Key 返回 429 怎么办？</summary>

系统会自动对 429/5xx 的 Key 进行指数退避冷却（5s → 10s → 20s → ...，最长 60s），冷却期间跳过该 Key，尝试其他可用 Key。如果所有 Key 都冷却中，返回 503。

</details>

<details>
<summary>`.env` 中的 Key 和管理端中的 Key 是什么关系？</summary>

`.env` 中的 `UNLIMITED_SURF_API_KEY` 和 `WORKER_API_KEY` 仅在首次启动时迁移到 SQLite，之后完全通过管理端管理。已迁移后修改 `.env` 不会生效。

</details>

<details>
<summary>数据如何持久化？</summary>

Docker 部署使用 `unlimited2api-data` 命名卷挂载到 `/app/data`，所有数据（SQLite 数据库）保存在卷中，容器重建不会丢失。本地开发数据存储在 `data/` 目录。

</details>

<details>
<summary>如何更新到最新版本？</summary>

Docker Compose 部署：`docker compose pull && docker compose up -d`。本地开发：`git pull` 后重新安装依赖。

</details>

## 技术交流群

欢迎加入技术交流群，分享使用心得和反馈问题：

![技术交流群](https://mypicture-1258720957.cos.ap-nanjing.myqcloud.com/Obsidian/20260621001813_308_6.jpg)

## 作者联系

- **微信**: laohaibao2025
- **邮箱**: 75271002@qq.com

![微信二维码](https://mypicture-1258720957.cos.ap-nanjing.myqcloud.com/Obsidian/Screenshot_20260123_095617_com.tencent.mm.jpg)

## 打赏

如果这个项目对你有帮助，欢迎请我喝杯咖啡 ☕

**微信支付**

![微信支付](https://mypicture-1258720957.cos.ap-nanjing.myqcloud.com/Obsidian/image-20250914152855543.png)

## 版本历史

| 版本 | 日期 | 更新内容 |
|------|------|----------|
| v0.2.0 | 2026-06 | 新增 Web 管理界面（上游 Key/代理 Key/请求日志/仪表盘/设置/安全）；多上游 Key 轮询 + 失败重试；多代理 Key 管理；请求日志记录；Docker 部署支持 |
| v0.1.0 | 2026-05 | 初始版本，OpenAI/Anthropic 兼容 API 转发，SSE 流式响应，单 Key 配置 |

## Star History

如果觉得项目不错，欢迎点个 Star ⭐

[![Star History Chart](https://api.star-history.com/svg?repos=wwwzhouhui/unlimited2api&type=Date)]

## License

MIT

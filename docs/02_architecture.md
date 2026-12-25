# 02 · 模块与请求生命周期

单个 Uvicorn worker 运行 FastAPI。管理员 CLI 在独立进程中复用业务代码、配置和数据库。池中只有几十把 Key，按请求从 SQLite 取候选，避免在 CLI 和服务之间维护两套状态。

## 计划目录

```text
src/apirouter/
  __init__.py  __main__.py  main.py
  api/         routes.py  dependencies.py  errors.py
  cli/         main.py  keys.py  accounts.py  users.py  tokens.py  usage.py
  core/        config.py  security.py  logging.py  exceptions.py
  services/    gateway.py  auth.py  keys.py  accounts.py  usage.py  resources.py
  routing/     base.py  sequential.py
  providers/   base.py  registry.py
    openai/    provider.py  endpoints.py  errors.py  usage.py  admin.py
  transport/   client.py  streaming.py
  db/          engine.py  repositories.py  models.py
  tasks/       sync.py  maintenance.py
config/        config.example.yaml  users.example.yaml
migrations/    001_initial.sql
tests/         unit/  integration/  fixtures/  live/
docs/
pyproject.toml  requirements.txt
```

目录按功能逐步创建。`main.py` 组装依赖和应用生命周期。`pyproject.toml` 声明包、CLI 入口、pytest 和 Ruff 设置。依赖清单由 `requirements.txt` 维护。

## 依赖边界

| 用途 | 首版选择 |
|---|---|
| 运行与传输 | Python 3.12、FastAPI、Uvicorn、HTTPX（含 SOCKS 支持）、python-multipart |
| 数据与配置 | 标准库 sqlite3、Pydantic、ruamel.yaml、cryptography |
| 运维与定时工作 | Typer、Rich、标准库 logging 与 asyncio |
| 开发与测试 | pytest、pytest-asyncio、HTTPX MockTransport 或 respx、Ruff |

Conda 管理解释器，requirements.txt 记录依赖。OpenAI SDK 用于客户端兼容性测试，转发服务直接使用 HTTPX。

## 谁调用谁

```mermaid
flowchart TD
    API[FastAPI 路由] --> G[GatewayService]
    CLI[Typer 命令] --> S[账户、认证、Key、资源、用量服务]
    T[后台任务] --> S
    G --> S
    G --> R[候选过滤与 RoutingStrategy]
    G --> P[Provider 注册表]
    G --> H[HTTPX Transport]
    S --> D[Repositories]
    D --> DB[(sqlite3)]
    S --> C[配置与凭据组件]
    T --> A[AdminProvider]
    A --> H
```

| 所有者 | 输入与输出 | 责任边界 |
|---|---|---|
| `api`、`cli` | HTTP 请求或命令 → 服务调用 → 结果 | 入口校验、状态码、终端展示。SQL 和供应商规则集中到下层 |
| `AuthService` | Bearer → 稳定用户 ID、Token ID | 查摘要、撤销与到期状态，再查当前 YAML 用户快照 |
| `GatewayService` | 已认证上下文、原始请求 → 响应或流 | 组织选钥、发送、清理和终态写入。只有这里发起业务传输 |
| `KeyService`、`ResourceService` | 路由上下文 → 候选和绑定 | 从数据库查资格，按所有者约束历史资源 |
| `RoutingStrategy` | 非空候选和上下文 → 一把 Key 的引用 | 纯选择函数，不接触密钥明文或网络 |
| [Provider](05_providers.md) | 端点、请求与返回事件 → 协议元数据 | 识别引用、构建认证头、解析 usage、错误和资源 ID |
| `transport` | 固定目标、请求体和请求头 → 状态、响应头和异步字节流 | 连接池、代理、超时、背压、关闭连接。无业务重试 |
| `UsageService`、`AccountService` | 请求终态、官方报表 → 持久记录 | 区分本地调用与官方账户数据 |
| `db`、`core` | 参数化 SQL、配置、加密 | 数据模型用普通数据类。仓储不导入 FastAPI、CLI 或供应商实现 |

用户额度和本地计价将来可分别接到认证后、统计写入前。首版不引入空表、价格文件或扣费逻辑。

## 一次流式请求

```mermaid
sequenceDiagram
    participant U as 下游
    participant G as Gateway
    participant D as SQLite
    participant O as OpenAI
    U->>G: Bearer + 原始请求
    G->>D: 查 Token、资源绑定、可用 Key
    D-->>G: 候选快照与版本
    G->>G: 核验用户、选择一把 Key
    G->>O: 通过代理发送一次
    O-->>G: 状态和响应头
    loop 流未结束
        O-->>G: 原始响应块
        G->>G: 旁路解析完整事件
        G-->>U: 增量转发
    end
    G->>D: 终态、统计和健康变化
```

- 在发出请求前完成资源检查，关闭读事务。需要让下轮立刻可用的响应 ID 在首次向下游公开前单独提交绑定。后续保存失败不能触发上游重放。
- 获取上游响应头再决定普通错误或流式返回。SSE 仅在旁路提取完整事件，客户端消费慢时等待下游写入。二进制音频按块转发。
- 正常结束、超时、取消和断流共用一次性收尾逻辑。关闭上游响应，释放连接，持久化已知用量。已发出响应头后不能换成另一份 JSON 错误。
- `lifespan` 创建共享 HTTPX 客户端和 asyncio 维护任务。每次发送独立构造认证头，隔离客户端之间的 Cookie。退出时先停止接收，等待在途任务，再取消剩余任务并关闭客户端。
- 请求路径在专用工作线程中复用 SQLite 连接，每次操作独立开启和关闭事务。CLI 和后台任务使用独立连接。网络等待期间不持有写锁。详见[数据库](03_database.md)和[路由规则](04_routing.md)。

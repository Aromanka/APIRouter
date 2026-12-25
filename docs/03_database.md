# 03 · SQLite 数据设计

同一台 Linux 主机上的服务和 CLI 共享本地数据库。八张业务表加一张每日汇总表。用户身份以 [users.yaml](08_configuration.md) 的稳定 ID 为准。管理凭据、业务 Key 和下游 Token 各自独立。

```mermaid
erDiagram
    accounts ||--o{ projects : owns
    accounts ||--o{ credit_grants : holds
    accounts o|--o{ upstream_keys : funds
    projects o|--o{ upstream_keys : scopes
    accounts ||--o{ official_usage : reports
    upstream_keys ||--o{ resource_bindings : created
    upstream_keys o|--o{ request_logs : serves
    downstream_tokens ||--o{ request_logs : authenticates
    downstream_tokens ||--o{ daily_usage : groups
```

## 初始结构

初始迁移位于 [001_initial.sql](../src/apirouter/db/migrations/001_initial.sql)。时间统一为 UTC Unix 秒，延迟用毫秒，金额用带币种的十进制字符串，读取时按十进制处理。布尔值为 0 或 1。凭据密文为 BLOB，指纹为本地不可逆摘要。所有外部值用绑定参数传递。

```sql
PRAGMA foreign_keys = ON;
BEGIN IMMEDIATE;

CREATE TABLE accounts (
    id INTEGER PRIMARY KEY,
    provider TEXT NOT NULL,
    name TEXT NOT NULL,
    organization_ref TEXT,
    admin_key_enc BLOB,
    blocked_reason TEXT,
    blocked_until INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    UNIQUE(provider, name),
    UNIQUE(provider, organization_ref)
);
CREATE TABLE projects (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    project_ref TEXT NOT NULL,
    name TEXT,
    blocked_reason TEXT,
    blocked_until INTEGER,
    UNIQUE(account_id, project_ref),
    UNIQUE(id, account_id)
);
CREATE TABLE credit_grants (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    label TEXT NOT NULL,
    amount TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'USD',
    expires_at INTEGER,
    observed_at INTEGER NOT NULL,
    UNIQUE(account_id, label)
);
CREATE TABLE upstream_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL,
    name TEXT NOT NULL UNIQUE,
    account_id INTEGER REFERENCES accounts(id),
    project_id INTEGER,
    key_ref TEXT,
    encrypted_key BLOB NOT NULL,
    key_fingerprint TEXT NOT NULL UNIQUE,
    priority INTEGER NOT NULL DEFAULT 0,
    management_status TEXT NOT NULL DEFAULT 'enabled'
        CHECK(management_status IN ('enabled','disabled','archived')),
    health_status TEXT NOT NULL DEFAULT 'unknown'
        CHECK(health_status IN ('unknown','healthy','cooldown','exhausted',
                                'expired','invalid','quarantined')),
    verified INTEGER NOT NULL DEFAULT 0 CHECK(verified IN (0,1)),
    state_version INTEGER NOT NULL DEFAULT 0,
    restrictions_json TEXT NOT NULL DEFAULT '{}',
    expires_at INTEGER,
    cooldown_until INTEGER,
    last_used_at INTEGER,
    last_success_at INTEGER,
    last_error_at INTEGER,
    last_error_code TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    CHECK(project_id IS NULL OR account_id IS NOT NULL),
    FOREIGN KEY(project_id, account_id) REFERENCES projects(id, account_id),
    UNIQUE(account_id, key_ref)
);
CREATE INDEX idx_key_order ON upstream_keys
    (provider, management_status, priority DESC, id);

CREATE TABLE downstream_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    name TEXT NOT NULL,
    prefix TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    token_enc BLOB NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER,
    revoked_at INTEGER
);
CREATE UNIQUE INDEX idx_active_token_name ON downstream_tokens(user_id, name)
    WHERE revoked_at IS NULL;

CREATE TABLE request_logs (
    request_id TEXT PRIMARY KEY NOT NULL,
    user_id TEXT NOT NULL,
    downstream_token_id INTEGER NOT NULL REFERENCES downstream_tokens(id),
    upstream_key_id INTEGER REFERENCES upstream_keys(id),
    provider TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    model TEXT,
    stream INTEGER NOT NULL CHECK(stream IN (0,1)),
    status_code INTEGER,
    outcome TEXT NOT NULL,
    error_code TEXT,
    upstream_request_id TEXT,
    latency_ms INTEGER NOT NULL CHECK(latency_ms >= 0),
    input_tokens INTEGER,
    output_tokens INTEGER,
    total_tokens INTEGER,
    usage_json TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX idx_request_time ON request_logs(created_at);
CREATE INDEX idx_request_user ON request_logs(user_id, created_at);

CREATE TABLE resource_bindings (
    provider TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    upstream_key_id INTEGER NOT NULL REFERENCES upstream_keys(id),
    created_at INTEGER NOT NULL,
    expires_at INTEGER,
    PRIMARY KEY(provider, resource_type, resource_id)
);
CREATE INDEX idx_resource_expiry ON resource_bindings(expires_at);

CREATE TABLE official_usage (
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    report TEXT NOT NULL CHECK(report IN ('usage','costs')),
    bucket_start INTEGER NOT NULL,
    bucket_end INTEGER NOT NULL CHECK(bucket_end > bucket_start),
    dimensions_json TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    synced_at INTEGER NOT NULL,
    PRIMARY KEY(account_id, report, bucket_start, bucket_end, dimensions_json)
);

CREATE TABLE daily_usage (
    day_utc TEXT NOT NULL,
    user_id TEXT NOT NULL,
    downstream_token_id INTEGER NOT NULL REFERENCES downstream_tokens(id),
    key_group INTEGER NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    requests INTEGER NOT NULL DEFAULT 0,
    successes INTEGER NOT NULL DEFAULT 0,
    unknown_usage INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(day_utc, user_id, downstream_token_id, key_group, provider, model)
);
CREATE INDEX idx_daily_key ON daily_usage(key_group, day_utc);
PRAGMA user_version = 1;
COMMIT;
```

## 字段语义与约束

- `organization_ref`、`project_ref`、`key_ref` 为核实过的上游标识。普通 Key 可以没有任何归属。仓储在关联前核验 provider 一致性，复合外键阻止项目和账户错配。未知账户之间不会相互影响。
- `credit_grants` 保存管理员观察到的各批次金额和时点。单批过期不能推断账户耗尽。`blocked_reason` 为空表示未阻断，存在原因而无截止时间表示需管理员解除。`restrictions_json` 仅存已确认的端点或模型限制、原因和可选截止时间。
- `request_logs` 记录已认证的业务请求。`created_at` 是开始时间，`status_code` 可为空，`outcome` 区分成功、拒绝、失败、中断、结果未知。前置鉴权失败只计无身份的运行错误。持久化字段采用白名单，端点存路由模板，禁止原始路径参数、查询串、正文、完整错误或 Authorization。
- `daily_usage.day_utc` 采用 YYYY-MM-DD。未选中上游时 `key_group=0`，缺失模型名用空字符串。只累加已知数字，缺少完整统计的请求另计 `unknown_usage`，查询时明确标记部分统计。归档或撤销凭据保留原 ID。
- `official_usage` 按账户、报表类型、时间桶和维度唯一。维度用键排序、格式固定的 JSON 表示，涵盖报表子类及实际返回的分组字段。保留上游单位，绝不叠加到本地统计。资源映射独立于日志，详见[资源归属](04_routing.md)。

## 读写、并发和保留

1. 初始化设置 `journal_mode=WAL`。每次连接在事务前启用 `foreign_keys=ON` 和 `busy_timeout=5000`。连接在同一线程创建、使用和关闭。Python 连接上下文只管理事务，另用显式关闭或 `contextlib.closing`。连接不能由多个异步任务共享。
2. 业务发送前在短读事务内取 Token、候选、状态版本和资源快照。CLI 修改提交后，新请求直接读取。避免跨 HTTP 调用持有事务。
3. 每次收尾用短写事务。按 `request_id` 插入明细并只在实际插入时 UPSERT 对应日汇总和更新 Key 观测。重复收尾不能再次累加。管理与健康字段分别更新，按[版本规则](04_routing.md)处理过时结果。写失败回滚，记录脱敏告警，无上游重放。
4. 以请求开始时间归入 UTC 日。所有明细查询强制 `created_at > now - 86400`。每 10 分钟及启动时按索引分小批删除到期行。超长请求结束时若已超期，仅写汇总。保留今天及此前 364 个 UTC 日的汇总。没有按天从明细反复重算的任务。官方对账记录独立于本地汇总。
5. 24 小时是业务查询窗口。正常运行时物理删行最多另有一个清理周期，停机后启动补清。SQLite 空闲页、WAL 和磁盘快照可能留有旧字节，不能承诺到秒物理擦除。备份必须排除原始明细。

## 迁移、备份与恢复

- 初次空库初始化。既有库按 `PRAGMA user_version` 和连续编号 SQL 升级，版本过新拒绝启动。升级前停服、备份，结构变更和版本号放入同一事务。SQL 本身含事务时由脚本管理边界，失败显式回滚。禁止自动降级。
- **备份只包含长期数据。** 在一致读快照下，将上述结构和长期表复制到新空库，`request_logs` 只建空表。保留 ID、序列高水位、索引和版本。可以对这个干净的库使用 `Connection.backup()` 输出最终文件。直接对生产库调用该函数会复制明细，复制后简单删行也可能残留内容。
- 发布备份前必须通过 `integrity_check`、`foreign_key_check`，并确认明细为零。使用同目录临时文件原子发布，失败保留上一份有效备份。备份周期、恢复步骤见[部署](09_deployment.md)。YAML 与主密钥分别保管。
- 运行库要求包含 [SQLite WAL 并发修复](https://sqlite.org/wal.html#the_wal_reset_bug)，例如 3.51.3 及以上或已回移修复的发行版。核对实际 `sqlite3.sqlite_version`。参见 [Python sqlite3](https://docs.python.org/3.12/library/sqlite3.html)、[线程卸载](https://docs.python.org/3.12/library/asyncio-task.html#asyncio.to_thread) 与 [SQLite PRAGMA](https://www.sqlite.org/pragma.html)。

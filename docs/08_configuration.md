# 08 · 配置与凭据

每类信息只有一个运行时来源。服务和 CLI 共享配置根目录，建议用 `APIROUTER_CONFIG_DIR` 指向 `/opt/apirouter/config`。示例中的代理端口必须按服务器现状替换。

| 位置 | 内容 | 生效时机 |
|---|---|---|
| `config.yaml` | 网络、存储、对账、备份、日志参数 | 重启服务 |
| `users.yaml` | 用户稳定 ID、名称、启用状态和说明 | CLI 写入后重载，手工编辑后运行 `apirouter config reload` |
| SQLite | 账户、项目、额度、凭据、健康状态、用量和资源 | 提交后新请求可见 |
| `secrets/master.key` | 可恢复凭据加密主密钥 | 只能按受控轮换流程变更 |

## 交付给用户的配置

`users provision` 从管理员终端读取 `APIROUTER_PUBLIC_BASE_URL` 和 `APIROUTER_DEFAULT_MODEL`。地址必须是以 `/v1` 结尾的 HTTP 或 HTTPS 入口，不含凭据、查询参数或片段。推荐模型默认是 `gpt-4o-mini`。这两个变量只影响交付内容，不改变服务监听地址、路由或模型权限。

首次配置时将示例域名换成实际入口。已有终端需要重新激活环境，无需重启网关。

```bash
conda env config vars set -n ml_env APIROUTER_PUBLIC_BASE_URL=https://api.example.com/v1 APIROUTER_DEFAULT_MODEL=gpt-4o-mini
conda activate ml_env
```

## config.yaml

```yaml
server:
  host: 127.0.0.1
  port: 8000
  shutdown_grace_seconds: 60
database:
  path: /opt/apirouter/data/apirouter.db
security:
  master_key_file: /opt/apirouter/secrets/master.key
proxy:
  enabled: true
  url: http://127.0.0.1:7890
routing:
  strategy: sequential
http:
  timeout:
    connect: 15
    read: 600
    write: 120
    pool: 30
  max_connections: 150
  max_keepalive_connections: 30
  keepalive_expiry: 30
sync:
  enabled: true
  interval_hours: 24
storage:
  request_retention_hours: 24
  cleanup_interval_minutes: 10
  daily_summary_retention_days: 365
backup:
  enabled: true
  directory: /opt/apirouter/data/backups
  interval_hours: 24
  retention_count: 3
logging:
  level: INFO
```

- HTTP 超时和连接复用有效期均为秒。读取超时针对相邻两次数据之间的空闲期，持续输出的 SSE 无额外总时长上限。共享连接池，最大空闲数不超过最大连接数。
- 代理支持 HTTP 和 SOCKS5，例如 `socks5://127.0.0.1:1080`。代理启用但 URL 缺失或非法时配置校验失败。运行中代理失败报错，禁止自动直连。关闭 HTTPX 隐式环境代理继承，保持上游 TLS 证书校验。
- 用 Pydantic 校验类型、合法范围和未知字段，使用 ruamel.yaml 安全加载，拒绝重复键和自定义可执行标签。单次上游调用上限固定为 1，不提供重试开关。首期不提供定价和用户限额配置。

## users.yaml

```yaml
users:
  alice:
    id: "f86cff04-0f59-483a-9829-32c9cf25c06b"
    enabled: true
    description: "研究组成员"
  bob:
    id: "84d50967-b456-4133-8e71-ac53635ddb34"
    enabled: false
    description: "暂时停用"
```

名称是 CLI 查找入口。`id` 持久关联 Token、用量和资源。CLI 创建时生成随机 UUID，手写新增项需生成新的唯一 ID。改名保留 ID，删除后不复用旧 ID。优先用禁用保留可追溯身份。文件缺失或非法时首次启动拒绝就绪。用户不存在时其 Token 不能使用。

### 热加载协议

1. CLI 在配置目录持有写锁，读取当前文件并校验。通过同目录临时文件和原子替换提交，保留注释和权限。手工编辑与 CLI 写入应错开。
2. CLI 在配置目录原子写入随机重载标识，服务每 0.5 秒检查本地标识。Linux 同时支持 systemd 发送 SIGHUP。服务校验整个候选快照，成功后原子替换，失败继续使用上一份有效配置。所有新请求读取新快照。
3. CLI 通过仅本机可读的状态文件核对本次加载版本及成功标志，超时明确报告未确认。不能只凭信号已发送宣称权限已更新。数据库中的撤销和禁用 Key 不依赖 YAML 重载。
4. 用户配置不会写回 SQLite。备份和恢复必须保留相同的用户 ID，防止同名用户接管旧凭据。

## 密钥管理

- 主密钥由成熟库安全生成，服务专用账户可读。示例文件、仓库和数据库备份中均不包含主密钥。另行加密备份，禁止在启动时因文件丢失而重新生成。
- 上游、Admin 及下游凭据使用同一凭据组件，优先选用 [cryptography Fernet](https://cryptography.io/en/latest/fernet/)。密文可恢复，凭据摘要用于查找和去重，认证时无需解密全部候选。Bearer Token 使用系统安全随机源生成，前缀仅用于识别。
- 管理员可以通过 [tokens show](07_cli.md) 重复展示下游凭据。主密钥和数据库同时泄露意味着凭据可恢复，需轮换受影响的凭据。换主密钥时先备份，停服，验证旧密钥，重新加密并校验全部凭据，再切换文件和库。保留与历史备份对应的旧密钥直到备份过期。
- 仅提交脱敏的 `*.example.yaml`。实施时忽略本地 YAML、`.env*` 实值、数据目录、密钥、临时导入文件、日志及 WAL 文件。部署文件权限见[部署指南](09_deployment.md)。

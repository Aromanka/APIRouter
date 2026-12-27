# APIRouter 使用与命令速查

普通用户请阅读[用户使用手册](USER_GUIDE.md)。管理员开通新账户后，将手册与个人配置分别交付，个人 Token 只发给本人。

## 在电脑上发送一次请求

无需 SSH 隧道。向管理员领取网关 Token 和服务器公网 IP。在项目根目录的 `.env` 中补充以下三项，已有配置请保留。将示例 IP 换成实际地址。

```dotenv
ROUTER_BASE_URL=http://192.0.2.1/v1
ROUTER_TOKEN=
ROUTER_MODEL=gpt-4o-mini
```

- `ROUTER_BASE_URL` 以 `/v1` 结尾。HTTP 默认端口是 80。
- `ROUTER_TOKEN` 填服务器签发的 `rt-` 开头的个人 Token。不要填写上游 Key 或提交 `.env`。
- `ROUTER_MODEL` 填有权限使用的对话模型。也可通过同名环境变量设置以上三项，环境变量优先。

**公网 HTTP 会明文传输 Token、问题和回复。** 长期 Token 一旦泄露，可能被持续冒用。建议通过 [HTTPS](09_deployment.md) 使用长期 Token，HTTP 测试时用 `--expires-at` 指定短期凭据并避免敏感内容。

```powershell
conda activate ml_env
python tests/call_router.py
```

首次缺少依赖时运行 `python -m pip install httpx python-dotenv`。脚本向 `/v1/chat/completions` 发送一次可能计费的请求，打印回复和用量，不自动重试。仅检查连通性时运行 `curl.exe -i http://192.0.2.1/v1/models`，替换 IP 后应收到 **401**。

## 在服务器上管理

登录服务器后执行 `conda activate ml_env`。下面列出全部管理命令。将示例 ID、名称、路径和时间换成实际值。每条命令都支持 `--help`，多数查询支持 `--json`。

### 服务和配置

| 命令 | 用途 |
|---|---|
| `apirouter --help` | 显示帮助 |
| `apirouter version` | 查看版本 |
| `apirouter status` | 查看运行状态、数据库、Key 池和今日统计 |
| `apirouter start` | 后台启动测试服务，服务器重启后需手动执行 |
| `apirouter stop` | 停止测试服务 |
| `apirouter restart` | 重启并加载静态配置 |
| `apirouter serve` | 前台运行，勿与后台实例同时启动 |
| `apirouter config show` | 查看脱敏配置 |
| `apirouter config reload` | 重载用户配置 |

### 上游 Key 和账户

| 命令 | 用途 |
|---|---|
| `apirouter keys add --name lab-01` | 按提示隐藏输入一把上游 Key |
| `apirouter keys import FILE` | 从文件批量导入，每行一把，使用 `-` 从标准输入读取 |
| `apirouter keys list` | 列出 Key |
| `apirouter keys show 1` | 查看状态和最近错误 |
| `apirouter keys priority 1 10` | 将优先级设为 10，数字越大越优先，同级按 ID 升序 |
| `apirouter keys disable 1` | 暂停调度 |
| `apirouter keys enable 1` | 恢复调度，健康限制仍保留 |
| `apirouter keys recover 1` | 故障排除后解除可恢复的健康限制 |
| `apirouter keys update 1 --account 2 --project 3` | 补录账户和项目的内部 ID |
| `apirouter keys archive 1` | 归档并保留历史，无法用 enable 恢复 |
| `apirouter accounts create team` | 创建上游账户记录 |
| `apirouter accounts list` | 列出账户 |
| `apirouter accounts show 2` | 查看项目、额度和同步记录 |
| `apirouter accounts update 2 --project proj-example` | 补录项目，可用 `--admin-key` 隐藏输入对账密钥 |
| `apirouter accounts sync --account 2` | 同步官方报表，默认前一 UTC 日，需要管理权限 |

### 用户和 Token

新用户只需执行 `apirouter users provision zhangsan`。将终端中从 `# APIRouter 用户` 到 `ROUTER_MODEL` 的配置块私发给用户。新签发的 Token 默认永不过期，仍可随时撤销。需要临时访问时可指定到期时间，例如 `apirouter users provision guest --expires-at "$(date -u -d '+2 hours' +%FT%TZ)"`。

已有 Token 保留原期限，轮换也会继承原期限。要给已有用户签发长期 Token，请用 `tokens create` 并指定新名称。确认用户切换后可撤销旧 Token。

| 命令 | 用途 |
|---|---|
| `apirouter users provision zhangsan` | 创建用户、签发 default Token、显示个人配置。可用 `--expires-at` 指定到期时间 |
| `apirouter users create lab` | 创建用户并重载 |
| `apirouter users list` | 列出用户 |
| `apirouter users show lab` | 查看用户详情 |
| `apirouter users disable lab` | 禁止该用户发起新请求 |
| `apirouter users enable lab` | 恢复用户 |
| `apirouter tokens create lab --name laptop` | 为已有用户签发默认不过期的 Token |
| `apirouter tokens list --user lab` | 查看 Token ID 和前缀，省略筛选项可列出全部 |
| `apirouter tokens show 3` | 在受控终端显示有效 Token 原文 |
| `apirouter tokens rotate 3` | 撤销旧 Token 并显示新 Token |
| `apirouter tokens revoke 3` | 撤销 Token |

### 用量、请求和数据库

| 命令 | 用途 |
|---|---|
| `apirouter usage today` | 今日用量，按 UTC 统计 |
| `apirouter usage month` | 本月用量 |
| `apirouter usage summary` | 保留期内汇总 |
| `apirouter usage user lab` | 按用户统计 |
| `apirouter usage key 1` | 按 Key 统计 |
| `apirouter usage model gpt-4o-mini` | 按模型统计 |
| `apirouter requests show REQUEST_ID` | 查看 24 小时内的脱敏请求记录 |
| `apirouter db version` | 查询数据库版本 |
| `apirouter db backup` | 在线备份 |
| `apirouter db upgrade` | 停服后升级 |
| `apirouter db restore FILE` | 停服并确认备份后恢复数据库 |
| `apirouter init` | 仅供新安装初始化，已有服务器跳过 |

## 公网入口与排查

[HTTP 配置](../deploy/nginx-http.conf) 由 Nginx 在 IPv4 端口 80 接收请求，转发至 `127.0.0.1:18000`。只代理 `/v1/`。健康检查和管理命令不对公网开放。不要开放 18000 或代理端口 7890。

- 无法连接时检查安全组、`systemctl status nginx` 和 `apirouter status`。
- 携带 Token 仍返回 401 时，检查用户、Token 状态和到期时间。
- 502、503 或 504 时，检查网关进程、可用 Key、代理和上游状态。用 `journalctl -u apirouter-stage2 -n 30` 查看近期日志。
- 修改站点配置后运行 `nginx -t && systemctl reload nginx`。HTTP 测试配置与 [HTTPS 模板](../deploy/nginx.conf) 分开维护。

[全部 11 个 HTTP 接口](06_api.md) · [CLI 参数](07_cli.md) · [服务器环境](12_stage2.md)

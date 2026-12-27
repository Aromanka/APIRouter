# 07 · 管理员 CLI

命令由 Typer 注册，Rich 显示表格。Linux 管理员在服务使用的 Conda 环境与配置目录运行。读取[配置文件](08_configuration.md)需要相应权限，无管理员 HTTP 登录。使用 `apirouter --help` 查看命令。首次安装先配置 config.yaml 并执行 `apirouter init`。

## 从第一把 Key 到团队首个请求

```bash
apirouter keys add --name openai-001
apirouter users provision alice
apirouter status
```

Key 池已有可用 Key 时跳过第一步。在[平台地址已配置](08_configuration.md)的交互终端运行 `users provision`，为新用户签发名为 `default` 的 Token。只将输出的个人配置块和[用户手册](USER_GUIDE.md)私发给 Alice。可通过 `apirouter usage user alice` 核对首次调用。

`users provision` 和 `tokens create` 默认签发永不过期的 Token，数据库中的 `expires_at` 为 `NULL`。需要一天有效期时，可执行 `apirouter users provision alice --expires-at "$(date -u -d '+1 day' +%FT%TZ)"`。已有 Token 的期限不变。

重名会中止，已有用户请用 `tokens create`。服务离线时会提示下次启动生效。重载或签发报错时会尝试恢复原用户文件。进程异常中断后先检查 `users show` 和 `tokens list --user`。

## 命令参考

尖括号表示参数，方括号表示可选项。查询命令支持 `--json`。普通列表、错误和机器输出不展示密钥原文。

| 命令，省略 `apirouter` | 参数和预期结果 |
|---|---|
| `keys add [--name NAME] [--account ID] [--project ID]` | 隐藏输入，查指纹去重，默认优先级 0。无归属也可添加 |
| `keys import <FILE>` | UTF-8 文本每行一把，`-` 从 stdin 读取。跳过空行，分别计新增、重复、格式无效。行号可见，原文不可见 |
| `keys list` / `keys show <ID>` | 显示名称、管理和健康状态、优先级、验证情况、最近错误码和未知属性 |
| `keys priority <ID> <N>` | 设置整数优先级，高值优先 |
| `keys disable <ID>` / `keys enable <ID>` | 暂停或启用调度，不抹掉健康阻断 |
| `keys archive <ID>` | 移入废弃池，保留历史和 ID。普通 enable 不解除归档 |
| `keys recover <ID>` | 核实问题已解决后解除可恢复的隔离、额度或局部阻断，回到待验证状态。失效凭据需另加新 Key |
| `keys update <ID>` | 用 `--account`、`--project`、`--key-ref`、`--expires-at` 补录归属、官方标识及到期信息，不能把既有资源迁移到另一账户 |
| `accounts list` / `accounts show <ID>` | 区分人工观察值、官方用量、费用和最近同步时间 |
| `accounts create <NAME>` / `accounts update <ID>` | 用 `--organization`、`--project`、`--grant` 和 `--amount`（USD）补录信息。`--admin-key` 隐藏输入，`--remove-admin` 取消对账。`--recover` 解除账户阻断，指定项目时只解除该项目阻断 |
| `accounts sync [--account ID] [--date YYYY-MM-DD]` | 默认同步前一 UTC 日。无管理权限的账户跳过，返回分账户结果 |
| `users provision <NAME> [--description TEXT] [--expires-at TIME]` | 创建用户并签发个人 Token，仅在交互终端显示配置。时间使用带时区的 ISO 8601 |
| `users create <NAME>` / `users list` / `users show <NAME>` | 新用户生成唯一 ID，查询显示名称、说明、状态和 Token 数量 |
| `users enable <NAME>` / `users disable <NAME>` | 修改 YAML 并通知服务重载。禁用后拒绝该用户的所有新请求 |
| `tokens create <USER> --name NAME [--expires-at TIME]` | 生成高强度随机 Bearer Token，截止时间用带时区的 ISO 8601 表示 |
| `tokens list [--user NAME]` / `tokens show <ID>` | 列表仅含前缀。授权管理员显式 show 可重复查看有效凭据原文 |
| `tokens revoke <ID>` / `tokens rotate <ID>` | 撤销立即影响新请求。轮换在同一事务撤销原 ID、签发新 ID，保留原到期时间和历史 |
| `usage summary` / `usage today` / `usage month` | 基于日汇总显示保留期、请求量、已知 token 和未知次数。日、月按 UTC |
| `usage user <NAME>` / `usage key <ID>` / `usage model <NAME>` | 对每日汇总按稳定用户 ID、Key ID 或模型过滤 |
| `requests show <REQUEST_ID>` | 只查询 24 小时窗口内的脱敏元数据，过期按不存在处理 |
| `status` / `version` | 服务就绪状态、数据库、代理配置、Key 分布、今日统计或程序版本。不探测上游 |
| `start` / `stop` / `restart` | 管理 Linux 上的 Stage 2 临时 systemd 服务。使用可编辑安装并激活[测试环境](12_stage2.md)，不会改动生产服务 |
| `config show` / `config reload` | 脱敏显示配置或重载用户文件。静态参数仍需重启 |
| `db version` / `db upgrade` | 读取版本或停服后按顺序迁移，升级前生成备份 |
| `db backup` / `db restore <FILE>` | 导出不含请求明细的快照或在停服后校验恢复 |
| `serve` | 按配置启动单 worker 服务，生产由 systemd 托管 |

## 管理操作的失败语义

- CLI 不要求 Key 放进命令行参数。导入校验只覆盖本地格式和重复项，不发起上游请求。禁止将完整 Token 放入普通 JSON 输出、shell 历史或日志。生成和显式查看凭据的命令只在受控交互终端展示。
- 下游凭据轮换后，请求绑定仍按用户 ID 校验。原 Token 无法继续认证。重名、非法归属、配置冲突和无权限均应中止，禁止部分覆盖原配置。
- 成功返回退出码 0，操作失败返回非零。批量导入若有坏行保留合法导入，摘要说明部分成功。写入 YAML 成功但服务不在线时提示下次启动才生效。重载失败不能显示为生效。
- 示例命令中的扩展管理动作如 `recover`、`update` 属于为已确认的恢复、补录流程拟定的命令名。上游凭据不提供下游展示入口。

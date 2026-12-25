# 04 · 选钥、故障和连续对话

假设 Key 1 和 Key 2 优先级相同。首个请求用 Key 1。若上游明确拒绝失效的 Key 1，本次返回脱敏的 502 并标记失效。第二个独立请求才选择 Key 2。三次成功请求可以连续使用同一把 Key。

## 选择顺序

1. 先校验下游身份和端点。将 URL、查询参数及请求体中已知的资源引用交给 [Provider](05_providers.md) 核验。普通业务请求跳过资源绑定步骤。
2. 读取当前 Provider 的 Key，过滤禁用、归档、凭据过期、健康异常、尚在冷却、账户或项目受阻的行。模型未知仍可用，只排除已确认的目标模型或端点限制。未知余额、未知截止日期均可用。
3. 已绑定的请求只保留原 Key。若没有候选，返回 503，不排队、不发送。普通请求按 `priority DESC, id ASC` 取第一行。管理员调高优先级不改变现有绑定。
4. 只为选中的 Key 解密凭据。遇到网络失败、明确拒绝、断流或取消均结束本次调用。变更只影响后续选择。网关不等待冷却完成，不转投其他账户。

## 两类状态

管理状态由管理员维护。`enabled` 可参选，`disabled` 暂停，`archived` 移入废弃池并保留历史。健康更新不能修改管理状态。新导入为 `enabled + unknown`，CLI 展示 `ACTIVE / verified=no`。

```mermaid
stateDiagram-v2
    [*] --> unknown
    unknown --> healthy : 真实调用成功
    unknown --> invalid : 明确失效
    healthy --> cooldown : 暂时限流
    cooldown --> unknown : 等待期满
    healthy --> exhausted : 单钥额度耗尽
    healthy --> expired : 凭据到期
    healthy --> invalid : 明确失效
    healthy --> quarantined : 管理员隔离
    exhausted --> unknown : 确认额度恢复
    quarantined --> unknown : 管理员解除
    invalid --> unknown : 替换凭据
    expired --> unknown : 替换凭据
```

图示常见路径。相同拒绝规则也适用于首次请求。`verified` 表示当前凭据曾在业务调用中成功，不能推断所有模型可用。到期、失效、替换凭据时清除验证标记。冷却到期后按需重新参选，无后台探测。替换凭据使用新 Key ID 并归档旧记录，防止旧资源随之转移。

**并发裁决**。选钥时读取 `state_version`。管理操作、明确阻断和解除阻断递增版本。只有状态版本匹配、管理员仍允许使用且凭据未受阻时，成功响应才可更新健康状态。普通成功不递增版本，避免遮蔽同批明确的失效信号。阻断更新按快照版本比较，冲突时重新读取状态，保留管理员操作和更严格的有效阻断。迟到请求仍统计用量。CLI 启用只改变管理状态，解除健康阻断另用显式恢复操作。

## 错误分类

按状态码、上游错误类型和错误码联合判断。无法确认作用范围时不得将整组账户永久停用。下游响应见[HTTP 约定](06_api.md)。

| 观测 | 后续调度变化 |
|---|---|
| 参数非法、资源不存在 | 无。404 不能直接解释为模型无权使用 |
| 403 `unsupported_country_region_territory` | 记录地区拒绝，不改变凭据健康或自动换 Key |
| 上游明确拒绝无效凭据 | 该 Key 标记 `invalid`。有明确过期证据时标记 `expired` |
| 明确端点或模型权限不足 | 只限制确认的范围。管理员更新权限后可清除。列模型失败不会禁用推理 |
| 临时 429 | 优先遵守 Retry-After 或对应窗口重置时间。将冷却施加在已知的模型、Key、项目或账户范围。缺少明确信号时保留错误，避免误判余额 |
| 余额耗尽或消费上限 | 根据明确的 `error.code` 阻断对应账户、项目或 Key。未知归属时只暂停当前 Key。到明确重置时间或管理员确认恢复后再入池 |
| 上游 5xx、代理失败、超时、断网、客户端中止 | 不改变凭据有效性。读取超时记录结果未知，禁止重放 |
| 管理报表失败 | 仅影响报表同步。不可据此停用推理 Key |

`Retry-After` 支持秒数或 HTTP 日期。共享限流按同一范围执行。暂时无法证明两个 Key 的关系时不自动合并。参见 OpenAI 的[限流含义](https://developers.openai.com/api/docs/guides/rate-limits)和[消费上限](https://developers.openai.com/api/docs/guides/spend-limits)。

## 资源归属

- 仅接受当前用户通过 Router 获得的可续聊 `previous_response_id`。在普通响应或 SSE 事件中提取本次新建响应的 ID，保存 `(provider, resource_type, resource_id) → (user_id, upstream_key_id)`。不覆盖冲突的既有映射。明确 `store=false` 时不承诺能续聊。
- 同一用户的另一枚有效 Token 可续聊。用户稳定 ID 不同、映射未知或过期时统一返回 404，避免暴露资源是否存在。原 Key 暂不可用返回 503，用户可携带完整上下文重新发起无引用请求。
- 资源绑定不随请求明细清理，绑定截止时间以已知资源有效期为准。上游明确报告资源已消失时使映射失效。写入失败时保留已成功的响应、告警，后续对未知 ID 拒绝访问。
- Files、Conversation、向量库等未支持的持久资源引用即使嵌在输入数组或工具配置中也须拒绝。内联数据、普通工具参数和用户文本里的相似字符串不误判。资源识别按协议字段路径处理。共享项目本身不提供下游用户隔离，参见[项目范围](https://help.openai.com/en/articles/9186755-managing-projects-in-the-api-platform)与[续聊机制](https://developers.openai.com/api/docs/guides/conversation-state)。

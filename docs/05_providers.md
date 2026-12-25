# 05 · Provider 接入契约

客户端使用供应商原生接口。注册表按固定路由前缀找到 Provider，首期仅注册 OpenAI 的 [11 个方法与路径组合](06_api.md)。未来给其他供应商划分独立前缀，保持各自请求格式。客户端无法指定上游主机、代理或认证方式。

## 接口草案

以下类型名表示内部契约。具体数据类由提供方模块定义，接口不依赖 HTTP 框架。

```python
from __future__ import annotations
from typing import Protocol

class Provider(Protocol):
    name: str
    def resolve_endpoint(self, path: str, method: str) -> Endpoint: ...
    def inspect_request(self, request: RequestView) -> RoutingContext: ...
    def prepare_request(self, request: RequestView, credential: Credential) -> Outbound: ...
    def classify_error(self, error: ErrorView) -> Decision: ...
    def extract_usage(self, event: ResponseView) -> Usage | None: ...
    def extract_resource_ids(self, event: ResponseView) -> list[ResourceRef]: ...

class AdminProvider(Protocol):
    async def fetch_usage(self, account: Account, period: Period) -> list[ReportRow]: ...
    async def fetch_costs(self, account: Account, period: Period) -> list[ReportRow]: ...

class RoutingStrategy(Protocol):
    def select(self, candidates: list[KeyRef], context: RoutingContext) -> KeyRef: ...
```

| 数据 | 所含信息 |
|---|---|
| Endpoint、RequestView | 固定方法与路径模板、格式、是否支持流、原始字节或可释放的请求体句柄、所需元数据 |
| RoutingContext、KeyRef | 用户、Provider、端点、模型、引用和流式标志。候选包含 ID、优先级和状态版本 |
| Credential、Outbound | 临时认证材料、固定 HTTPS 目标、过滤后的请求头及原始业务载荷。调试表示必须脱敏 |
| ErrorView、Decision | 上游状态、类型、错误码、等待提示 → 对外错误、影响范围和状态变更 |
| ResponseView、Usage | 已解码的普通响应或完整流事件 → 可空计数及官方 usage 对象 |
| ResourceRef、ReportRow | 资源引用包含种类和 ID。报表行包含时间桶、分组和原始指标 |

## OpenAI 实现

- `endpoints.py` 登记允许的请求类型，解析 JSON 或 multipart 中路由需要的字段。固定基础地址为 `https://api.openai.com`。解析错误在发送前拒绝，禁止跟随重定向。
- `provider.py` 生成单次认证头，保留业务字段。请求体不因统计或签发 Token 被重写。仅选中凭据进入业务通道。
- `errors.py` 将官方错误转换为[作用范围明确的处理决策](04_routing.md)。`usage.py` 对 Responses 的 `input_tokens/output_tokens` 与 Chat 的 `prompt_tokens/completion_tokens` 做内部映射。上游 `total_tokens` 缺失保持空。缓存和推理明细可能已经包含在总量内，不重复加总。
- 解析 Chat 的非空末段 usage、Responses 终止事件中的 `response.usage`，并兼容其他端点返回的原始用量。每次只记录一份最终统计。图片或音频仅给时长或没有 usage 时保留原始单位或空值。参见[Chat 流式统计](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)和[Responses 流事件](https://developers.openai.com/api/reference/resources/responses/streaming-events)。
- `admin.py` 只通过单独的管理客户端使用指定账户的 Admin Key，沿用相同的出站代理约束。禁止越过管理和业务凭据边界。

## 每日官方对账

1. 每 24 小时遍历启用对账且配置了有权读取报表的账户，串行处理，跳过其余账户。按已完成 UTC 日请求对应使用类别和费用，跟随官方分页。手动同步与定时同步共用互斥保护。
2. 按完整时间桶收齐后再短事务写入。相同账户、报表、时间段和分组覆盖更新，防止重复累计。失败保留旧数据和最近成功时间，记录脱敏原因，等待下一周期。手动同步可重取历史日期以修正延迟入账。
3. 普通 Key 不做额外查询。不得从密钥前缀、模型所有者或组织列表的第一项猜测计费归属。只有明确关联的官方 Key ID 才能连接本地记录。无法分摊的成本留在官方维度，不能摊给下游用户。
4. [官方用量和费用说明](https://help.openai.com/en/articles/10478918-reviewing-api-usage-and-costs)区分活动、费用和额度。按日的 [Costs API](https://developers.openai.com/api/reference/resources/admin/subresources/organization/subresources/usage/methods/costs) 不能给出实时预付余额或每笔赠金的失效时间。余额批次用管理员录入的观察值，凭据到期和余额到期独立维护。

## 扩展步骤

实现新 Provider 及端点表，注册前缀、固定目标和认证方式，提供成功、失效、流中断和资源引用样本。新供应商没有报表接口时不注册 AdminProvider。接入测试须证明不会改变 OpenAI 的请求体、路由顺序和单次调用上限。

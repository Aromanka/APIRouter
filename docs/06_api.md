# 06 · HTTP API

部署完成后使用 `https://api.example.com/v1`。将示例域名替换为部署域名，`ROUTER_TOKEN` 是管理员签发的下游凭据。所有业务端点要求 `Authorization: Bearer <token>`。下列命令供实施后使用。

## 客户端示例

```bash
curl -sS https://api.example.com/v1/models \
  -H "Authorization: Bearer $ROUTER_TOKEN"

curl -N https://api.example.com/v1/responses \
  -H "Authorization: Bearer $ROUTER_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"model":"REPLACE_MODEL","input":"用一句话介绍北京。","stream":true}'
```

把 `REPLACE_MODEL` 换成目标模型。Python 调用示例显式关闭客户端重试，方便核对请求次数。

```python
import os
from openai import OpenAI

client = OpenAI(
    base_url="https://api.example.com/v1",
    api_key=os.environ["ROUTER_TOKEN"],
    max_retries=0,
)
result = client.responses.create(model=os.environ["MODEL"], input="你好")
print(result.output_text)
```

[Python SDK](https://github.com/openai/openai-python#retries) 可能自行重试。每次独立到达网关的 HTTP 请求各自选钥，服务端不承诺对不同客户端请求去重。

## 方法与路径白名单

| 方法 | 路径 | 处理约定 |
|---|---|---|
| GET | `/v1/models` | 当前所选 Key 的一次官方结果，不求并集或交集 |
| GET | `/v1/models/{model}` | 单段模型标识，禁止跨路径 |
| POST | `/v1/responses` | JSON、可选 SSE、内联多模态、受控续聊 |
| POST | `/v1/chat/completions` | JSON、可选 SSE、工具、结构化输出 |
| POST | `/v1/embeddings` | JSON，保留向量及原始 usage |
| POST | `/v1/images/generations` | JSON，保留图片、链接或流事件 |
| POST | `/v1/images/edits` | 按上游支持的格式接收图片及表单 |
| POST | `/v1/images/variations` | multipart，保留文件和边界 |
| POST | `/v1/audio/speech` | JSON 输入，按内容类型转发音频或事件 |
| POST | `/v1/audio/transcriptions` | multipart，转发文本、结构化响应或流 |
| POST | `/v1/audio/translations` | multipart，保留输出格式 |

表列出网关接入范围。具体模型与上游支持情况以实际账户和官方响应为准。其他路径包括管理接口一律拒绝，未知路径返回 404，已注册路径的方法不匹配返回 405。拦截路径穿越、编码分隔符、绝对 URL 和歧义路由。内部 GET `/health/live`、`/health/ready` 只在本机可达。

## 保真与隔离

- 只读解析路由和资源校验需要的字段。保留合法的业务查询参数、未知 JSON 字段、multipart 边界与文件、工具定义及流式选项。不补 `include_usage`，不替换模型。拒绝不能安全解析的内容类型或编码。
- 固定上游主机和代理。清除下游认证、Cookie、Host、转发头、逐跳头、组织和项目选择头，以及试图切换凭据或目标的参数。只使用本地授权的认证上下文。HTTP 客户端处理长度及分块编码。
- 上游成功结果保留业务状态、原始内容类型、业务体和安全的 `x-request-id`、`Retry-After`。清除上游认证、Cookie、组织、项目、账户级限流及 Nginx 控制头。错误消息若含凭据片段或身份信息，生成脱敏错误。内部请求 ID 关联 CLI 明细与官方请求 ID。
- SSE 支持跨块 UTF-8、CRLF、多行 data、空行、未知事件和 `[DONE]`。原始字节按序转发，旁路解析失败仅标记用量未知，涉及未能验证的资源访问时按[绑定规则](04_routing.md)拒绝。中途断流不伪造完成事件。客户端取消后关闭上游连接，实际计费结果可能仍未知。

## 失败响应

| HTTP | 条件 |
|---|---|
| 400 / 413 / 415 | 本地参数非法、超过上传上限、无法安全处理的格式 |
| 401 / 403 | 下游 Token 缺失、失效、撤销或过期返回 401，用户禁用返回 403 |
| 404 | 资源引用未知、过期或属于其他用户 |
| 429 | 保留上游限流或额度拒绝，按错误码区别处理 |
| 502 | 上游认证失败、代理连接失败、无有效上游响应 |
| 503 | 无候选、绑定 Key 不可用、关键鉴权或路由存储故障 |
| 504 | 上游超时且尚未向下游发送响应头 |

其他安全的官方业务错误按原状态和结构返回。已开始的流只能结束连接并在内部记录失败。无候选的响应示例为

```json
{
  "error": {
    "message": "No upstream resources available.",
    "type": "service_unavailable",
    "code": "no_available_key"
  }
}
```

网关不向下游返回池大小、候选顺序、上游 Key ID 或原始认证异常。更多场景见[验收表](10_testing.md)。

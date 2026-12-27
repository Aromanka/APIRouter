# APIRouter 用户使用手册

APIRouter 提供 OpenAI 兼容接口。拿到管理员发来的个人配置后，就能从自己的电脑调用，无需登录服务器、建立 SSH 隧道或注册网页账号。

> **当前公网入口使用 HTTP。** 网络传输中的 Token、问题和回复可能被他人读取。长期 Token 泄露后不会自行失效。建议向管理员确认 HTTPS 入口后再使用长期 Token。通过 HTTP 测试时请申请短期 Token，只发送非敏感内容。

## 1. 保存个人配置

管理员会私下发给你类似下面的内容。请使用收到的实际值，示例地址和 Token 无法调用。

```dotenv
# APIRouter 用户 zhangsan
# 到期时间 永不过期
ROUTER_BASE_URL=http://192.0.2.1/v1
ROUTER_TOKEN=rt-EXAMPLE
ROUTER_MODEL=gpt-4o-mini
```

- **用户名**用于联系管理员和查询用量。调用时只需个人 Token。
- **到期时间**默认为“永不过期”，无需定期续期。管理员仍可撤销 Token 或停用账户。如果个人配置中写明了具体时间，以该时间为准，`+00:00` 表示 UTC。有效期与上游用量、速率限制无关。
- **Base URL** 是接口地址，通常以 `/v1` 结尾。
- **Token** 是个人 API Key。不要转发、截图、上传到代码仓库或填入不受信任的软件。若泄露，请立即联系管理员撤销。
- **`ROUTER_MODEL`** 只是客户端默认值，不限制可用模型。可修改该变量，也可在请求中直接指定其他模型 ID。

使用现成软件可直接看第 2 节。使用 Python 时，将个人配置保存为脚本同目录下的 `.env` 文件，注意文件名不要带 `.txt`。已有 `.env` 时只更新这三个变量，保留其他配置。使用 Git 的项目请确认 `.env` 已被忽略。

## 2. 在应用中配置

选择支持自定义地址的 **OpenAI Compatible** 服务。填入等号右侧的值，不要把变量名也填进去。

| 软件中的字段 | 填写内容 |
|---|---|
| Base URL / API Base | `ROUTER_BASE_URL` 的值 |
| API Key | `ROUTER_TOKEN` 的值，不加 `Bearer ` 前缀 |
| Model | `ROUTER_MODEL` 的值 |

若软件自动添加 `/v1`，请去掉地址末尾的 `/v1`。先发一句简短的问候。若软件要求 HTTPS，联系管理员获取受支持的入口。

## 3. Python

安装依赖 `python -m pip install openai python-dotenv`，初始化客户端后按需调用。

```python
import os
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()
client = OpenAI(
    base_url=os.environ["ROUTER_BASE_URL"],
    api_key=os.environ["ROUTER_TOKEN"],
    max_retries=0,
)
```

### 查看可用模型

```python
for model in client.models.list():
    print(model.id)
```

列表只包含本次选中的上游 Key 可见的模型。不同 Key 的权限可能不同，列出的模型也不一定支持对话接口。

### 发送一次对话请求

```python
def ask(prompt, model=None):
    result = client.chat.completions.create(
        model=model or os.environ["ROUTER_MODEL"],
        messages=[{"role": "user", "content": prompt}],
    )
    return result.choices[0].message.content

print(ask("你好"))
```

## 4. curl（Bash）

先将第 1 节的三个变量导入当前 Shell。curl 不会自动读取 `.env`。

**查看可用模型**

```bash
curl -sS "$ROUTER_BASE_URL/models" \
  -H "Authorization: Bearer $ROUTER_TOKEN"
```

**发送一次对话请求**

```bash
curl -sS "$ROUTER_BASE_URL/chat/completions" \
  -H "Authorization: Bearer $ROUTER_TOKEN" \
  -H "Content-Type: application/json" \
  -d @- <<EOF
{"model":"$ROUTER_MODEL","messages":[{"role":"user","content":"你好"}]}
EOF
```

## 5. 常见问题

| 现象 | 建议 |
|---|---|
| 找不到 `ROUTER_…` 变量 | 检查 `.env` 的位置、文件名和变量拼写 |
| 连接失败或 404 | 检查地址、路径是否重复拼接 `/v1`。用浏览器打开根地址会返回 404 |
| 400 或模型不可用 | 核对请求参数、模型名和该模型支持的接口。能列出模型不代表一定有推理权限 |
| 401 或 403 | 检查 Token 是否复制完整、过期或被撤销，联系管理员核对账户 |
| 413 | 减小请求体，当前入口最多接收 8 MiB，包含编码和表单开销 |
| 429 | 降低请求频率，仍失败时联系管理员 |
| 502、503、504 或超时 | 记录发生时间，先向管理员核对请求状态。重复提交可能再次计费 |

大批量实验前请与管理员确认额度和并发安排。查询用量、申请续期或报告问题时，提供**用户名、调用时间和时区、模型名、状态码及脱敏错误信息**。不要发送 Token、完整请求头或 `.env` 文件。

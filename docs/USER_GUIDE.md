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
- **模型**是建议值，可用性取决于账户权限。需要其他模型时可以先查询列表。

使用现成软件可直接看第 2 节。使用 Python 时，将个人配置保存为脚本同目录下的 `.env` 文件，注意文件名不要带 `.txt`。已有 `.env` 时只更新这三个变量，保留其他配置。使用 Git 的项目请确认 `.env` 已被忽略。

## 2. 在应用中配置

选择支持自定义地址的 **OpenAI Compatible** 服务。填入等号右侧的值，不要把变量名也填进去。

| 软件中的字段 | 填写内容 |
|---|---|
| Base URL / API Base | `ROUTER_BASE_URL` 的值 |
| API Key | `ROUTER_TOKEN` 的值，不加 `Bearer ` 前缀 |
| Model | `ROUTER_MODEL` 的值 |

若软件自动添加 `/v1`，请去掉地址末尾的 `/v1`。先发一句简短的问候。若软件要求 HTTPS，联系管理员获取受支持的入口。

## 3. 用 Python 发送一次请求

在脚本目录的终端中安装依赖。

```bash
python -m pip install openai python-dotenv
```

将下列代码保存为 `ask.py`。它默认发送一次对话请求，可能产生费用。想先查看模型列表时，运行 `python ask.py models`，这一步不会发起推理。

```python
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv(Path(__file__).with_name(".env"), interpolate=False)
client = OpenAI(
    base_url=os.environ["ROUTER_BASE_URL"],
    api_key=os.environ["ROUTER_TOKEN"],
    max_retries=0,
    timeout=60,
)

if sys.argv[1:] == ["models"]:
    for model in client.models.list().data:
        print(model.id)
else:
    result = client.chat.completions.create(
        model=os.environ["ROUTER_MODEL"],
        messages=[{"role": "user", "content": "请用一句话介绍自己。"}],
    )
    print(result.choices[0].message.content)
    print(result.usage)
```

运行 `python ask.py`，看到回复和用量即表示调用成功。已拿到项目代码的用户也可以在仓库根目录配置 `.env`，安装 `httpx` 和 `python-dotenv` 后执行 `python tests/call_router.py`。两个脚本任选其一。系统环境变量优先于 `.env`。

## 4. 常见问题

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

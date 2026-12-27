# APIRouter

**[强制 Git 同步规则](AGENTS.md)**　一次只在一端开发。开发端提交并推送，另一端用 `git pull --ff-only origin main` 拉取。禁止直接复制或覆盖两端的代码文件。

团队使用的 OpenAI API 网关。成员用各自的 Bearer Token 调用同一个入口，管理员在 Linux 服务器上管理上游 Key。参见[公网 IP 测试与命令速查](docs/README.md)。HTTP 测试入口明文传输 Token 和对话内容，敏感业务请使用 HTTPS。

**0.1.0 已在 Linux 测试环境运行。** 网关只监听 127.0.0.1，Nginx 提供外部入口。满并发附加延迟仍高于目标，生产入口尚待验收。详见 [第二阶段测试手册](docs/12_stage2.md)。

## Windows 本地开发

在仓库根目录使用 PowerShell。下列命令不会请求官方接口。首次初始化使用独立的 .local 目录，保留已有配置。

```powershell
$python = 'E:\code\Env\envs\ml_env\python.exe'
& $python -m pip install -r requirements-dev.txt
& $python -m pytest -q
$env:PYTHONPATH = (Resolve-Path src).Path
$env:APIROUTER_CONFIG_DIR = (New-Item -ItemType Directory -Force .local/config).FullName
if (!(Test-Path .local/config/config.yaml)) {
    Copy-Item config/local.example.yaml .local/config/config.yaml
}
if (!(Test-Path .local/data/apirouter.db)) { & $python -m apirouter init }
& $python -m apirouter status --json
& $python -m apirouter serve
```

本地示例关闭代理和后台对账，空池也能启动。启用实际业务前先核对网络设置，再按 [管理命令](docs/07_cli.md) 添加 Key 和用户。服务不自动读取 .env。单独指定 `python -m pytest -m live --run-live` 才会用仓库 .env 中的 OPENAI_API_KEY 做一次直连模型列表检查。根目录的手工脚本另读系统环境变量。

服务器使用 `config/config.example.yaml`，默认启用代理。`build_release.py` 生成的 ZIP 仅供归档，禁止用来同步代码。

## 一次请求如何处理

```mermaid
flowchart LR
    C[团队客户端] -->|测试 HTTP 或生产 HTTPS| N[Nginx]
    N -->|本机 HTTP| G[FastAPI]
    G -->|读取用户权限| Y[users.yaml]
    G <-->|凭据、状态、用量| D[(SQLite)]
    G -->|至多一次| P[宿主机代理]
    P --> O[OpenAI]
    A[管理员 CLI] --> Y
    A --> D
```

默认按优先级从高到低、同级按 ID 从小到大选第一把可用 Key。上游拒绝本次请求时，客户端收到错误，后续请求按更新后的状态选 Key。流式响应边到边发。上游没有返回用量时，统计结果标记为未知。

## 按任务阅读

| 我要做什么 | 文档 |
|---|---|
| 已收到个人配置，开始使用 API | [用户使用手册](docs/USER_GUIDE.md) |
| 在服务器录入 Key，用 Windows 测试 | [快速测试](docs/README.md) |
| 确认范围、规模和明确推迟的功能 | [01 需求](docs/01_requirements.md) · [历次决策](docs/decisions.md) |
| 从代码结构开始开发 | [02 架构](docs/02_architecture.md) · [11 开发计划](docs/11_development_plan.md) |
| 设计表、事务及保留策略 | [03 数据库](docs/03_database.md) |
| 排查选钥、错误和连续对话 | [04 路由](docs/04_routing.md) |
| 新增供应商或接入官方对账 | [05 Provider](docs/05_providers.md) |
| 使用 curl 或 Python SDK | [06 HTTP API](docs/06_api.md) |
| 导入 Key、签发 Token、查统计 | [07 CLI](docs/07_cli.md) · [08 配置](docs/08_configuration.md) |
| 在阿里云 Linux 上部署和恢复 | [09 部署](docs/09_deployment.md) |
| 验收功能和性能 | [10 测试](docs/10_testing.md) |

生产栈为 Python 3.12、Conda、`requirements.txt`、FastAPI、HTTPX、标准库 `sqlite3`、systemd 和 Nginx。域名、证书、代理端口及密钥均由部署环境提供。

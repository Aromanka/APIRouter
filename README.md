# APIRouter

私有团队的 OpenAI API 网关。团队成员用各自的 Bearer Token 调用同一个域名，管理员在 Linux 服务器上管理上游 Key。客户端可用 OpenAI SDK 或 curl。

> **当前阶段为设计定稿。** 仓库尚未实现网关、CLI 或部署脚本。下列文档约定首版行为，命令与配置供实施和验收使用。已有的 [test_openai_key.py](test_openai_key.py) 只测试官方模型列表的访问权限，会发起真实网络请求。

## 一次请求如何处理

```mermaid
flowchart LR
    C[团队客户端] -->|HTTPS| N[Nginx]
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

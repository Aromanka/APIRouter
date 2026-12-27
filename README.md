# APIRouter

APIRouter 是团队共享的 OpenAI API 网关。拿到个人配置后，请按[用户使用手册](docs/USER_GUIDE.md)发送第一次请求。

## 安装与部署

在 Linux 服务器上激活 Python 3.12 环境，在仓库根目录安装依赖和网关。

```bash
python -m pip install -r requirements.txt
python -m pip install -e .
```

按 [Linux 部署指南](docs/09_deployment.md) 设置 `APIROUTER_CONFIG_DIR` 和代理地址，首次部署时运行 `apirouter init`，再用 systemd 启动服务，通过 Nginx 提供 HTTPS 入口。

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

# 09 · Linux 单机部署与恢复

首次测试请先看 [第二阶段操作步骤](12_stage2.md)。示例以阿里云轻量 Linux、可用域名、Nginx、systemd、Conda 和已有出站代理为前提。模板位于 deploy/。用实际域名、证书、环境路径和代理端口替换示例。不要将生产密钥填入示例文件。

## 网络和目录

```mermaid
flowchart LR
    A[客户端] -->|HTTPS 443| B[Nginx]
    B -->|127.0.0.1:8000| C[Uvicorn 单进程]
    C --> D[宿主机 HTTP 或 SOCKS5 代理]
    D -->|HTTPS| E[OpenAI]
    F[systemd] --> C
    C --> G[(本地 SQLite)]
```

公网只开放需要的 HTTPS 和受控运维入口。HTTP 端口按证书验证或跳转需要配置。网关进程、代理、数据库和健康检查均不公开。复用已有 Nginx 配置时先检查同名虚拟主机和已有匹配路径。

| 服务器路径 | 维护方式 |
|---|---|
| `/opt/apirouter/app/` | 仓库代码、迁移、依赖。服务账户只读 |
| `/opt/apirouter/config/` | 生产 YAML。管理命令可写，其他用户无访问权 |
| `/opt/apirouter/data/` | 运行库、WAL、备份。目录建议 0700 |
| `/opt/apirouter/secrets/master.key` | 单独保管，文件建议 0600 |
| `/run/apirouter/` | systemd 创建，存放重载确认等临时状态 |

## 环境准备

以有权限的部署用户准备目录和独立的 `apirouter` 系统账户。示例 Conda 前缀须允许服务账户遍历且可执行。安装依赖时包含 HTTPX SOCKS 支持和 multipart 解析库。

```bash
cd /opt/apirouter/app
conda create -n apirouter python=3.12
conda activate apirouter
python -m pip install -r requirements.txt
python -m pip install -e .
python -c "import sys,sqlite3; print(sys.executable,sqlite3.sqlite_version)"
command -v apirouter
export APIROUTER_CONFIG_DIR=/opt/apirouter/config
```

记录实际 CLI 绝对路径。安装[配置示例](08_configuration.md)，首次运行 `apirouter init` 初始化主密钥、用户文件及数据库。检查其权限、SQLite 运行库版本、代理监听地址和磁盘余量。运行 `apirouter config show` 核对脱敏结果。管理员执行写操作时使用相同配置路径和服务身份，避免产生权限不一致的文件。

## systemd 单元

示例放在 `/etc/systemd/system/apirouter.service`。替换 ExecStart 中的绝对路径，无需交互式激活环境。关闭 Uvicorn 逐请求访问日志。程序处理 SIGHUP 时只重载用户。

```ini
[Unit]
Description=APIRouter private API gateway
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=apirouter
Group=apirouter
WorkingDirectory=/opt/apirouter/app
Environment=APIROUTER_CONFIG_DIR=/opt/apirouter/config
Environment=PYTHONUNBUFFERED=1
RuntimeDirectory=apirouter
RuntimeDirectoryMode=0700
UMask=0077
ExecStart=/opt/conda/envs/apirouter/bin/apirouter serve
ExecReload=/bin/kill -HUP $MAINPID
Restart=on-failure
RestartSec=5
TimeoutStopSec=75
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
```

按 [systemd 重启语义](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html)配置异常恢复。服务收到终止信号后停止接收新请求，最多等待 60 秒，余下时间用于收尾。长流可能被中断，不自动重放。运行日志写入 journal，限制为脱敏的启动、状态、告警和维护事件。

## Nginx 虚拟主机

下列片段放在 http 上下文。证书链和私钥示例路径需替换，续期沿用服务器现有机制。仅转发 `/v1/`，保留路径前缀。首版建议请求体上限为 64 MiB，可随机器容量调整。

```nginx
server {
    listen 443 ssl;
    server_name api.example.com;
    ssl_certificate     /etc/nginx/tls/api.example.com/fullchain.pem;
    ssl_certificate_key /etc/nginx/tls/api.example.com/privkey.pem;
    access_log off;

    location /v1/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_buffering off;
        proxy_request_buffering off;
        proxy_next_upstream off;
        proxy_ignore_client_abort off;
        proxy_intercept_errors off;
        proxy_connect_timeout 15s;
        proxy_read_timeout 660s;
        proxy_send_timeout 120s;
        gzip off;
        client_max_body_size 64m;
    }
    location / { return 404; }
}
```

[代理模块](https://nginx.org/en/docs/http/ngx_http_proxy_module.html)的读取超时针对相邻读取间隔。660 秒给应用的 600 秒上游空闲超时留下返回错误的时间。禁用[访问日志](https://nginx.org/en/docs/http/ngx_http_log_module.html)后仍需检查错误日志和 journal，避免外部系统长期保留逐请求明细。Nginx 转发上传上限也要在应用读取请求体时按实际字节数执行，避免并发上传耗尽内存。

## 上线和排查

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now apirouter
sudo systemctl status apirouter
curl -fsS http://127.0.0.1:8000/health/live
curl -fsS http://127.0.0.1:8000/health/ready
sudo nginx -t && sudo systemctl reload nginx
sudo journalctl -u apirouter -n 100 --no-pager
```

`live` 仅判断进程存活。`ready` 检查配置、密钥和数据库，正常返回 200，关键依赖异常返回 503。二者不发上游请求。空池时服务可就绪，业务返回 503。用 [CLI](07_cli.md) 添加凭据，按[验收方案](10_testing.md)核对公网健康路径不可达、TLS、SSE 首段和取消行为。

| 症状 | 先检查 |
|---|---|
| 502 | 本机 ready、systemd、出站代理、上游 Key 健康码。禁止临时改为直连 |
| 503 | 用户配置、数据库可读性、候选状态和原资源绑定 |
| 流到最后才显示 | 使用 curl -N，对比本机和 Nginx，检查压缩、缓冲及其他反代 |
| 统计缺失 | 区分业务方未要求 usage、中途断流、数据库写入失败 |

## 升级、备份与回滚

1. 记录当前代码版本和依赖，检查最近成功备份。停服后通过原 CLI 执行 `apirouter db backup`，分别备份用户和系统 YAML，主密钥独立保存。单机本地副本无法防整盘丢失。
2. 切换到已验收版本，更新 Conda 环境内的依赖，执行 `apirouter db version` 和 `apirouter db upgrade`。迁移失败不启动新代码。成功后启动并核对 ready、用户、Key 数及脱敏统计。
3. 恢复时先停服务并保留故障现场。`apirouter db restore <FILE>` 在独立路径校验数据库、版本、外键和密钥可解密性，确认无明细后再替换。不得让旧 WAL 或 SHM 文件与恢复库混用。回滚时配套恢复兼容的代码、环境、YAML 和主密钥。
4. 恢复点后的撤销、禁用和轮换可能丢失。重新对外开放前核对失效凭据、用户状态和可续聊绑定。只接受校验通过的副本。每日备份保留三份，校验失败或空间不足时告警，不提前删除最后可用副本。详见[备份约束](03_database.md)。

# 第二阶段服务器测试

当前版本 0.1.0 用于单机联调。上传 `dist/APIRouter-stage2.zip` 即可。压缩包包含源码、迁移、配置样例、systemd、Nginx、测试及说明。生产凭据由服务器单独录入。保留原有代理、域名和证书，先在回环地址验收。

## 本地验证记录

Windows，Python 3.10.20，SQLite 3.53.4。使用指定的 ml_env 解释器，默认 pytest 运行 51 项离线测试，另跳过 1 项真实调用。已测试 SDK Chat Completions、11 个接口的模拟转发、一次发送、代理不可用、Token 轮换、续聊归属、热加载、连接取消、备份恢复及模拟官方报表。两个本地 Uvicorn 进程内实例通过真实 TCP 连接检查了 SSE 首段和客户端取消。

获准的单次官方 `GET /v1/models` 在 Windows 本地直连时约 15 秒后得到网关 504。没有收到官方鉴权结果，未重试、未发起推理。测试通过临时实例在内存中读取本地 .env。生产服务只用 SQLite 中的凭据，显式配置出站代理。服务器测试不要复制本地 .env，也不要用直连测试脚本代替下述代理检查。

### 离线性能抽测

在仓库根目录执行 `python -m pytest -q -s tests/bench_local.py`。模拟上游固定等待 20 毫秒。同一台机器、同一事件循环内使用 ASGITransport 和 MockTransport，100 用户、100 把模拟 Key。每组预热 1 次后发出 400 次 GET，成功 400 次，模拟上游收到 400 次。附加时间用每次调用耗时减去该次模拟等待，包含测试客户端及统计收尾。

| 发压方式 | 实测 RPS | 端到端 P95 | 扣除模拟等待 P95 |
|---|---:|---:|---:|
| 以 50 RPS 调度 | 50.0 | 59.6 ms | 27.5 ms |
| 100 并发持续发送 | 179.0 | 614.7 ms | 603.3 ms |

满并发延迟超过 50 ms 目标。服务器须复测磁盘写延迟、SQLite 写事务等待、线程调度及 Nginx 入口。当前保留逐请求事务，不降低同步写入强度。100 条 SSE 持续 10 分钟、长时间内存与连接回收、真实管理报表、真实推理、TLS 和公网隔离尚待验收。完整门槛见 [10 测试](10_testing.md)。

## 首次部署

以下示例假设服务器上已创建专用账户 apirouter，Conda 位于 /opt/conda。先核对实际路径。新机以有权限的用户准备目录，代码只需给服务账户读权限。升级已有实例请按 [09 备份和回滚](09_deployment.md)，保留旧配置及数据库。

```bash
sudo install -d -m 755 /opt/apirouter/app
sudo install -d -m 700 -o apirouter -g apirouter /opt/apirouter/{config,data,secrets}
sudo unzip -n APIRouter-stage2.zip -d /opt/apirouter/app
cd /opt/apirouter/app
conda create -n apirouter python=3.12
conda activate apirouter
python -m pip install .
command -v apirouter
python -c 'import sys,sqlite3; print(sys.executable,sqlite3.sqlite_version)'
```

在具备构建权限的环境安装包，确认服务账户能执行该环境中的命令。若部署用户对 app 无写权限，可先在可写的解压副本安装。核对 [SQLite 版本要求](03_database.md)。可在独立测试环境安装 `requirements-dev.txt` 后运行 `python -m pytest -q` 和上述基准测试。

```bash
sudo -u apirouter cp -n config/config.example.yaml /opt/apirouter/config/config.yaml
sudo -u apirouter chmod 600 /opt/apirouter/config/config.yaml
sudo -u apirouter vi /opt/apirouter/config/config.yaml
```

核对 `proxy.enabled: true` 和 `proxy.url`，填写宿主机实际 HTTP 或 SOCKS5 地址。确认配置中的端口和数据库路径。若未准备对账，可以把 `sync.enabled` 设为 false。无 Admin Key 的账户自动跳过。

下列命令使用同一账户和配置目录。首次初始化会创建空用户文件、主密钥和九张表，已有库拒绝重复初始化。将主密钥与数据库分开保管。交互命令只在管理员终端显示下游 Token。

```bash
router() {
  sudo -u apirouter env APIROUTER_CONFIG_DIR=/opt/apirouter/config \
    /opt/conda/envs/apirouter/bin/apirouter "$@"
}
router init
router config show --json
router db version
router keys add --name first
router users create alice
router tokens create alice --name laptop
router status --json
router serve
```

## 本机验收

另开一个终端检查。前两条不访问上游。第三条未带凭据，预期返回 401。最后一条会通过网关使用服务器代理向官方发送一次模型列表请求。只在允许访问官方时运行，输入刚签发的下游 Token。不要用上游 Key 作为网关的 Bearer Token。

```bash
curl -fsS http://127.0.0.1:8000/health/live
curl -fsS http://127.0.0.1:8000/health/ready
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/v1/models
read -rsp 'Router Token ' ROUTER_TOKEN
printf 'Authorization: Bearer %s\n' "$ROUTER_TOKEN" | \
  curl --retry 0 -sS -H @- -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/v1/models
unset ROUTER_TOKEN
```

- 200 可列模型。用 `router keys list --json`、`router usage today --json` 核对。模型列表通常没有 token 用量。
- 401 或 403 检查下游 Token、到期时间、用户状态。502 检查代理监听及 Key 健康状态。503 检查候选、主密钥、数据库、续聊归属。504 检查代理到官方的连接与超时。超时不代表 Key 已失效。
- 用 Ctrl+C 停止前台实例，确认 `router db backup` 可产生干净快照。核对 `deploy/apirouter.service` 中的路径，再按 [09 部署](09_deployment.md) 启用 systemd。避免同时运行两个实例。
- 替换 `deploy/nginx.conf` 的域名与证书路径。验证公网健康路径不可达、业务路径需要鉴权，测试 SSE 和中断。确认费用授权后再做真实推理。上线前完成其余验收。

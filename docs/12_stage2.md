# 第二阶段服务器测试

当前版本 0.1.0 用于单机联调。严格遵守 [Git 同步规则](../AGENTS.md)。已有服务器仓库在 `/root/code/APIRouter`，确认工作区干净后用 `git pull --ff-only origin main` 更新。生产凭据由服务器单独录入。保留原有代理、域名和证书，先在回环地址验收。

## 服务器实测和当前状态

当前服务和 CLI 直接使用 Conda 的 `ml_env`，日常操作见[快速测试](README.md)。以下历史数据来自切换前的独立 venv。Ubuntu 22.04 x86_64，Python 3.11.15、SQLite 3.53.2。2 核、1608 MiB 内存、2 GiB 交换空间，40 GiB 系统盘剩余约 8 GiB。重启后可用内存约 694 MiB。此前 Conda 创建环境停在索引阶段，未确认 SSH 中断的根因。安装和压测均用 systemd 限制内存。

- 服务器默认测试 61 项通过，1 项真实调用跳过。Ruff、pip check、在线备份、用户配置热重载及临时服务停启通过。
- `/health/live` 和 `/health/ready` 均为 200，匿名 `/v1/models` 返回 401。测试实例未导入真实 Key，未签发生产 Token。空池通过健康检查只表示服务和本地依赖可用。
- 早期两次模型列表请求返回 HTTP 403，第二次诊断识别到 `unsupported_country_region_territory`。Mihomo 修复后，服务器上的隔离网关经宿主机代理请求官方模型列表，官方与网关均返回 HTTP 200，共收到 95 个模型。详情见本页 Mihomo 修复后的验收记录。

短请求使用下文的进程内模拟方法，100 名用户、100 把模拟 Key，每组 400 次成功、400 次上游发送，不含一次预热。测试结果不代表公网、Nginx 或真实代理延迟。

| 服务器场景 | 实测 RPS | 端到端 P95 | 扣除模拟等待 P95 |
|---|---:|---:|---:|
| 以 50 RPS 调度 | 50.0 | 26.0 ms | 5.3 ms |
| 100 并发持续发送 | 286.1 | 393.3 ms | 372.7 ms |

正常负载的延迟达到目标。满并发时仍超过 50 ms，尚不满足全部发布条件。增加分项计时后复测，100 并发吞吐 295.2 RPS，附加延迟 P95 为 336.58 ms。选钥和收尾共用一个数据库工作线程，进入两项操作前的排队时间 P95 分别为 228.09 ms 和 224.14 ms，实际执行 P95 分别为 2.68 ms 和 3.86 ms。各分位数不能直接相加。保持 50 RPS 时，对应排队时间 P95 降至 0.54 ms 和 0.28 ms，附加延迟 P95 为 6.27 ms。下一轮可比较独立读写线程的效果，同时验证在途请求与管理操作的状态一致性。

### 已建测试环境的管理

在已有测试配置的服务器上，以下安装和配置只需做一次。Conda 只保存配置目录路径。可编辑安装使用仓库里的服务脚本，更新代码后用 `apirouter restart` 让服务加载新代码。

```bash
cd /root/code/APIRouter
conda activate ml_env
python -m pip install --no-build-isolation -e .
conda env config vars set -n ml_env APIROUTER_CONFIG_DIR="$HOME/.local/share/apirouter-stage2/config"
conda deactivate
conda activate ml_env
apirouter status --json
```

`apirouter start` 通过 systemd 在后台运行当前环境的网关。`apirouter stop` 只停止 `apirouter-stage2` 临时服务。服务不随主机重启自动启动，只允许回环网络，内存上限 256 MiB，单次上传上限 8 MiB。可用 `journalctl -u apirouter-stage2` 查看日志。数据库和主密钥分别保留在 `~/.local/share/apirouter-stage2/` 下的 `data` 和 `secrets` 目录。生产部署仍按 [09 部署](09_deployment.md) 使用独立账户。

### Nginx 流式测试

Linux 需安装 Nginx 与 OpenSSL。在已安装 requirements-dev.txt 的环境中用 `python -m pytest -qs tests/bench_sse.py` 单独执行。设置 `SSE_SECONDS=2` 可先做短测。测试从仓库模板生成仅在本机临时端口监听的独立 Nginx，用临时证书验证 TLS，经网关连接模拟上游。首个事件到达全部 100 个客户端后开始计时。每条流校验事件顺序、结束标记和数据库成功记录。

服务器实测通过。100 条流均在 1.093 秒内收到首个事件，随后同时维持 600 秒，100 次请求全部成功，上游实际接收 100 次，结束后模拟上游活跃流为 0。测试总耗时 603.25 秒。临时 Nginx 拒绝了健康路径请求（404），匿名业务请求返回 401。主机已有的 Nginx 实例没有参与测试。

## 本地验证记录

Windows，Python 3.10.20，SQLite 3.53.4。使用指定的 ml_env 解释器，默认 pytest 运行 61 项离线测试，另跳过 1 项真实调用。已测试 SDK Chat Completions、11 个接口的模拟转发、一次发送、代理不可用、Token 轮换、续聊归属、热加载、连接取消、备份恢复及模拟官方报表。两个本地 Uvicorn 进程内实例通过真实 TCP 连接检查了 SSE 首段和客户端取消。

获准的单次官方 `GET /v1/models` 在 Windows 本地直连时约 15 秒后得到网关 504。没有收到官方鉴权结果，未重试、未发起推理。测试通过临时实例在内存中读取本地 .env。生产服务只用 SQLite 中的凭据，显式配置出站代理。服务器测试不要复制本地 .env，也不要用直连测试脚本代替下述代理检查。

### 其他机器可选的独立 venv 方案

先看 `free -h`、`df -h .` 和现有服务资源占用。若可用内存只有数百 MiB，优先复用已经安装且 SQLite 满足要求的 Python，通过 venv 隔离依赖，避免在小机器上同时解析 Conda 的全量包索引。以下命令用于临时测试，不会启动公网服务。将 BASE_PY 替换为实际的解释器路径。

```bash
umask 077
export STAGE="$HOME/.local/share/apirouter-stage2"
export APIROUTER_CONFIG_DIR="$STAGE/config"
mkdir -p "$APIROUTER_CONFIG_DIR"
BASE_PY="$HOME/miniconda3/envs/ml_env/bin/python"
"$BASE_PY" -c 'import sqlite3,sys; print(sys.version, sqlite3.sqlite_version)'
"$BASE_PY" -m venv "$STAGE/venv"
PY="$STAGE/venv/bin/python"
"$PY" -m pip install --no-cache-dir --only-binary=:all: -r requirements-dev.txt
"$PY" -m pip install --no-cache-dir --no-deps -e .
"$PY" -m pytest -q
```

测试目录中单独创建 config.yaml，数据库、主密钥及备份用默认相对位置。按本机实际端口调整代理，避免覆盖已有配置。

```yaml
server:
  port: 18000
  max_body_bytes: 8388608
proxy:
  enabled: true
  url: http://127.0.0.1:7890
sync:
  enabled: false
backup:
  enabled: false
```

在仓库根目录用 `PYTHONPATH=src "$PY" -m apirouter init` 首次初始化，再用 `PYTHONPATH=src "$PY" -m apirouter serve` 启动。只监听 127.0.0.1。通过 SSH 标准输入进行单次内存连通性检查时，远端测试参数为 `-m pytest -q -s tests/test_live.py -m live --run-live --live-key-stdin --live-proxy-config "$APIROUTER_CONFIG_DIR" --tb=no`。仅在获得真实调用授权后使用。该模式只接受已启用、无认证的回环代理和非终端输入。临时实例只继承代理设置，真实 Key 不写到数据库，测试只允许一次官方模型列表 GET。保持 SSH 主机身份校验，不要把 Key 写入命令、仓库、日志或环境配置。

### 离线性能抽测

在仓库根目录执行 `python -m pytest -q -s tests/bench_local.py`。模拟上游固定等待 20 毫秒。同一台机器、同一事件循环内使用 ASGITransport 和 MockTransport，100 用户、100 把模拟 Key。每组预热 1 次后发出 400 次 GET，成功 400 次，模拟上游收到 400 次。附加时间用每次调用耗时减去该次模拟等待，包含测试客户端及统计收尾。

| 发压方式 | 实测 RPS | 端到端 P95 | 扣除模拟等待 P95 |
|---|---:|---:|---:|
| 以 50 RPS 调度 | 50.0 | 59.6 ms | 27.5 ms |
| 100 并发持续发送 | 179.0 | 614.7 ms | 603.3 ms |

满并发延迟超过 50 ms 目标。当前保留逐请求事务，不降低同步写入强度。长期稳定性、真实管理报表、真实推理、生产证书和公网隔离尚待验收。完整门槛见 [10 测试](10_testing.md)。

## 首次部署

以下示例假设服务器上已创建专用账户 apirouter，Conda 位于 /opt/conda。先核对实际路径。新机以有权限的用户准备目录，代码只需给服务账户读权限。升级已有实例请按 [09 备份和回滚](09_deployment.md)，保留旧配置及数据库。

```bash
sudo install -d -m 755 -o "$(id -un)" -g "$(id -gn)" /opt/apirouter/app
sudo install -d -m 700 -o apirouter -g apirouter /opt/apirouter/{config,data,secrets}
git clone --branch main git@github.com:Aromanka/APIRouter.git /opt/apirouter/app
cd /opt/apirouter/app
git config --local pull.ff only
conda create -n apirouter python=3.12
conda activate apirouter
python -m pip install .
command -v apirouter
python -c 'import sys,sqlite3; print(sys.executable,sqlite3.sqlite_version)'
```

使用有 Git 访问权和构建权限的部署账户，确认服务账户能执行该环境中的命令。核对 [SQLite 版本要求](03_database.md)。可在独立测试环境安装 `requirements-dev.txt` 后运行 `python -m pytest -q` 和上述基准测试。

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

## 2026-12-26 Mihomo 出站故障修复

### 故障与定位

服务器的 Mihomo 正常监听 `127.0.0.1:7890`。通过该代理请求 `www.example.com` 和 `api.openai.com/v1/models` 都得到 `CONNECT=200 upstream=000`，TLS 握手期间连接被关闭。APIRouter live 测试只打印 `Gateway HTTP 502`。Mihomo 日志显示两条请求都由 `LILISI` 出站处理，建立会话时遇到 `dns resolve failed: couldn't find ip`。

现有节点域名能通过服务器的 DNS 解析。Mihomo 配置的两个节点解析服务中，一个返回空答案，另一个超时。在隔离的 Mihomo 实例中换用能解析节点地址的 DNS 后，原节点的 TCP 端口仍拒绝连接。使用同样的隔离环境测试了服务器已有的备用订阅，选出一个能访问 OpenAI 模型列表接口的节点。

### 服务器配置改动

- 在 `/root/clashctl/data/mixin.yaml` 的 `proxies.append` 中加入验证过的备用节点，命名为 `APIRouter-OpenAI`。
- 在 `rules.prepend` 首位加入 `DOMAIN,api.openai.com,APIRouter-OpenAI`，使模型列表请求优先命中该规则。
- 将 `dns.proxy-server-nameserver` 设为 `223.5.5.5` 和 `119.29.29.29`，用于解析 Mihomo 的出站节点地址。
- 通过 clashctl 合并并校验运行配置，随后重启 Mihomo。改动前的 `mixin.yaml` 和 `runtime.yaml` 保存在服务器的 `/root/clashctl/archives/apirouter-openai-qmrdat31/`。需要回滚时，先备份当前配置并核对后续改动，再恢复这两个文件并重启 `mihomo.service`。

### 修复后验收

- 通过正式监听端口 `127.0.0.1:7890` 发起一次无凭据的模型列表请求，得到 `CONNECT=200 upstream=401`。
- 在服务器重跑 `tests/test_live.py`，使用故意无效的测试 Key，观察到 `Official HTTP 401` 和 `Category invalid_api_key`。测试仍以 `Gateway HTTP 502` 结束，这是网关对上游认证失败的映射。官方状态行证明这次请求已到达上游并收到响应。
- 2026-12-26，基于提交 `bd1e372` 在服务器执行真实 Key 验收。隔离网关继承服务器配置中的 `127.0.0.1:7890` 代理，测试只发出一次 `GET /v1/models`。官方返回 HTTP 200，网关也返回 HTTP 200，客户端收到 95 个模型。Live 测试耗时 1.64 秒。真实 Key 经 SSH 标准输入传入内存。模型列表权限已验证，真实推理权限待验。
- 随后重新运行服务器默认测试，61 项离线测试通过，1 项真实测试按默认设置跳过。现有回环测试服务的就绪检查正常。

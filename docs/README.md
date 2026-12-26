# 在 Windows 上测试服务器的 APIRouter

适用于已经安装好 [Stage 2 环境](12_stage2.md) 的单机实验。使用两个终端，A 管理服务器并保持 SSH 隧道，B 在 Windows 发送请求。无需开放安全组端口或修改 Nginx。

```text
Windows 127.0.0.1:18081 → SSH → 服务器 127.0.0.1:18000 → Mihomo 127.0.0.1:7890 → OpenAI
```

2026-12-26 实测，Windows 经隧道访问两个健康接口均返回 200，匿名访问模型列表返回 401。服务器通过代理无凭据访问官方模型列表也返回 401。此次检查时 Key 池、用户和有效 Token 均为空。每把新 Key 的权限需要分别验证。

## 1. 终端 A 连接服务器

在 Windows PowerShell 中输入 SSH 登录目标，例如 `root@服务器地址`。核对主机指纹，保持此窗口打开。若本地端口冲突，同时更换下面命令和终端 B 中的 18081。

```powershell
$target = Read-Host 'SSH user@host'
ssh.exe -o ExitOnForwardFailure=yes -L 127.0.0.1:18081:127.0.0.1:18000 $target
```

登录后在服务器 Bash 中执行。每次重新登录都要设置目录和函数。

```bash
cd /root/code/APIRouter || exit
export STAGE="$HOME/.local/share/apirouter-stage2"
export APIROUTER_CONFIG_DIR="$STAGE/config"
router() { "$STAGE/venv/bin/apirouter" "$@"; }
systemctl is-active mihomo
bash deploy/stage2.sh status
router users list
router keys list
```

代理和网关应为 `active`，数据库应为 `ok`。如果网关已停且没有其他实例占用 18000，运行 `bash deploy/stage2.sh start`，然后复查状态。临时服务不随主机重启自动启动。已有环境无需再次初始化。

## 2. 终端 B 先验证隧道

使用 **PowerShell 7**，后续本机命令都在这个窗口执行。

```powershell
$base = 'http://127.0.0.1:18081'
foreach ($path in 'health/live','health/ready','v1/models') {
    curl.exe -q --noproxy '*' --max-time 5 -sS -o NUL -w "$path %{http_code}\n" "$base/$path"
}
```

预期依次为 **200、200、401**。如果结果不同，先检查 A 窗口的 SSH 连接和服务状态，暂缓输入凭据。

## 3. 在 A 录入上游 Key，签发下游 Token

在交互终端逐条运行，每次看到 `Upstream Key` 再粘贴一把普通 OpenAI API Key，输入时无回显。按实际数量重复添加，记下列表中的 ID。不要将 Key 写入命令行、仓库或本机测试脚本。

```bash
router keys add --name lab-01
router keys add --name lab-02
router keys list --json
```

首次创建实验用户并确认输出 `Users reloaded`。重做实验时如已存在该用户，先核对身份，跳过创建。下面签发一枚两小时有效的网关 Token。

```bash
router users create lab
router tokens create lab --name windows --expires-at "$(date -u -d '+2 hours' +%FT%TZ)"
router tokens list --user lab
```

仅将生成的**网关 Token** 输入 B。不要分享终端截图或录屏。若用户重载失败，先检查 `router config reload`。

## 4. 在 B 验证模型权限

每次执行最后三行会发出一次模型列表请求。PowerShell 将 Token 保留在当前进程内存中。请求绕过本机代理并禁用重定向和重试。

```powershell
$token = Read-Host 'Router Token' -MaskInput
$request = @{
    Headers = @{ Authorization = "Bearer $token" }
    NoProxy = $true
    MaximumRedirection = 0
    MaximumRetryCount = 0
    TimeoutSec = 60
    ErrorAction = 'Stop'
}
$models = $null
$models = Invoke-RestMethod @request -Uri "$base/v1/models"
$models.data.id | Sort-Object
```

成功返回的是本次所选 Key 可见的模型。若请求报错，请勿使用上次保留的模型列表判断结果。

**逐把验证**。网关优先选择优先级高的可用 Key，同级按 ID 升序选择。多次请求可能始终命中第一把。在 A 运行 `router keys list --json` 和 `router usage key 1 --json` 对比请求前后的状态与计数，示例中的 1、2 均应替换成实际 ID。仅在独占且初始为空的实验池中，可执行 `router keys disable 1`，在 B 重发模型列表请求，再检查 `router usage key 2 --json`。逐把测试时只保留目标 Key 启用。测试后用 `router keys enable 1` 恢复本次暂停的 Key。不要改动其他用户的 Key。

## 5. 可选，在 B 发起一次真实推理

**此步骤可能产生费用。** 确认预算后，从刚返回的列表中选择有权限且支持 Responses 的文本模型。只测试连通性时跳过本节。

```powershell
$model = Read-Host 'Model ID'
if ($model -notin $models.data.id) { throw 'Check the model ID' }
$body = @{ model = $model; input = 'Reply only OK'; max_output_tokens = 64; store = $false } | ConvertTo-Json
$result = $null
$result = Invoke-RestMethod @request -Method Post -Uri "$base/v1/responses" -ContentType 'application/json' -Body $body
$result.status
$result.output.content.text
$result.usage
```

在 A 用 `router usage user lab --json` 和 `router usage today --json` 复核。模型列表成功仅证明有列举权限。推理应单独检查完成状态、文本及用量。超时后先核对记录，重复发送可能再次计费。

| 现象 | 优先检查 |
|---|---|
| 连接失败 | SSH 窗口、端口占用、服务监听和就绪状态 |
| 携带 Token 仍返回 401 或 403 | 网关 Token、到期时间、用户状态和权限 |
| 502 或 504 | Mihomo、上游响应、Key 健康状态及代理超时 |
| 503 | 是否有可用 Key、数据库与主密钥状态 |

## 6. 收尾

1. 在 B 运行 `Remove-Variable token,request -ErrorAction SilentlyContinue`，清空剪贴板中的凭据并关闭该窗口。
2. 在 A 用 `router tokens list --user lab` 确认本次 Token ID，再运行 `router tokens revoke 3`，将 3 换成该 ID。按需要禁用实验 Key。禁用和停服都会保留数据库中的加密凭据。
3. 如需停止测试服务，执行 `bash deploy/stage2.sh stop`。在 A 输入 `exit` 关闭隧道。单独关闭 SSH 不会停止服务。

更多资料见 [管理员 CLI](07_cli.md)、[接口与 SDK](06_api.md)、[路由策略](04_routing.md)、[测试标准](10_testing.md) 和 [生产部署](09_deployment.md)。

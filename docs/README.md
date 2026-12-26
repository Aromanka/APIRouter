# APIRouter 快速测试

打开两个 Windows PowerShell 7 窗口。A 管理服务器，B 在本地测试。

## A · 登录服务器

```powershell
ssh -o ExitOnForwardFailure=yes -L 127.0.0.1:18081:127.0.0.1:18000 root@服务器地址
```

将 `服务器地址` 换成实际地址。登录后保持窗口打开。以下命令可在任意目录运行。

```bash
conda activate ml_env
apirouter status
```

如果 `online` 为 `False`，执行 `apirouter start`。以后每次登录只需激活环境。

### 添加 Key 和测试用户

逐条执行，看到 `Upstream Key` 提示后再粘贴上游 Key。每把 Key 使用不同名称。

```bash
apirouter keys add --name lab-01
apirouter keys list
apirouter users create lab
apirouter tokens create lab --name windows --expires-at "$(date -u -d '+2 hours' +%FT%TZ)"
```

已有 `lab` 用户时跳过创建。最后一条命令生成有效期两小时的**网关 Token**。只把这枚 Token 输入 B，上游 Key 留在服务器。

## B · 本地调用

```powershell
$base = 'http://127.0.0.1:18081/v1'
$token = Read-Host 'Router Token' -MaskInput
$headers = @{ Authorization = "Bearer $token" }
$models = Invoke-RestMethod -NoProxy -MaximumRedirection 0 -Headers $headers -Uri "$base/models"
$models.data.id | Sort-Object
```

看到模型列表说明当前选中的 Key 可以列出模型。多把 Key 默认按优先级和 ID 顺序选择，重复请求可能使用同一把。

如需测试推理，选择支持 Responses 的模型。下面的请求可能产生费用。

```powershell
$model = Read-Host 'Model ID'
$body = @{ model = $model; input = 'Reply only OK'; max_output_tokens = 64; store = $false } | ConvertTo-Json
$result = Invoke-RestMethod -NoProxy -MaximumRedirection 0 -Headers $headers -Uri "$base/responses" -Method Post -ContentType 'application/json' -Body $body
$result.output.content.text
```

## 服务器常用命令

| 操作 | 命令 |
|---|---|
| 启动、停止、重启 | `apirouter start`、`apirouter stop`、`apirouter restart` |
| 查看状态和今日用量 | `apirouter status`、`apirouter usage today` |
| 暂停、恢复某把 Key | `apirouter keys disable 1`、`apirouter keys enable 1` |
| 查看、撤销 Token | `apirouter tokens list --user lab`、`apirouter tokens revoke 3` |

将示例 ID 换成列表中的实际 ID。测试结束后撤销实验 Token，关闭两个窗口。SSH 断开后服务继续运行，服务器重启后需手动启动。

[全部管理命令](07_cli.md) · [服务器配置](12_stage2.md) · [SDK 示例](06_api.md)

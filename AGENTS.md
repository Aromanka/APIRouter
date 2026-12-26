# APIRouter 强制同步规则

本规则适用于所有开发者和自动化助手，覆盖脚本、源码、测试、迁移、部署模板、文档和仓库规则本身。GitHub 的 `origin/main` 是两端共享的代码来源。

1. **先核对，后修改。** 开工前在本地和服务器仓库分别运行 `git status --short --branch`、`git fetch origin main` 和 `git rev-parse HEAD origin/main`。核对远端地址、当前分支和未跟踪文件。仅对干净且可快进的 main 执行 `git pull --ff-only origin main`。两端起点一致后再开始开发。
2. **一次只在一端开发。** 默认本地实现和测试。需要服务器环境时允许反向操作，由服务器作为唯一开发端。接收端只做 Git 拉取和验证，不并行修改同一批文件。测试中发现问题，回开发端修复，再走完整同步流程。
3. **只通过 Git 传递仓库变更。** 开发端核对差异，按文件暂存，检查 `git diff --cached`，提交并执行 `git push origin main`。推送成功后，接收端再次确认工作区干净，执行 `git pull --ff-only origin main`。首次建立工作区使用 `git clone`。禁止用 SCP、SFTP、rsync、压缩包、管道、粘贴脚本或 SSH 直接写文件替代 Git 同步。临时脚本和紧急修复同样遵守。
4. **发现差异先保护现场。** 出现未预期改动、未跟踪文件、分支分叉或推拉失败，停止覆盖操作，逐文件核对并报告。保留独有工作，未经确认不得丢弃、隐藏或覆盖改动。禁止强推、硬重置、清空工作区或绕过 Git 继续部署。
5. **两端验收。** 分别执行 `git status --porcelain=v1 --untracked-files=all` 和 `git rev-parse HEAD origin/main`，并用 `git ls-remote origin refs/heads/main` 核实 GitHub。只有两边状态为空且所有提交哈希一致，才可报告同步完成。无法访问任一端时明确报告未完成项。

每个工作区首次配置 `git config --local pull.ff only`，拒绝普通拉取隐式创建合并提交。该选项不阻止直接写文件，仍须执行上述检查。

运行时配置、密钥、数据库、日志、备份和虚拟环境由各机器独立管理，放在仓库外或已忽略的专用目录。禁止提交凭据、私有配置及运行数据。环境差异通过受版本控制的配置样例和文档说明。

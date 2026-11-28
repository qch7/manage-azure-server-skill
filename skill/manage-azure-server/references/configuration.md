# 配置与连接

## 私有配置

默认文件为用户主目录下 `.config/azure-server/profiles.json`，可由 `AZURE_SERVER_CONFIG` 或 `--config` 指定原生绝对路径。真实连接配置必须在 skill 与所有 Git 工作区之外；Linux/macOS 限制目录/文件权限，Windows 核对 ACL。`runtimes.json` 和连接配置备份（`.bak`）保存在该用户配置目录，运维状态按下节规则写入工作目录。

```json
{
  "version": 1,
  "profiles": {
    "home": {
      "ssh": {
        "host": "<confirmed-host>",
        "port": 22,
        "user": "<confirmed-user>",
        "key_path": "<confirmed-native-absolute-key-path>",
        "key_path_confirmed_at": "<actual-confirmation-time-with-timezone>"
      },
      "azure": {
        "subscription_id": "<confirmed-subscription-guid>",
        "tenant_id": "<confirmed-tenant-guid>",
        "cloud": "AzureCloud",
        "resource_group": "<confirmed-resource-group>",
        "vm_name": "<confirmed-vm-name>",
        "auth_mode": "user",
        "location": "<optional-region>",
        "alert_resource_group": "<optional>",
        "action_group_id": "<optional-existing-action-group-resource-id>",
        "confirmed_at": "<actual-confirmation-time-with-timezone>"
      }
    }
  }
}
```

`ssh` 与 `azure` 两组可分别省略，保留的组需完整。别名只用小写字母、数字、`_`、`-`，以字母或数字开头，最多 64 字符。`host` 使用 IP 或合法主机名，IPv6 不加方括号；端口单独保存。`auth_mode` 取 `user`（浏览器/设备码登录）、`service_principal`、`managed_identity`。`cloud` 默认视为 `AzureCloud`；中国区（世纪互联）为 `AzureChinaCloud`，政府云为 `AzureUSGovernment`，须与本机 `az cloud show` 一致，不一致时让用户决定是否执行 `az cloud set`（它是全局设置，会影响其他任务）。

首次 SSH 让用户确认该实例的本机私钥完整路径；已有真实确认可复用。路径失效时让用户修正，不搜索替代密钥、不改 ACL，也不从其他 skill、源码或日志猜连接信息。主机、账号、端口或密钥改变时重新核对。**若使用 Entra 登录（`az ssh vm`），可省略 `ssh.key_path`，改为在认证参考中确认 RBAC 与扩展。**

Azure 目标需确认订阅、租户、资源组、VM 名与云环境。订阅名称可能重复，配置中只保存 GUID。VM 的公网 IP 可能因解除分配而变化，`ssh.host` 变化时重新核对，不自动改写。

## 校验与更新

```text
python scripts/server_config.py --config <absolute-profiles.json> check --server home --ssh
python scripts/server_config.py --config <absolute-profiles.json> check --server home --azure
python scripts/server_config.py --config <absolute-profiles.json> upsert --server home --input <absolute-private-fragment.json>
```

`--input` 是当前实例对象，如 `{"azure": {...}}`，不含 `profiles` 外层。工具合并未知字段并保留其他实例；订阅、租户、资源组、VM、认证方式或云环境变化时，必须提供新的真实 `azure.confirmed_at`。`check` 不带通道参数只检查结构，不能证明认证可用。

未知配置版本停止；锁文件冲突先检查持有进程，不按文件年龄删除锁。历史记录不代替实时检查。

## 运维状态

将运维状态统一保存到用户指定或本次任务确定的工作目录下 `state/`，包括挂载点、受保护服务、观察时间、任务脚本、诊断下载、日志、操作计划（`*.plan.json`）、执行记录（`*.journal.json`）。先确定工作目录和状态目录的绝对路径，后续即使切换到 skill 或源码目录执行命令，也沿用该状态路径。状态目录保持在 skill 与源码 Git 仓库之外，不纳入版本控制。

## 本机 Azure CLI 环境

按当前任务检查并复用环境。先读取 `profiles.json` 同级可选的 `runtimes.json`，再检查环境变量 `AZURE_SERVER_AZ`，最后检查 PATH：

```json
{
  "version": 1,
  "az_cli": "<absolute-az-executable-path>",
  "cli_version": "<verified-cli-version>",
  "extensions": {"ssh": "<verified-version>"}
}
```

安装验证后记录实际路径和版本；使用前核对文件及版本，不仅凭记录判定可用。此文件只保存运行环境信息，不含凭据。

| 任务 | 所需环境 | 本地检查 |
| --- | --- | --- |
| SSH 运维、配置检查 | OpenSSH、Python 3.10+；无需 Azure CLI | `ssh -V`、`python --version` |
| 本包 `az_ops.py`、`az_alerts.py` | Python 3.10+（仅标准库）、Azure CLI | `az version` |
| Entra SSH（`az ssh vm`） | Azure CLI ≥ 2.22.1，扩展 `ssh` ≥ 0.1.4 | `az extension show --name ssh` |
| 数据收集规则查询/创建 | CLI 扩展 `monitor-control-service` | `az extension show --name monitor-control-service` |

本包脚本把 `AZURE_EXTENSION_USE_DYNAMIC_INSTALL` 设为 `no`：缺少扩展时只报告缺失，不会隐式安装。Azure CLI 在 Windows 上的 `az.cmd` 经 `cmd.exe` 解析，脚本因此拒绝含 `& | ^ "` 或换行的参数。

用户要求 Azure 操作或检查 CLI 可用性时，缺失或版本过旧的处理分为三步：

1. 给出具体安装方案：工具与已核对的版本、安装方式（winget 或 MSI，见下）、展开后的安装位置、下载来源、环境影响及安装后的验收方式（`az version`）。只检查可用性也要给方案；不要只说“可以安装”或“未安装”。
2. 明确询问是否执行该方案。提出方案不修改环境；登录缺失另行列出，不作为省略方案的理由。
3. 获确认后由 Agent 安装并验证；已有同一具体安装授权则直接执行。未确认时暂停安装，继续其他独立检查，并保留安装问题供用户决定。仅要求安装/更新 skill 文件不等于授权安装运行环境。

### 安装方式选择（Windows）

安装方案里必须写明所选方式、安装位置和是否修改 PATH。用户未指定时默认 winget。

| 方式 | 位置 | PATH | 管理员 | 升级 |
| --- | --- | --- | --- | --- |
| **winget（默认）** | 安装包默认位置（通常 `C:\Program Files\Microsoft SDKs\Azure\CLI2`），默认 64 位 | 安装器自动加入 | 可能弹 UAC | `az upgrade` 或 `winget upgrade --exact --id Microsoft.AzureCLI` |
| MSI | 同上；官方未文档化自定义目录，向导中可改的路径需实际验证 | 自动 | 需要 | 重新运行 MSI 即覆盖 |
| ZIP（官方预览，仅 64 位） | 解压到用户指定的任意目录 | 默认不改，由用户决定是否把 `<目录>\bin` 加入用户 PATH | 不需要 | 删除旧目录，解压新版到同一位置 |

```powershell
# 默认：winget，最新版，64 位
winget install --exact --id Microsoft.AzureCLI
# 指定版本时追加 --version <version>
```

```powershell
# MSI（64 位）；需要管理员权限
$ProgressPreference = 'SilentlyContinue'
Invoke-WebRequest -Uri https://aka.ms/installazurecliwindowsx64 -OutFile .\AzureCLI.msi
Start-Process msiexec.exe -Wait -ArgumentList '/I', 'AzureCLI.msi', '/quiet'
Remove-Item .\AzureCLI.msi
```

ZIP 包：从 `https://azcliprod.blob.core.windows.net/zip/azure-cli-<version>-x64.zip` 下载（版本见官方发行说明）到**专用的空目录**，解压到用户指定位置，用 `<目录>\bin\az.cmd` 调用。需要装到非系统盘或没有管理员权限时优先用它。不加 PATH 时，把 `az.cmd` 的绝对路径记入 `runtimes.json` 的 `az_cli`，脚本会按该路径调用。

通用注意（安装后找不到 `az`、`runtimes.json` 写错、登录报 NoNetwork 等见 [troubleshooting.md](troubleshooting.md)）：

- 安装后必须**关闭并重开终端**，否则 PATH 未刷新；当前会话里找不到 `az` 不代表安装失败，先到默认路径核对。
- 无论装在哪个盘，登录令牌缓存和 CLI 扩展都在用户目录 `.azure\`（`msal_token_cache`、`cliextensions`）。不建议为此设置全局 `AZURE_CONFIG_DIR`，它会影响用户所有的 az 使用。
- 代理环境需放行 `https://aka.ms/` 与 `https://azcliprod.blob.core.windows.net/`。
- 升级会同时升级已安装扩展，执行前须经确认；32 位旧版升级到 64 位后扩展需重装。
- 安装完成后记录实际路径与版本到 `runtimes.json`，再用 `az version` 验收；随后进入 [认证检查](azure-authentication.md)，不把认证缺失当作任务终点。Linux/macOS 按[官方安装页](https://learn.microsoft.com/en-us/cli/azure/install-azure-cli)选择包管理器。

## SSH 与文件传输

在 SSH 校验通过后，使用参数数组调用本机 OpenSSH：

```powershell
$configPath = if ($env:AZURE_SERVER_CONFIG) { $env:AZURE_SERVER_CONFIG } else {
    Join-Path $HOME '.config/azure-server/profiles.json'
}
$profileName = 'home' # 用户本次指定的别名
python (Join-Path $skillDir 'scripts/server_config.py') --config $configPath check --server $profileName --ssh
if ($LASTEXITCODE -ne 0) { throw 'SSH profile validation failed' }
$config = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
$ssh = $config.profiles.PSObject.Properties[$profileName].Value.ssh
$sshArgs = @(
    '-F', 'none', '-i', $ssh.key_path, '-p', [string]$ssh.port,
    '-o', 'IdentitiesOnly=yes', '-o', 'IdentityAgent=none',
    '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
    '-o', 'StrictHostKeyChecking=yes', '-o', 'ForwardAgent=no',
    '-o', 'ClearAllForwardings=yes', '-o', 'PermitLocalCommand=no',
    '-o', 'ControlMaster=no', '-o', 'ControlPath=none',
    '-T', '-l', $ssh.user, $ssh.host, 'uname -m'
)
& ssh @sshArgs
if ($LASTEXITCODE -ne 0) { throw 'SSH failed' }
```

- Azure 支持 RSA（≥2048 位）与 ED25519 公钥，不支持 ECDSA/ECDH；新建密钥优先 ED25519。`-F none` 隔离未知 SSH 配置；客户端不支持时先核对版本。
- 未知指纹通过可信渠道核对，再由用户交互接受。官方给出的可信渠道之一是用 Run Command 读取主机公钥指纹（`ssh-keygen -lf /etc/ssh/ssh_host_ecdsa_key.pub`），这属于在 VM 内执行命令，须经确认；指纹变化先调查。不得关闭校验、自动回答 yes 或删除 `known_hosts` 绕过问题。
- 加密私钥在本机交互解锁；禁用 agent forwarding。
- 公网 SSH 暴露面：优先用 Azure Bastion、JIT 访问、VPN 或来源受限的 NSG 规则，见 [azure-networking.md](azure-networking.md)。启用 JIT 的 VM 需先申请访问再连接。
- 堡垒机/代理使用包外 `ssh_config_file`；先审阅 Include、目标、身份、代理、转发和命令选项，再使用。
- SFTP 优先；SCP/SFTP 端口参数为 `-P`，沿用相同身份和校验。远端 shell 仍解析命令和路径，复杂变更先准备可审阅脚本。
- 通过执行工具设置整体时限；`ConnectTimeout` 仅限制连接。持续任务分段检查并汇报。

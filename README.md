# Azure Server Management Skill

[![Validate](https://github.com/qch7/manage-azure-server-skill/actions/workflows/validate.yml/badge.svg)](https://github.com/qch7/manage-azure-server-skill/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

面向 Codex / Claude Code 等支持 `SKILL.md` 的 Agent 的 Azure Linux 虚拟机管理 skill。通过 SSH 或 Microsoft Entra 登录维护实例，通过官方 Azure CLI（`az`）查询和管理云资源，并提供网络排障、指标告警与磁盘容量监控的流程指引。

A reusable agent skill for Azure Linux VM management: explicit local SSH/Azure profiles, read-only resource inspection through the official `az` CLI, a reviewed create-only metric-alert workflow, and disk-monitoring guidance. User-specific connection details and credentials stay outside the repository.

流程与原则参考 [manage-oracle-server-skill](https://github.com/qch7/manage-oracle-server-skill)（先查询后变更、变更需确认、计划/回读、状态目录与配置隔离），云端工具换为 Azure CLI。

## 功能

- **实例内运维**：SSH 或 `az ssh vm`（Entra 登录）连接，Linux 系统诊断、Docker、systemd、存储检查与维护。
- **云资源检查**：VM、电源/预配状态、扩展、OS/数据盘、NIC、公网 IP、NSG（子网+NIC 有效规则）、有效路由、指标、操作组、数据收集规则关联。
- **生命周期与计费**：区分 Stopped 与 Deallocated、动态 IP 与临时盘影响、扩盘与文件系统扩容流程。
- **告警变更**：生成有时效的审阅计划，用户确认后创建指标告警，回读核验。
- **磁盘监控**：Azure Monitor Agent + 数据收集规则的官方方案指引（日志或指标目的地）。
- **配置隔离**：多个实例别名；订阅/租户/资源组/VM 绑定需真实确认；私有配置放在 skill 和 Git 工作区之外。

完整 Agent 指令见 [SKILL.md](skill/manage-azure-server/SKILL.md)。脚本只覆盖文档中列明的操作；其他 Azure 操作由 Agent 在用户授权范围内调用官方 `az`。安装 skill 不会自动安装依赖、登录 Azure、连接服务器或创建云资源。

## 验证状态

已在真实订阅（全球云、一台 Ubuntu 24.04 ARM64 VM、Windows 11 本机）上跑通：登录与订阅绑定检查、盘点、网络（有效 NSG 与路由）、指标查询、行动组创建，以及“计划 → 确认 → 创建 → 回读”的指标告警流程（平台指标，邮件通知经用户确认可用）。尚未在真实环境验证：访客指标（AMA + DCR）部署与告警、邮件以外的通知渠道、中国区/政府云、Linux/macOS 本机。详见 [sources.md](skill/manage-azure-server/references/sources.md#验证状态)。

## 环境要求

| 用途 | 要求 |
| --- | --- |
| 使用 skill | 能加载 `SKILL.md` 的 Agent，以及对应工具执行能力 |
| SSH 运维 | 本机 OpenSSH、用户提供的实例连接资料（或 Entra 登录） |
| 配置脚本、云端查询、离线测试 | Python 3.10+（仅标准库） |
| 云端操作 | Azure CLI（Windows 可用 `winget install --exact --id Microsoft.AzureCLI`） |
| Entra SSH | Azure CLI ≥ 2.22.1、扩展 `ssh`，VM 上 `AADSSHLoginForLinux` 扩展与 RBAC 登录角色 |

脚本支持 Windows/Linux/macOS。仅做 SSH 管理无需安装 Azure CLI。

## 安装 skill

先克隆仓库，再复制完整 skill 目录。以下命令不会安装 CLI、修改服务器或覆盖已有同名 skill。

Windows PowerShell（Claude Code 个人 skill 目录示例；Codex 使用 `$HOME\.codex\skills`）：

```powershell
$skillsDir = Join-Path $HOME '.claude\skills'
$destination = Join-Path $skillsDir 'manage-azure-server'
if (Test-Path -LiteralPath $destination) { throw 'Skill already exists; review it before updating.' }
New-Item -ItemType Directory -Path $skillsDir -Force | Out-Null
Copy-Item -LiteralPath '.\skill\manage-azure-server' -Destination $destination -Recurse
```

Linux/macOS：

```bash
skills_dir="${CLAUDE_HOME:-$HOME/.claude}/skills"
destination="$skills_dir/manage-azure-server"
if [ -e "$destination" ] || [ -L "$destination" ]; then
    echo 'Skill already exists; review it before updating.' >&2
    exit 1
fi
mkdir -p "$skills_dir" && cp -R skill/manage-azure-server "$destination"
```

## 首次配置

在安装后的对话中调用 `manage-azure-server`，提供本次需要的配置：

1. **SSH**：实例别名、IP/域名、用户名、端口，以及本机私钥的完整路径。Agent 必须取得用户对私钥路径的明确确认；只检查文件元数据，不要求上传、粘贴或复制私钥。使用 Entra 登录时可省略。
2. **Azure**：仅在需要云端操作时配置订阅 GUID、租户 GUID、资源组、VM 名、云环境（`AzureCloud` / `AzureChinaCloud` / `AzureUSGovernment`）和认证方式。登录密码、MFA 仅在本机输入。
3. **私有配置**：默认使用用户主目录下 `.config/azure-server/profiles.json`，可通过 `AZURE_SERVER_CONFIG` 指定包外绝对路径；格式见 [profiles.example.json](skill/manage-azure-server/assets/profiles.example.json)。
4. **运维状态**：任务脚本、下载产物、日志、计划和执行记录统一放在用户指定工作目录下的 `state/`，保持在 skill 和源码 Git 仓库之外。

配置格式、运行环境和 SSH 规范见 [配置与连接](skill/manage-azure-server/references/configuration.md)，登录步骤见 [登录与订阅绑定](skill/manage-azure-server/references/azure-authentication.md)。示例中的尖括号占位符必须替换为用户已核对的信息。

## 使用示例

```text
使用 manage-azure-server，配置我指定的 Azure VM，先确认订阅与 SSH 私钥路径。
```

```text
使用 manage-azure-server，只读检查 home 实例的系统、Docker 服务和磁盘空间。
```

```text
使用 manage-azure-server，检查 home 实例端口不可达的原因，核对实例内监听、NSG 和路由。
```

```text
使用 manage-azure-server，为 home 实例准备磁盘容量监控方案和告警计划，先展示将创建的资源与费用。
```

脚本示例需在已安装的 skill 目录运行：

```text
python scripts/server_config.py check --server home --azure
python scripts/az_ops.py --server home verify-auth
python scripts/az_ops.py --server home inventory
python scripts/az_ops.py --server home network
python scripts/az_ops.py --server home monitoring inspect
```

`check` 只校验本地配置，不证明认证或云端资源健康。查询结果 `partial` 表示证据不完整，不能当作资源不存在。离线测试也不代替真实订阅中的部署、指标回读和通知验收。

## 文档与目录

| 路径 | 内容 |
| --- | --- |
| [skill/manage-azure-server/](skill/manage-azure-server/SKILL.md) | 可单独安装的 skill 包 |
| [references/configuration.md](skill/manage-azure-server/references/configuration.md) | 实例配置、Azure CLI 环境、SSH |
| [references/azure-authentication.md](skill/manage-azure-server/references/azure-authentication.md) | 登录、服务主体、RBAC、Entra SSH |
| [references/azure-operations.md](skill/manage-azure-server/references/azure-operations.md) | 系统、生命周期与计费、磁盘扩容、备份 |
| [references/azure-networking.md](skill/manage-azure-server/references/azure-networking.md) | NSG、路由、出站访问 |
| [references/azure-monitoring.md](skill/manage-azure-server/references/azure-monitoring.md) | 指标查询、操作组、告警计划 |
| [references/disk-monitoring.md](skill/manage-azure-server/references/disk-monitoring.md) | AMA + DCR 磁盘监控方案 |
| [references/troubleshooting.md](skill/manage-azure-server/references/troubleshooting.md) | Windows 本机已知问题与处理 |
| [references/sources.md](skill/manage-azure-server/references/sources.md) | 官方资料与未验证项 |
| [scripts/](skill/manage-azure-server/scripts/az_ops.py) | 配置、只读查询、告警计划/执行脚本 |
| [tests/](skill/manage-azure-server/tests/test_azure_scripts.py) | 使用合成数据和模拟 `az` 的离线测试 |

## 本地验证

```text
python -m pip install -r requirements-dev.txt
python -B tools/validate.py
python -B -m unittest discover -s tests -v
python -B -m unittest discover -s skill/manage-azure-server/tests -v
```

测试不需要真实 SSH/Azure 凭据，也不连接 Azure。发布检查包含格式、相对文档链接、示例 JSON、Python 语法与常见敏感信息模式，仍需人工检查待提交的文件。

## 安全与贡献

变更前核对目标与影响；Azure 资源创建、删除、停止和权限变更必须按 skill 的授权流程执行。不要在 issue、PR、截图或日志中公开私钥、令牌、订阅/租户标识、个人私钥路径和真实连接配置。参见 [SECURITY.md](SECURITY.md) 和 [CONTRIBUTING.md](CONTRIBUTING.md)。

项目采用 [MIT 许可证](LICENSE)。本项目与 Microsoft、OpenAI、Anthropic 无隶属或官方支持关系。

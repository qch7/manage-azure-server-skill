# 官方资料与验证

Azure CLI、API 版本、区域与功能状态（尤其是标注“预览”的功能）以执行时官方文档和实际订阅为准。本包编写时参考的 Azure CLI 版本为 2.93.x；命令参数变化时先用 `az <group> <command> --help` 核对，再执行。

| 主题 | 官方资料 |
| --- | --- |
| Azure CLI 安装、升级 | [Windows 安装](https://learn.microsoft.com/en-us/cli/azure/install-azure-cli-windows)、[安装总览](https://learn.microsoft.com/en-us/cli/azure/install-azure-cli)、[命令参考](https://learn.microsoft.com/en-us/cli/azure/reference-index) |
| 登录与认证 | [Sign in with Azure CLI](https://learn.microsoft.com/en-us/cli/azure/authenticate-azure-cli)、[MFA 对自动化的影响](https://learn.microsoft.com/en-us/cli/azure/authenticate-azure-cli-mfa)、[服务主体](https://learn.microsoft.com/en-us/cli/azure/authenticate-azure-cli-service-principal)、[托管标识](https://learn.microsoft.com/en-us/cli/azure/authenticate-azure-cli-managed-identity) |
| SSH 与 Entra 登录 | [Linux VM SSH 密钥](https://learn.microsoft.com/en-us/azure/virtual-machines/linux/ssh-from-windows)、[Entra ID + OpenSSH 登录 Linux VM](https://learn.microsoft.com/en-us/entra/identity/devices/howto-vm-sign-in-azure-ad-linux)、[ssh](https://man.openbsd.org/ssh.1)、[ssh_config](https://man.openbsd.org/ssh_config.5) |
| VM 状态、计费、扩容、Run Command | [状态与计费](https://learn.microsoft.com/en-us/azure/virtual-machines/states-billing)、[扩展 Linux 磁盘](https://learn.microsoft.com/en-us/azure/virtual-machines/linux/expand-disks)、[Run Command](https://learn.microsoft.com/en-us/azure/virtual-machines/linux/run-command-managed) |
| 网络 | [诊断 NSG 流量筛选](https://learn.microsoft.com/en-us/azure/virtual-network/diagnose-network-traffic-filter-problem)、[默认出站访问](https://learn.microsoft.com/en-us/azure/virtual-network/ip-services/default-outbound-access)、[NSG 概述](https://learn.microsoft.com/en-us/azure/virtual-network/network-security-groups-overview) |
| 指标、告警、访客数据 | [az monitor metrics alert](https://learn.microsoft.com/en-us/cli/azure/monitor/metrics/alert)、[用 AMA 收集性能计数器](https://learn.microsoft.com/en-us/azure/azure-monitor/vm/data-collection-performance)、[访客 OS 指标参考](https://learn.microsoft.com/en-us/azure/azure-monitor/vm/metrics-guest-reference) |
| 内置角色 | [Azure 内置角色](https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles) |

## 离线验证

在 skill 根目录运行：

```text
python -B -m unittest discover -s tests -v
python scripts/az_ops.py --help
python scripts/az_ops.py --server example monitoring --help
python scripts/az_alerts.py --help
python scripts/server_config.py --help
```

测试使用合成配置和模拟的 `az` 调用，不连接真实 Azure 或 SSH，也不需要安装 Azure CLI。离线通过不能代替真实订阅中的登录、权限、数据收集部署、云端新数据与通知投递验收。

## 验证状态

**已在真实环境运行过**（Azure CLI 2.93.0，Windows 11，全球云 `AzureCloud`，一台 Ubuntu 24.04 ARM64 VM；2026-11）：

- `server_config.py` 的配置写入与校验；
- `az_ops.py` 的 `verify-auth`、`inventory`、`network`（含有效 NSG 与有效路由）；
- 非交互 SSH（`StrictHostKeyChecking=yes`）的只读系统检查；
- 通过 Run Command 读取主机密钥指纹（`@文件` 方式传入脚本）；
- `az_ops.py` 的 `monitoring inspect`（DCR 段需扩展，缺失时报 `missing_command`）与 `monitoring query`（平台指标 `Percentage CPU`）；
- `az_alerts.py` 的完整流程，使用**平台指标** `Available Memory Percentage`：`plan-alarm` 预检（行动组不存在时拦截且不写计划）→ `apply-alarm` 创建 → 回读核对 → 重复执行返回 `already_applied` 而不重复创建，并用 `az monitor metrics alert list` 独立回读一致；
- 通过 `az monitor action-group create` 创建带邮件接收者的行动组；
- 邮件通知：用户反馈该行动组的告警通知可用（仅一个邮件接收者、一个邮箱服务商的结果，由用户在自己的邮箱确认，Agent 未发送测试通知）。短信、Webhook 等其他接收者类型未验证。

**尚未在真实环境验证**，首次使用时按“先读后改”核对：

- 邮件以外的通知渠道（短信、Webhook、语音）的送达，以及告警**真实触发**（指标越过阈值）时的通知内容；
- `az_ops.py` 的 `monitoring inspect` / `query` 在已部署访客监控（AMA + DCR）的 VM 上的输出；
- `az_alerts.py` 对**访客指标**命名空间（含点号和空格的指标名）拼接 `--condition` 的行为，以及带 `dimensions` 过滤的规则；
- 数据收集规则中 `azureMonitorMetrics` 目的地与访客指标的确切名称（预览功能）；
- Linux x64、中国区（世纪互联）与政府云，以及 Entra SSH 登录流程；
- macOS/Linux 作为本机的运行情况（仅 Windows 本机实测，其余由 CI 的离线测试覆盖）。

遇到与文档不符的行为，请带脱敏的最小复现提 issue。

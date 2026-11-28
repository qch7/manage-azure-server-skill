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

## 尚未在真实环境验证的部分

这些点来自官方文档，但本包未在真实订阅中跑过，首次使用时按“先读后改”核对：

- `az_ops.py` 对有效 NSG、有效路由、DCR 关联的输出字段映射；
- 数据收集规则中 `azureMonitorMetrics` 目的地与访客指标的确切名称（预览功能）；
- `az_alerts.py` 对访客指标命名空间（含点号和空格的指标名）拼接 `--condition` 的行为；
- 中国区（世纪互联）与政府云的端点、可用功能差异。

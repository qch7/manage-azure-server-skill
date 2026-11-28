# 磁盘容量监控

Azure 平台指标不提供文件系统空间/inode，需采集访客（Guest OS）数据。官方方案是 **Azure Monitor Agent（AMA）+ 数据收集规则（DCR）**，本包不自带采集器。

## 方案选择

| 方案 | 目的地 | 特点 |
| --- | --- | --- |
| A. 性能计数器 → Log Analytics（`Perf` 表） | Log Analytics 工作区 | 正式支持；用 KQL 与**日志搜索告警**；工作区摄取与保留计费 |
| B. 性能计数器 → Azure Monitor 指标（预览） | 订阅级指标，命名空间 `azure.vm.linux.guestmetrics` | 可用本包 `az_alerts.py` 创建**指标告警**；预览功能，指标名与可用性以官方参考为准 |
| C. 仅基础：Reader 级查询已有数据 | — | 只做盘点，不部署 |

默认建议：用户已有 Log Analytics 工作区时选 A；需要近实时、低成本指标告警并接受预览状态时选 B。选择、区域、费用和保留期由用户确认。

## 1. 预检

- 核对 VM 的区域、OS/架构、VM 代理状态（`provisioningState`、代理版本）、已有 AMA 扩展（`AzureMonitorLinuxAgent`）与已有 DCR 关联（`az_ops.py monitoring inspect`），避免重复采集（同一计数器在两个 DCR 中会被收集两次）。
- Linux 与 Windows 计数器写法不同；**DCR 只放目标平台的计数器**，不要把 Windows 与 Linux 计数器放进同一规则。
- VM 需出站访问 Azure Monitor 端点；私有子网无默认出站时先配置显式出站或专用终结点（见 [azure-networking.md](azure-networking.md)）。
- 方案 A 需有可写的 Log Analytics 工作区；方案 B 的目标为订阅级指标，无需工作区。
- AMA 使用 VM 的托管标识向 Azure Monitor 认证；系统分配托管标识会被自动启用或需要提前启用，须在计划中写明。**不向 VM 复制任何服务主体或密钥。**

## 2. 部署（均为变更，需确认）

准备具体计划后展示：订阅、资源组、区域、DCR 名称、计数器与采样间隔（默认 60 秒，可调）、目的地、VM 范围、托管标识与扩展变更、预估摄取/指标费用与恢复方式。常用官方命令入口（先用 `--help` 核对当前参数，扩展 `monitor-control-service`）：

```text
az monitor data-collection rule create ...        # 通过 --rule-file 提交 DCR JSON，可含 performanceCounters 数据源与目的地
az monitor data-collection rule association create ...   # 将 DCR 关联到 VM
az vm extension set --publisher Microsoft.Azure.Monitor --name AzureMonitorLinuxAgent ...   # 关联 DCR 时通常自动安装；通过 CLI 创建的规则不一定自动触发代理安装，须回读扩展状态
```

Linux 文件系统相关计数器示例（以官方当前列表为准，使用前核对精确名称，**不要凭记忆写入**）：

```text
Logical Disk(*)\% Used Space
Logical Disk(*)\% Free Space
Logical Disk(*)\Free Megabytes
Logical Disk(*)\% Used Inodes
Logical Disk(*)\% Free Inodes
```

DCR 使用 `performanceCounters` 数据源：方案 A 的数据流为 `Microsoft-Perf` 并指向 `logAnalytics` 目的地；方案 B 增加 `azureMonitorMetrics` 目的地并使用 `Microsoft-InsightsMetrics` 数据流（预览，字段以官方当前文档与 `--help` 为准）。DCR JSON 保存在工作目录 `state/` 下的私有位置，提交前由用户审阅；`az` 命令不要通过脚本输出泄漏工作区密钥。

DCR 与关联属于共享资源：先盘点已有规则与引用，只新增而不修改他人的 DCR；删除或改写需单独确认。

## 3. 启动与验收

- 回读：DCR 存在且关联到该 VM、AMA 扩展 `provisioningState=Succeeded`、VM 内 `systemctl is-active azuremonitoragent` 为 active。
- 记录真实 UTC 基准时间，等待至少 2–3 个采样周期。方案 A：在 Log Analytics 中查询 `Perf | where ObjectName == "Logical Disk"` 并与同主机 `df -hT`、`df -i` 对照；方案 B：用 `az_ops.py monitoring query --namespace azure.vm.linux.guestmetrics --metric "<verified>"` 核对，条件见 [新数据验收](azure-monitoring.md#新数据验收)。
- 失败时只回滚本次新增的资源（DCR 关联、新建 DCR），保留原有扩展与配置，核实恢复结果；不触碰业务服务。

## 4. 告警

| 建议规则 | 指标与条件 | 窗口 | 严重程度 |
| --- | --- | --- | --- |
| 空间预警 | 已用空间百分比 ≥ 85 | 15 分钟 | 2（警告） |
| 空间严重 | 已用空间百分比 ≥ 95 | 5 分钟 | 0/1（严重） |
| inode 预警 | 已用 inode 百分比 ≥ 85 | 15 分钟 | 2 |
| 采集断流 | 指标/日志在窗口内无数据 | 按采样周期设定 | 1–2 |

阈值按负载确定，可先启用空间预警与断流；无 inode 数据时不创建对应规则。每个重要挂载点分别配置；CPU 告警不能替代磁盘采集断流告警。

- 方案 B：用 [alarm-spec.example.json](../assets/alarm-spec.example.json) 走 [计划与执行](azure-monitoring.md#计划与执行)，以挂载点维度过滤。
- 方案 A：使用日志搜索告警（`az monitor scheduled-query create`，扩展 `scheduled-query`），脚本不封装；Agent 准备 KQL 与参数，展示并确认后执行并回读。
- 断流告警使用“无数据”条件，不能把 OK/已恢复当作采集恢复——需看到新数据点。

分开报告：部署、代理、DCR 关联、新数据、告警、操作组接收者和实际通知状态。默认不填满磁盘测试、不向正式指标注入伪造数据，也不自动发送测试通知。

依据：[用 AMA 收集性能计数器](https://learn.microsoft.com/en-us/azure/azure-monitor/vm/data-collection-performance)、[访客操作系统指标参考](https://learn.microsoft.com/en-us/azure/azure-monitor/vm/metrics-guest-reference)。

# 指标、操作组与告警

## 查询与证据

```text
python scripts/az_ops.py --server home monitoring inspect
python scripts/az_ops.py --server home monitoring query --metric "Percentage CPU" --hours 1
```

`inspect` 读取 VM 的平台指标定义与命名空间、同资源组中**限定到该 VM** 的指标告警规则（其他规则只计数）、操作组（只输出各类接收者数量，不输出邮箱/电话/Webhook 地址）及与该 VM 关联的数据收集规则（DCR）。

`query` 固定当前 VM 资源，时间窗 1 分钟至 168 小时；`--interval` 为 `PT1M/PT5M/PT15M/PT30M/PT1H`；`--aggregation` 为 `Average/Minimum/Maximum/Total/Count`；可选 `--namespace`（访客指标用，如 `azure.vm.linux.guestmetrics`）。最多输出 2500 点，截断返回 `partial`。指标名大小写和空格以 `list-definitions` 为准。

指标、告警、操作组可分属不同资源组，使用配置中的 `alert_resource_group` 与 `action_group_id`；不设置则默认使用 VM 所在资源组。

Azure 平台指标（`Microsoft.Compute/virtualMachines`）覆盖 CPU、网络、磁盘 I/O 与 IOPS、磁盘带宽/IOPS 占用率，以及 `Available Memory Bytes` / `Available Memory Percentage`（可用内存，已在真实 VM 上确认存在，具体规格以 `list-definitions` 为准）；B 系列还有 `CPU Credits Remaining/Consumed`。**不含文件系统空间与 inode**，这些需要 [访客指标采集](disk-monitoring.md)。可用平台指标足以先做 CPU、内存、积分和磁盘 I/O 告警，无需部署代理。VM 运行、指标存在和告警正常都不能单独证明应用健康或通知已到达。

`inspect` 的 `dcr_associations` 需要 CLI 扩展 `monitor-control-service`；未安装时该段报 `missing_command` 并整体返回 `partial`，其余段落不受影响。安装扩展是本机变更，须先征得用户同意（见 [configuration.md](configuration.md)）。

## 云端准备

通过 `az` 查询并复用操作组（Action Group）及其接收者；缺少资源时准备具体创建/修改命令，按 [授权规则](../SKILL.md#授权与操作边界) 确认后由 Agent 执行。创建操作组本身不会发送告警，但接收者（邮件/短信/Webhook）会收到之后的告警；邮件、短信接收者是否需要确认、以及速率限制以官方说明和 Azure 实际发出的邮件为准，不要凭记忆告诉用户“必须点确认链接”。回读到接收者 `status: Enabled` 只说明配置存在，不证明邮件已送达。

**资源提供程序**：首次在订阅里创建行动组或告警时，Azure 可能自动注册 `microsoft.insights`（命令输出 `Resource provider ... is not registered. We are registering for you`）。这是免费的订阅级变更，但属于调用方没有显式声明的副作用，计划中应提前说明，执行后如实报告。资源 ID 的大小写可能与输入不同（订阅 GUID 会被返回为大写），比较时忽略大小写。只读检查不自动发送测试通知；测试须有针对目的地和消息的明确授权。

指标告警规则是计费资源（按监控的时间序列计费），范围、频率与窗口一并在计划中展示。多资源规则要求资源同类型、同区域。

## 新数据验收

```text
python scripts/az_ops.py --server home monitoring query --namespace azure.vm.linux.guestmetrics --metric "<verified-metric-name>" --hours 0.5 --interval PT1M
```

先用 `inspect`（或 `az monitor metrics list-definitions --resource <vm-id> --namespace <ns>`）核对指标名与维度，再查询。验收要点：

| 检查 | 通过条件 |
| --- | --- |
| 命名空间与指标名 | 在 `list-definitions` 中存在，大小写一致 |
| 新数据 | 部署/变更基准时间之后至少 2 个不同分钟的新点 |
| 新鲜度 | 最新点年龄在采样周期的 2–3 倍之内 |
| 维度 | 目标挂载点等维度各自有数据，不合并 |

`pending`（数据不足或陈旧）按任务有限等待后重查；不能倒填基准时间、降低要求或扩权制造通过。结果只证明该窗口的新数据，仍需结合代理（`azuremonitoragent`）服务状态。Azure Monitor 指标存在摄取延迟，访客指标通常晚于主机指标，“暂无数据”先等待再判断。

## 告警 spec 与计划

将 [alarm-spec.example.json](../assets/alarm-spec.example.json) 填入包外私有文件；不含身份，也不接受任意查询文本。

| 字段 | 规则 |
| --- | --- |
| `display_name` | 字母数字开头，仅含字母、数字、空格、`._-`；同资源组内**不可已存在**（本工具只创建，不覆盖） |
| `namespace`、`metric` | 实际指标；`namespace` 省略表示平台指标 |
| `aggregation` | `avg/min/max/total/count` |
| `operator`、`threshold` | `> >= < <=`；阈值为有限数值 |
| `window_size`、`evaluation_frequency` | 如 `15m`、`5m`；窗口不得短于评估频率 |
| `severity` | 0（严重）–4（详细），默认 2 |
| `action_group_id` | 已存在且启用的操作组资源 ID（必填，可由配置默认提供） |
| `dimensions` | 可选；`name`、`operator`（includes/excludes）、`values`（无空白字符） |
| `resource_group` | 可选，默认 `alert_resource_group` 或 VM 资源组 |
| `enabled`、`auto_mitigate` | 默认 true |
| `description` | 可选，≤512 字符，不含引号、换行和 shell 特殊字符 |

规则固定绑定配置中的 VM（`--scopes` 为该 VM 的资源 ID）。动态阈值、多条件、跨资源规则不在脚本范围，按官方文档由 Agent 另行准备并确认。

## 计划与执行

```text
python scripts/az_alerts.py --server home plan-alarm --spec <absolute-private-spec.json> --out <new-absolute-private-plan.json>
python scripts/az_alerts.py --server home apply-alarm --plan <absolute-private-plan.json> --approve-plan <user-approved-plan-sha256>
```

1. `plan-alarm` 只读核对 VM、操作组（是否可读、是否启用）和同名规则，生成有效 15 分钟的新计划文件（已存在的 `--out` 不会被覆盖）。先向用户展示 `data.review` 的操作、范围、条件、窗口与频率、严重程度、启用状态、操作组、影响和费用；规则可能立即通知接收者。预检失败（如同名已存在、操作组不可读）返回 `error` 且不生成计划。
2. 用户确认具体计划后才执行 `apply-alarm`。哈希只绑定内容，不能代替用户答复；`--approve-plan` 必须等于计划文件的哈希。
3. 执行前重查有效期、订阅/服务器绑定、命令与 spec 一致性、同名对象；写入只执行一次（不自动重试），随后回读并核对指标、运算符、阈值、聚合、窗口、频率、严重程度、启用状态、范围和操作组。
4. 结果：`applied` / `already_applied` 表示配置已核验；`uncertain` 表示写入后回读未通过。检查 `cloud_write_attempted`——错误不代表未提交。

`<plan>.journal.json` 记录 started/created/uncertain/applied。已有 journal 时再次运行只回读现状，**不重新提交**；换计划盲目重试会造成重复规则。计划过期先查实际状态再重新规划，不能改时间或哈希绕过检查。需要修改已有规则时用 `az monitor metrics alert update`（Agent 另行准备、确认并回读），不属于本脚本。

最终区分指标持续上报、告警配置、操作组接收者确认和通知实测；缺少投递证据就保留该项未验证。

依据：[az monitor metrics alert](https://learn.microsoft.com/en-us/cli/azure/monitor/metrics/alert)、[指标告警概述](https://learn.microsoft.com/en-us/azure/azure-monitor/alerts/alerts-types)。

# 实例、系统与存储

## 云端盘点

```text
python scripts/az_ops.py --server home inventory
```

按配置的订阅/资源组/VM 读取状态、规格、镜像、电源与预配状态、托管标识、扩展、实际关联的 OS/数据盘与 NIC/公网 IP。仅沿属于绑定订阅的资源 ID 继续查询，跨订阅引用会被跳过并记录。

JSON 包含 `status`、`server`、`observed_at`、`data`、`coverage`、`errors`；`ok/partial/error` 对应退出码 `0/2/1`。查询失败或权限不足保留部分证据，不解释为资源不存在。脚本只允许只读命令（`show`/`list` 等），拒绝 `run-command`、密钥、令牌类命令。

## 主机与服务

按问题选择必要命令（经 SSH 或 `az ssh vm`）：

```bash
hostname
id
uname -m
cat /etc/os-release
uptime
free -h
df -hT
df -i
lsblk -f
findmnt
ps -eo user,pid,ppid,comm,%cpu,%mem,stat --sort=-%cpu
```

服务排查使用指定单元的 `systemctl` 状态、`ss -lntup`、格式化容器状态和有限时间范围日志。只有需要目录占用分析时再运行限定范围的 `du`。不输出进程完整参数、容器环境或日志全文。

根据实际 OS 与架构选择包管理器、软件和镜像；ARM64（Cobalt/Ampere 系列规格）与 x64 不可混用，`exec format error` 先检查二进制/镜像架构。Azure 临时盘（通常挂载在 `/mnt` 或 `/mnt/resource`）不持久，不放业务数据。

| 问题 | 云端检查 | 主机与应用检查 |
| --- | --- | --- |
| SSH 超时 | 电源状态、公网 IP、NIC、NSG（子网+NIC）、路由、JIT | sshd、监听、主机防火墙、负载 |
| CPU 高 | 定向 `Percentage CPU` 指标与时间；是否 B 系列积分耗尽（`CPU Credits Remaining`） | 进程、服务、对应负载 |
| 磁盘满 | 磁盘 SKU/大小与 LUN 对应 | 文件系统空间、inode、挂载源、目录占用 |
| 重启后服务失败 | 预配状态、扩展状态、VM 代理 | 单元依赖、`fstab` 挂载（`nofail`）、容器启动策略 |
| 无法 SSH 且无法登录 | Serial Console、Run Command（须确认） | 重置 SSH 配置属于变更，须授权 |

磁盘大小不能说明文件系统剩余空间。只需实例内检查时使用 SSH，无需补配 Azure 身份。网络与监控分别见 [azure-networking.md](azure-networking.md)、[azure-monitoring.md](azure-monitoring.md)。

## 生命周期与计费

| 电源状态 | 含义 | 计算计费 |
| --- | --- | --- |
| Running / Starting / Stopping | 运行或过渡 | 计费 |
| Stopped（PoweredOff，已分配） | OS 内关机或 `az vm stop`，仍占用主机 | **仍计费** |
| Deallocated | 已释放计算资源 | 不计算费；磁盘、快照、静态公网 IP 等继续计费 |

- 只读查看：`az vm get-instance-view` / `az vm show -d` 的 `powerState`；预配状态（`provisioningState`）与电源状态是两回事。
- `az vm restart`、`az vm stop`、`az vm deallocate`、`az vm start` 都是变更：展示对象、影响（连接中断、动态公网 IP 可能变化、临时盘清空、依赖该 VM 的服务）、费用后确认，再执行并回读状态。
- 解除分配后动态公网 IP 可能变化，会使 `ssh.host`、DNS 记录失效；需要稳定地址时用静态 Standard SKU 公网 IP（有费用）或 DNS 标签。Basic SKU 公网 IP 已在退役路径上，新建用 Standard，现状以官方公告为准。
- 调整规格（`az vm resize`）通常会重启；规格可用性取决于区域与集群，须先列出可用规格再确认。
- 删除 VM 不会自动删除磁盘、NIC、公网 IP（取决于创建时的删除选项）；列出残留资源并逐项确认，避免遗留计费，也避免误删数据盘。

## 磁盘、扩容与备份

本包没有磁盘/快照/备份写入命令。需要时查当前官方文档，准备具体 `az` 调用，并遵守 [授权规则](../SKILL.md#授权与操作边界)：

1. 核对准确资源 ID、区域、当前状态、依赖和受影响服务；用 `df -Th` 与 `/dev/disk/azure/scsi1/` 把 Linux 设备对应到 Azure LUN。
2. **扩容前先做快照或确认备份**（`az snapshot create` 是资源创建，需确认）。磁盘只能扩大不能缩小；扩容后大小向上取整到标准规格；OS 盘 MBR 分区表上限 2 TiB。
3. 云端与主机分别处理：
   - 数据盘（Standard HDD/SSD、Premium SSD ≤ 4 TiB）可不停机扩容；超过 4 TiB 通常需先解除分配并分离。仅数据盘支持不停机，OS 盘需 `az vm deallocate` → `az disk update --size-gb <n>` → `az vm start`。不停机扩容后须在 VM 内重扫设备（`echo 1 | sudo tee /sys/class/block/<dev>/device/rescan`）才能看到新大小。
   - 主机内：`growpart <disk> <partition-number>` 扩分区，再按文件系统用 `resize2fs`（ext4）或 `xfs_growfs <mountpoint>`（xfs）；LVM 另需 `pvresize` 与 `lvresize -r`。Ubuntu 云镜像的根分区通常由 cloud-init 自动扩展。核对设备、UUID、挂载源和使用者后再改分区或 `fstab`。
4. 数据库/应用先考虑一致性；快照与 Azure Backup 都不自动保证应用一致性。记录快照/恢复点 ID、时间与可恢复状态。
5. 授权后执行，有限等待并重新读取；超时先查询资源和预配状态，不重复提交。

Azure Run Command（`az vm run-command create/invoke`）经 VM 代理以 root 执行脚本，输出仅保留最后 4 KB，需要代理 2.4.0.2+，缺省超时 90 分钟，需要 `Microsoft.Compute/virtualMachines/runCommand/write` 权限；它是变更级操作且输出可能含敏感内容，不能默认代替 SSH，也不在本包脚本中暴露。使用前说明脚本内容与影响，不通过 `protectedParameters` 之外的方式传递密码。

RBAC 只授予任务需要的权限，并限定到资源组或资源。`AuthorizationFailed` 不能单独证明对象不存在；预算告警不能硬性限制费用。

依据：[VM 状态与计费](https://learn.microsoft.com/en-us/azure/virtual-machines/states-billing)、[扩展 Linux 磁盘](https://learn.microsoft.com/en-us/azure/virtual-machines/linux/expand-disks)、[Run Command](https://learn.microsoft.com/en-us/azure/virtual-machines/linux/run-command-managed)。

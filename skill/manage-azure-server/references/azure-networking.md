# 网络排障

## 收集证据

明确访问方向、源位置、IPv4/IPv6、目标地址、协议、端口和时间，核对 DNS 与 VM 实际公网/私网地址（解除分配后动态公网 IP 可能已变）。

```text
python scripts/az_ops.py --server home network
```

脚本沿 VM → NIC → 子网 → NSG（NIC 级与子网级）→ 路由读取，输出规则（受上限约束，来源/目标/端口/优先级/动作）；VM 运行时额外读取 NIC 的**有效安全规则**与**有效路由**。输出 `reachability: not_evaluated`，只收集证据，不模拟完整流量；`partial` 不能当作云网络已排除。VM 未运行时有效规则无法读取，覆盖字段会标明跳过。

## 判断路径

- 入站流量先过**子网 NSG，再过 NIC NSG**，两处都放行才能到达 VM，出站相反；子网和 NIC 各最多关联一个 NSG。按优先级数字从小到大匹配，命中即停。默认规则允许 VNet 内与负载均衡探测、拒绝来自互联网的入站，且优先级 65000+ 不可删除。
- **子网和 NIC 都没有 NSG 时，带公网 IP 的 VM 对所有端口开放**，应先补 NSG 而不是假设“默认拒绝”。
- 服务标签（`Internet`、`VirtualNetwork`、`AzureLoadBalancer`）会展开，对等互联 VNet 的前缀也包含在 `VirtualNetwork` 内；有效规则输出的 `expandedAddressPrefix` 显示实际展开。
- 路由：用户自定义路由（UDR）按最长前缀优先于系统路由。强制隧道或指向 NVA/防火墙的默认路由会让入站公网流量回程异常；下一跳类型为 `Internet` 的 UDR 在私有子网中失效。
- **出站访问**：新建 VNet 在 2026-03-31 之后的 API 版本默认子网为私有（`defaultOutboundAccess=false`），VM 需要显式出站方式（NAT 网关为推荐，其次 Standard 负载均衡出站规则、VM 公网 IP、防火墙/NVA）。现有 VNet 不变，但默认出站 IP 由微软拥有且可能变化，不建议依赖。私有子网内 Windows 激活/更新、Linux 包安装、Entra 登录扩展等都需要出站；`az network vnet subnet update --default-outbound false` 的生效需要 VM 解除分配，属于变更。
- IPv4、IPv6 分别核对地址、路由、规则和监听。公网 IP 不等于公网可达；私网管理可能经过 VPN、Bastion 或 JIT。
- VNet 对等互联、虚拟 WAN、Azure 防火墙、专用终结点等超出脚本覆盖范围，按真实拓扑继续查询。

主机检查选用：

```bash
ss -lntup
systemctl is-active <confirmed-service>
```

服务名正确引用；确认监听在 loopback、指定地址或所有接口。识别实际生效的 UFW、nftables/iptables 或 firewalld，不另启防火墙。Docker 还需检查端口映射和转发规则，UFW 状态不能单独证明容器端口受限。

## Network Watcher 补充

确有需要时可用 Network Watcher 的 IP flow verify（`az network watcher test-ip-flow`）和 next hop（`az network watcher show-next-hop`）验证特定五元组，它们会指出具体命中的规则/路由。这些调用依赖 VM 上的 Network Watcher 扩展（会被自动安装，属于变更），本包脚本不封装；使用前说明影响并确认。

## 修复与复核

用“失败环节、证据、缺项、最小修复”组织结论。NSG 与路由表常被多台 VM 共享，变更前盘点其他使用者，按 [授权规则](../SKILL.md#授权与操作边界) 明确端口、协议、来源、方向、优先级和影响。

- 新增入站规则只放行必要来源与端口；**避免 `Any`/`0.0.0.0/0` 管理端口（22/3389）**，优先使用 Bastion、JIT 或来源受限规则。若子网和 NIC 都有 NSG，两处都需放行。
- 保留当前 SSH 会话及已核实的恢复通道（Serial Console 需提前确认可用）。授权后修改，再核对云端配置、新建管理连接与实际应用流量；避免用删除 NSG 或全面放行代替定位。
- 规则生效有延迟；用有效规则回读确认，而不是只看 NSG 对象。

依据：[诊断 VM 网络流量筛选问题](https://learn.microsoft.com/en-us/azure/virtual-network/diagnose-network-traffic-filter-problem)、[默认出站访问](https://learn.microsoft.com/en-us/azure/virtual-network/ip-services/default-outbound-access)、[NSG 概述](https://learn.microsoft.com/en-us/azure/virtual-network/network-security-groups-overview)。

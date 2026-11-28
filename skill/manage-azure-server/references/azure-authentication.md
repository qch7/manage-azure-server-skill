# 登录、订阅绑定与 VM 访问

工具安装后沿“身份 → 目标绑定 → 只读验证”推进。缺少登录时说明路径并收集必要信息；用户只要求安装工具时提供下一步，不自行登录或创建云端凭据。

## 1. 检查与选择

仅检查必要字段，不打印令牌缓存，不运行 `az account get-access-token`：

```text
python scripts/az_ops.py --server home verify-auth
```

输出包含订阅/租户是否与配置一致、订阅状态、身份类型（user / servicePrincipal）、当前云环境和目标 VM 是否可读。分别报告，不合并成“已认证”。

| 方式 | 适用情况 | 用户参与 |
| --- | --- | --- |
| 交互式登录 `az login` | 个人管理、首次验证 | 浏览器完成登录与 MFA |
| 设备码 `az login --use-device-code` | 无浏览器/远程终端 | 在另一设备输入代码并完成 MFA |
| 服务主体 | 脚本/长期自动化，官方推荐用于脚本 | 提供应用（客户端）ID、租户；证书或联合凭据优于密码 |
| 托管标识 `az login --identity` | 命令运行在 Azure 资源上 | 资源已启用托管标识并授权 |

自 2025 年 9 月起，Microsoft 对 Azure CLI 等命令行工具强制 Entra 用户账户 MFA；不要用用户名+密码登录脚本，服务主体与托管标识不受此影响。Windows 上 `az login` 默认可能使用系统 WAM 代理账户；条件访问策略可能限制可访问的资源。

## 2. 交互式登录

确认租户、订阅 GUID 与云环境后，让用户在本机终端执行（Agent 不收集密码、MFA 代码）：

```powershell
az login --tenant '<confirmed-tenant-guid>'
```

中国区先确认 `az cloud show --query name -o tsv` 为 `AzureChinaCloud`；不一致时由用户决定是否 `az cloud set --name AzureChinaCloud`（全局设置，需在登录前执行）。登录后用 `verify-auth` 核对，而不是凭浏览器关闭认定成功。不使用 `az account set` 改变用户的默认订阅：脚本每次显式传 `--subscription`。

## 3. 服务主体（自动化）

1. 确认租户、订阅、角色与作用域。创建服务主体和角色分配属于资源/权限创建，按主 skill 授权规则先展示再确认。
2. 角色遵循最小权限：只读诊断用 **Reader**；监控告警创建用 **Monitoring Contributor**；VM 启停/Run Command 用 **Virtual Machine Contributor**；作用域限定到资源组或单个 VM，不授予订阅级 Owner/Contributor。
3. 凭据（证书私钥/客户端密码）只保存在包外私有位置；不进入聊天、配置正文或日志。优先证书或联合凭据，密码需设有效期并记录轮换。
4. 登录与验证：`az login --service-principal -u <app-id> -p <secret-or-cert-path> --tenant <tenant-id>`，随后 `verify-auth`。

## 4. VM 访问：SSH 密钥与 Entra 登录

- **SSH 公钥**：创建 VM 时放置公钥；私钥留在本机。适合长期稳定访问。
- **Microsoft Entra 登录（推荐，无需分发密钥）**：VM 需启用系统分配托管标识并安装 `AADSSHLoginForLinux` 扩展；本机需 Azure CLI ≥ 2.22.1 与 `ssh` 扩展。用户需被分配 **Virtual Machine Administrator Login**（sudo）或 **Virtual Machine User Login**（普通用户）角色，作用域建议在资源组级，且这两个角色是 dataActions，**Owner/Contributor 并不自动拥有登录权限**。VM 需出站访问 `login.microsoftonline.com`、`pas.windows.net`、`packages.microsoft.com` 和 `169.254.169.254`（中国区/政府云端点不同，以官方文档为准）。

```text
az extension add --name ssh
az ssh vm --subscription <sub> -g <resource-group> -n <vm-name>
```

为已有 VM 启用 Entra 登录是**变更**（启用托管标识、安装扩展、分配角色），按授权规则确认。常见失败：`Access denied: Azure role not assigned`（缺角色）、`Connection closed`（缺角色，或托管标识被禁用）、`sshd_config` 含 `AllowGroups/DenyGroups` 导致首次登录失败；扩展安装失败退出码 22（缺托管标识）、23（旧 `AADLoginForLinux` 扩展仍在）。VM 内存小于 1 GB 时扩展可能装不上。

## 5. 目标绑定与验收

- 用所选身份做一次任务相关的只读 API 请求（`verify-auth` 含 `vm show`）；限制输出，不扫描整个订阅。
- 区分登录失败（`az login`、AADSTS）与权限不足（`AuthorizationFailed`）；403 或授权类 404 不通过扩大角色或换目标修复，也不能证明资源不存在。
- 确认订阅 GUID、资源组、VM 名与区域。可使用用户提供的信息，或在获授权的目标上读取必要元数据；不使用 Cloud Shell 的身份冒充目标。
- 经用户核对后，用 `server_config.py upsert` 合并 `azure` 字段，保留 SSH 与其他实例，记录真实确认时间。配置检查通过不代表云端可用，需保留实际 API 验证证据。
- 交付时分别报告运行环境、登录、RBAC、目标绑定和只读验证；仍缺用户操作时给出具体步骤与所需信息，不能只报“未配置”。

依据：[Azure CLI 登录](https://learn.microsoft.com/en-us/cli/azure/authenticate-azure-cli)、[Entra SSH 登录 Linux VM](https://learn.microsoft.com/en-us/entra/identity/devices/howto-vm-sign-in-azure-ad-linux)、[强制 MFA 对 CLI 的影响](https://learn.microsoft.com/en-us/cli/azure/authenticate-azure-cli-mfa)。

# 排障：Windows 本机的已知问题

首次在 Windows 上配置 Azure CLI 与 SSH 时实际遇到的问题，按出现顺序列出。症状、原因、处理方式分开写；“原因”中标注“推断”的是未完全验证的判断。

## 1. 安装后找不到 `az`

- **症状**：`winget install` 显示成功，但当前终端里 `az: not found`。
- **原因**：PATH 只在新启动的进程里刷新；已运行的终端和 Agent 会话仍是旧 PATH。
- **处理**：不要判定安装失败。先检查默认路径 `C:\Program Files\Microsoft SDKs\Azure\CLI2\wbin\az.cmd`，用它执行 `az version` 验收；然后把绝对路径写入 `runtimes.json`（见下）。让用户新开终端后 PATH 才会生效。

## 2. `runtimes.json` / 配置片段写成无效 JSON

- **症状**：脚本报 `az not found`，但文件和路径都存在。
- **原因**：在 bash heredoc 里手写含反斜杠的 Windows 路径，`\P`、`\U` 不是合法 JSON 转义，文件解析失败；旧版脚本把解析错误当作“没有记录”而静默跳过。
- **处理**：**不要手写含 Windows 路径的 JSON**，用 `json.dumps` 生成：

  ```text
  python -c "import json,pathlib; p=pathlib.Path.home()/'.config'/'azure-server'/'runtimes.json'; p.write_text(json.dumps({'version':1,'az_cli':r'<absolute-az.cmd-path>','cli_version':'<verified-version>','extensions':{}},indent=2)+'\n',encoding='utf-8')"
  ```

  脚本现在遇到无效的 `runtimes.json` 会在 stderr 给出警告并继续按 PATH 查找。`upsert` 的片段文件同理，用脚本生成后再删除。

## 3. `az login` 报 `Status_NoNetwork` / `server or proxy was not found`

- **症状**：`az login` 立刻失败，提示 `The server or proxy was not found. Status: Response_Status.Status_NoNetwork`，并建议 `az logout` / `az login`。
- **原因（推断，已验证网络本身可达）**：新版 CLI 在 Windows 上默认通过系统 WAM 代理登录。WAM 不读 `HTTPS_PROXY` 环境变量；在需要代理才能访问 `login.microsoftonline.com` 的网络里，它直连失败。同一台机器上 Agent 会话带有代理变量、用户的 cmd 窗口没有，所以“我这边能通、你那边不通”。
- **先判断是不是真的断网**：在出问题的同一环境里 `curl -s -o NUL -w "%{http_code}" https://login.microsoftonline.com`（返回 302 即可达；中国区查 `login.chinacloudapi.cn`），并检查 `HTTPS_PROXY` 与系统代理（`reg query "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyServer`）。
- **处理**：让用户在**自己的** cmd 窗口里，让 CLI 走代理并改用设备码（不经过 WAM）：

  ```bat
  set HTTPS_PROXY=http://<proxy-host>:<port>
  set HTTP_PROXY=http://<proxy-host>:<port>
  az login --use-device-code
  ```

  `set` 只对当前窗口有效，不改系统设置。设备码流程在浏览器里完成，浏览器走系统代理。要让以后的默认登录也绕开 WAM，需 `az config set core.enable_broker_on_windows=false`——这是全局配置，须先征得用户同意。中国区先 `az cloud set --name AzureChinaCloud`。

## 4. 登录成功后看不到订阅/租户全部信息

- 新版登录输出只显示默认订阅，不再列出全部。用 `az account list` 取订阅 ID 与租户 ID：

  ```text
  az account list --query "[].{name:name,id:id,tenantId:tenantId,state:state}" -o table
  ```

- 不要靠 `environmentName` 判断云环境（部分版本该字段为空）；用 `az cloud show --query name -o tsv`（`verify-auth` 已这样做）。区域为 `japaneast` 等全球区域时是 `AzureCloud`，中国区为 `chinaeast*`/`chinanorth*`。

## 5. 命令行参数里的分号让 `az` 失败（Git Bash → `az.cmd`）

- **症状**：`az vm run-command invoke --scripts "for f in ...; do ...; done"` 报 `'C:\Program' 不是内部或外部命令`（中文系统下常显示为乱码）。
- **原因（推断）**：`az` 在 Windows 上是批处理 `az.cmd`，参数经 `cmd.exe` 再解析；多语句脚本、分号、`&`、`|`、`^`、引号等会被 cmd 重新切分。路径里带空格的安装目录（`Program Files`）使症状表现为路径被截断。
- **处理**：脚本一律写入文件，用 `@文件` 传入，路径用不含空格的位置（如工作目录 `state/`）：

  ```text
  az vm run-command invoke --subscription <sub> -g <rg> -n <vm> --command-id RunShellScript --scripts @<absolute-path-without-spaces>/script.sh --query "value[0].message" -o tsv
  ```

  本包脚本通过参数数组调用，并拒绝含 `& | ^ "` 和换行的参数，避免同类问题；需要多语句时同样写文件。

## 6. 用 Run Command 读取主机密钥指纹（首次 SSH 的可信渠道）

只读脚本 `hostkeys.sh`（放在 `state/`，不含秘密）：

```text
for f in /etc/ssh/ssh_host_*_key.pub
do
  ssh-keygen -lf "$f"
done
```

Run Command 以 root 在 VM 内执行，属于需要用户确认的操作；先说明脚本内容再运行。把 ECDSA、ED25519、RSA 的 `SHA256:` 指纹记到 `state/<alias>-hostkeys.txt`，让用户在首次连接的提示里**逐字比对**后再输入 `yes`。之后 Agent 用 `StrictHostKeyChecking=yes` 的非交互 SSH。Run Command 要求 VM 代理 ≥ 2.4.0.2，输出只保留最后 4 KB。

## 7. 输出过大

`network` 的有效规则里，服务标签会展开成很长的地址前缀列表；有效路由里有上百条系统黑洞路由（`nextHopType: None`）。脚本现在截断长列表（保留前 5 项并给出剩余数量），路由只列真实下一跳并统计黑洞数。自行查询时也要加 `--query` 限定字段，**不要把整段原始输出打印到对话里**。

## 8. 其他小提醒

- Git Bash 的 `ls -l` 对 NTFS 上的私钥文件显示的权限位（如 `-rw-r--r--`）不反映 Windows ACL，不能据此判断“权限过宽”；以 OpenSSH 实际是否报 `UNPROTECTED PRIVATE KEY FILE` 为准，出现时让用户决定如何修改 ACL，Agent 不擅自改。
- Agent 会话与用户终端的环境变量（代理、PATH）可能不同；凡是“我这边可以、用户那边不行”的问题，先比较两边环境。
- 学生订阅（Azure for Students）等订阅类型可能限制区域、规格或服务；`AuthorizationFailed` 或 `RequestDisallowedByPolicy` 不通过扩大权限绕过。

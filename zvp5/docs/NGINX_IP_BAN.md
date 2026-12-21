# ZVAgent 本机 Nginx IP 封禁闭环（`nginx_ip_ban_*`）

> 状态：实现已落地。部署资产位于 [`../deployment/nginx-ip-ban/`](../deployment/nginx-ip-ban/)，
> 后端模块为 `services/agent/nginx_ip_ban.py` 与 `services/agent/tools_nginx.py`。

---

## 1. 架构与权限边界

生产后端 `zvp5.service` 运行于 `User=www-data`、`NoNewPrivileges=true`、`ProtectSystem=full`、`ProtectHome=true`。
**`sudo` / setuid 在该环境下不可用**，也不得把后端整服务放宽为 `NoNewPrivileges=false`。
因此采用文件队列 + systemd path 单元解耦特权边界：

```text
任意 AI 角色 -> ZVAgent (list / check / history / add / remove / add_many / remove_many)
  -> 直接执行 + guard(现查库确认账号未封禁)；无提案、无管理员授权、无双人 TOTP（2026-12）
  -> services/agent/nginx_ip_ban.py (www-data)
       1. 校验 target / 单 IP / reason
       2. 原子写入 /var/lib/zvp5/nginx-ip-ban/inbox/<request_id>.json
       3. 轮询   /var/lib/zvp5/nginx-ip-ban/results/<request_id>.json
  -> systemd zvp5-nginx-ip-ban.path (DirectoryNotEmpty)
  -> systemd zvp5-nginx-ip-ban.service (oneshot, User=root, 加固见 unit)
  -> /usr/local/sbin/zvp5-nginx-ip-ban (读取 root-owned /etc/zvp5/nginx-ip-ban.toml)
       1. 对 target 取 flock
       2. 校验请求文件属主/大小/非符号链接/schema/IP/protected_ips
       3. 原子替换 target 的 deny 片段（同目录 tmp + fsync + os.replace）
       4. 执行 target 的 test_cmd（nginx -t），失败则自动回滚且不 reload
       5. 执行 target 的 reload_cmd（nginx -s reload）；失败则回滚并重新 nginx -t
       6. 先原子写 results/<request_id>.json，成功后才删除 inbox/<request_id>.json
```

### 1.1 Agent 能力范围（本版本）

- Agent 只承诺**后端本机 `normal` target**；模型可见的 target 枚举只有 `normal`。
- 不提供 SSH / HTTP 中继，不存在跨机封禁；两台机器各自独立。
- `edge` target 仍由 root helper 支持，但**只用于本机受控运维**。前端没有 Agent
  生产者，模型无法选择或调用 `edge`；`nginx_ip_ban_list` 也会把 helper 返回的
  `available_targets` 过滤到 `normal`。前端若要封禁边缘入口，按第 4 节在前端机
  独立安装并人工操作 helper/片段。

---

## 2. 两台机器的独立性与 Target 差异

`zvp-backend` 与 `zvp-frontend` 的 Nginx 完全独立：
- **本地 helper 只覆盖所在本机**，不存在跨机同步；
- **严禁**引入后端 SSH 到前端的隐式信任；
- **严禁**把前端 Agent 包装成「调用后端工具顺手封 edge」。

| 机器 | 启用 Target | Nginx Unit | Test 命令 | Reload 命令 | Deny 片段 | 需人工 `include` 的位置 |
|---|---|---|---|---|---|---|
| `zvp-backend` | `normal` | `nginx.service` | `/usr/sbin/nginx -t` | `/usr/sbin/nginx -g 'daemon on; master_process on;' -s reload` | `/etc/nginx/snippets/zvp5-ip-ban.conf` | `/etc/nginx/nginx.conf`（`http {}`）或 `/etc/nginx/sites-enabled/zvp` 与 `zvpapi` |
| `zvp-frontend` | `edge` | `edge-nginx.service` | `/usr/sbin/nginx -t -c /etc/edge/nginx.conf` | `/usr/sbin/nginx -c /etc/edge/nginx.conf -s reload` | `/etc/edge/snippets/zvp5-ip-ban.conf` | `/etc/edge/nginx.conf`（`http {}`）或 `/etc/edge/sites/zvp.conf` |

> [!WARNING]
> `zvp-frontend` 上另有内部 `bt/nginx.service`，**绝不能**用于替代 `edge-nginx.service`。

---

## 3. 安全语义

### 3.1 只接受单个公网 IPv4 / IPv6（封禁侧）

- 拒绝 CIDR、主机名、端口、空白字符（首尾或内部）、换行/分号/花括号/方括号/Zone ID 等注入字符；
- 使用 Python 标准库 `ipaddress` 严格规范化，并同时展开检查内嵌地址（`ipv4_mapped` / `sixtofour` / `teredo`）；
- 拒绝 loopback、unspecified、multicast、link-local、private/内网、reserved、site-local、non-global（含 CGNAT `100.64.0.0/10`），以及 `/etc/zvp5/nginx-ip-ban.toml` 中 `protected_ips`（本机公网 IP、上游/后端互联 IP、管理员常用出口 IP）以防自锁；
- **启用封禁前**，`protected_ips` 必须至少包含一个 `is_global` 条目（本机公网 IP、上游公网地址、
  管理员固定出口）。只填 `127.0.0.1`、`::1` 或 CGNAT `100.64.0.0/10` 等于没配，helper 对
  `add` 直接 fail-closed 返回 `PROTECTED_IPS_UNCONFIGURED`；`list` 与 `remove` 不受影响。
  过宽网段一律拒绝：配置里出现 `0.0.0.0/0` 或 `::/0` 会直接 `CONFIG_ERROR`（不加载）。

### 3.2 解封只做语法规范化

`remove` 从工具 `prepare` → `impl` → helper 全程只做单 IP 语法校验与规范化，
**不**套用公网/保护名单/内网判定。原因：保护名单是可能后加的运营配置；如果解封
也按保护名单拒绝，事后再把某地址加入 `protected_ips` 就等于把它永久钉死在 deny
列表里。允许解封的代价很低（管理员本来就能改片段），拒绝解封的代价是自锁。

### 3.3 托管片段与原子替换

- 片段首行固定 `# Managed by zvp5-nginx-ip-ban. DO NOT EDIT MANUALLY.`；若目标文件已存在但非空且缺少受管文件头或含非 `deny <ip>;` 指令，helper 拒绝覆盖（`UNMANAGED_DENY_FILE`）。
- 重复 `add` / 移除不存在的 IP 均幂等返回成功（`changed: false`，附 `already_banned` / `not_found`），不重写文件也不触发 reload。
- **include 被移除后 add/remove 都 fail-closed**：helper 会报 `INCLUDE_MISSING`，因为片段已不生效，
  继续编辑它属于静默 no-op。解封请先恢复 `include` 并 `nginx -t`，再走 `remove`；`remove`
  同样受该检查约束。紧急情况按第 5 节手工编辑/回滚片段。
- 写入通过同目录临时文件 + `fsync` + `os.replace` 完成；`nginx -t` 或 `reload` 失败时自动回滚至原字节（新建则删除）。

### 3.4 `nginx -t` / reload 失败的磁盘态与运行态

result 里用两个独立字段描述，不谎报「完全恢复」：

| 场景 | `error_code` | `disk_rollback` | `runtime_state` | 含义 |
|---|---|---|---|---|
| `nginx -t` 失败 | `NGINX_TEST_FAILED` | `restored` / `failed` | `unchanged` | 未执行 reload，运行态仍是旧配置；磁盘已回滚（或回滚失败需人工修） |
| reload 失败，回滚后 `nginx -t` 通过 | `NGINX_RELOAD_FAILED` | `restored` | `unknown` | 磁盘已是旧配置，但运行态可能仍是新配置（reload 是否部分生效无法确认） |
| reload 失败，回滚后 `nginx -t` 仍失败 | `ROLLBACK_TEST_FAILED` | `restored` | `unknown` | 磁盘字节恢复了但配置本身仍不合法，必须人工修 |
| reload 失败且回滚写盘失败 | `ROLLBACK_FAILED` | `failed` | `unknown` | 磁盘与运行态都需要人工修复 |

**原始 `nginx -t` / reload 输出只写 journal**（service stderr，
`journalctl -u zvp5-nginx-ip-ban.service`），不写进 result、不回传给模型。
工具结果只带 `test_exit` / `reload_exit` / `rollback_test_exit` 与上述两个状态字段。

### 3.5 请求与结果的信任边界

- inbox 请求文件要求：常规文件（非符号链接）、大小 1..8192 字节、属主属于
  `allowed_request_uids`（默认 `www-data` 与 `root`）、非 world-writable，
  且 JSON schema 严格白名单（未知字段直接拒绝）。
- result 文件由 helper 以 root 写入（`0640`）；后端读取时用 `O_NOFOLLOW` 打开并校验
  **`st_uid == 0`** 且**非 group/world writable**。不合规按
  `AI_AGENT_RESULT_UNVERIFIED`（502）处理，审计记 `outcome=unknown`。

### 3.6 等待预算与超时语义

后端等待预算默认 **65 秒**，覆盖 helper 侧 `flock` 排队 + `nginx -t` + reload
+ path 单元拉起与结果落盘余量。helper 每条命令的超时上限被 **clamp 到 15s**
（`cmd_timeout_seconds` 写更大也只按 15s 执行，`--check-config` 会显示实际值），
因此三条命令最坏 45s；**调用方/前端 run timeout 必须给 65s 留出余量**（建议 > 65s），
否则会把正在执行的请求误判成超时。超时只代表「本进程没等到
result」，请求可能稍后仍被执行，因此：

- 审计记 `outcome=unknown`，并在 detail 带 `request_id`；
- 错误对象保留 `request_id` 属性，工具错误信息里也带 `request_id`；
- 下一步应先用 `nginx_ip_ban_list` 核对现状，再决定是否重试（add/remove 幂等）。

### 3.7 result 落盘失败不丢请求

helper 先写 result、成功后才删除 inbox 请求。result 写失败时：

- 留在 inbox 的请求在本次运行内最多尝试 3 次；
- 仍失败则保留 inbox，helper 以非零退出并在 journal 明确「run NOT fully successful」
  且点名 `request_id`；修复 state dir/tmpfiles 后执行
  `systemctl start zvp5-nginx-ip-ban.service` 补写。本包 unit 已设
  `StartLimitIntervalSec=0`，正常不会因限流 failed；若因历史/自定义限流处于 failed，
  先 `systemctl reset-failed` 再 start；
- 因为 add/remove 幂等，重放不会产生重复条目或二次 reload。

### 3.8 工具层与审计边界

- 2026-12 权限放开：全部工具对所有通过 AI 面鉴权的角色可见且可调用；permission 恒真，guard 统一为 `ops_auth.ensure_active_operator`（只查账号存在且未封禁）；全部写工具 `direct=True` 直接执行，不建提案、不需要管理员授权或双人 TOTP；
- `nginx_ip_ban_list` / `nginx_ip_ban_check` / `nginx_ip_ban_history` 只读；`list` 经 helper 读取（只返回受管 IP 列表与本机启用的 target 名，不泄露配置/保护地址/命令）；`check` 查单个 IP 是否命中；`history` 查 `app_logs` 的 `nginx_ip_ban` 流水；
- `nginx_ip_ban_add` / `nginx_ip_ban_remove` 及批量版 `nginx_ip_ban_add_many` / `nginx_ip_ban_remove_many` 直接执行；批量版接受 1–50 个单 IP，先整体校验/去重再逐个应用并返回每项结果；`impl` 校验 target/IP/reason，解封侧不套公网/保护判定（见 3.2）；
- **应用审计（`APP_LOGS`，`ltype='nginx_ip_ban'`，已加入 `PROTECTED_LTYPES`）记录：**
  - `impl` 阶段每次执行尝试：成功 `outcome=ok`，helper 判定失败 `failed`，超时/结果不可验证 `unknown`；
  - 参数校验拒绝（`outcome=failed`，参数值已脱敏截断）；
  - `list` / `check` / `history` 查询成功/失败。
- **不进入该审计的内容**：helper 侧进程内异常细节（journal）。审计 detail
  会去除控制字符并截断，避免把注入串原样写进日志。

---

## 4. 安装与启用（需 root 人工执行）

1. 在目标机安装（不会自动修改 Nginx 主配置或 vhost）：
   ```bash
   # zvp-backend
   cd zvp5/deployment/nginx-ip-ban && sudo ./install.sh --role backend

   # zvp-frontend（本机受控运维，不接 Agent）
   cd zvp5/deployment/nginx-ip-ban && sudo ./install.sh --role frontend
   ```
2. 编辑 `/etc/zvp5/nginx-ip-ban.toml`（`0640 root:root`），把本机公网 IP、上游/互联 IP、管理员常用出口 IP 加入 `protected_ips`（至少一个 `is_global` 公网条目；CGNAT 不算、默认路由会被拒绝，否则 `add` 会 fail-closed）。
3. **人工**将 `include` 指令加入对应 Nginx 配置（推荐放 `server {}` 或 `http {}`）：
   - `zvp-backend`：`include /etc/nginx/snippets/zvp5-ip-ban.conf;`（确认 `zvp` 与 `zvpapi` 两个站点均覆盖）
   - `zvp-frontend`：`include /etc/edge/snippets/zvp5-ip-ban.conf;`（覆盖 `/etc/edge/sites/zvp.conf`）
4. 验证配置并重载：
   ```bash
   # zvp-backend
   sudo /usr/sbin/nginx -t && sudo systemctl reload nginx

   # zvp-frontend
   sudo /usr/sbin/nginx -t -c /etc/edge/nginx.conf && sudo systemctl reload edge-nginx
   ```
5. 验证 helper 与单元状态：
   ```bash
   sudo /usr/local/sbin/zvp5-nginx-ip-ban --config /etc/zvp5/nginx-ip-ban.toml --check-config
   systemctl status zvp5-nginx-ip-ban.path
   ```
   `install.sh` 会执行同一检查，并按 `--role` 校验实际 enabled target。顺序是
   **先校验、通过后才 `systemctl enable --now`**：role 对应的 target 未启用时安装直接
   失败；失败时若该 path unit 之前已启用，脚本会 `disable --now` 并提示，不会留下
   「坏配置/错 role 但仍启用」的 unit。另一 target 也被启用、或
   `protected_ips_ready=false` 时给出显式 WARNING。

helper service 已做最小可用加固：`StartLimitIntervalSec=0`（连续 list/持续非空触发不会
被默认 5 次/10s 限流打成永久 failed）、`ProtectSystem=full`、`ProtectHome`、
`PrivateTmp`、`ProtectKernel*`、`RestrictSUIDSGID`、`LockPersonality`、
`RestrictNamespaces`、`UMask=0027`，并通过 `ReadWritePaths` 只放开
state dir、两个 deny 片段目录与 `/run`（nginx pid/run）。如果改了
`state_dir` 或 `deny_file` 路径，必须同步修改 unit 的 `ReadWritePaths`。

---

## 5. 回滚与常见排障

### 回滚

1. 停用监听单元：
   ```bash
   sudo systemctl disable --now zvp5-nginx-ip-ban.path
   ```
2. 从 Nginx 配置中移除 `include ...zvp5-ip-ban.conf;` 行，并执行对应 `nginx -t` 与 `reload` 立即放行所有流量。
   注意：include 移除后 helper 的 `add` 与 `remove` 都会 fail-closed（`INCLUDE_MISSING`），
   要解封需先恢复 include 再 remove，或直接手工编辑/回滚片段（见 3.3）。
3. 如需清理文件：删除 `/etc/systemd/system/zvp5-nginx-ip-ban.{path,service}`、`/etc/tmpfiles.d/zvp5-nginx-ip-ban.conf`、`/usr/local/sbin/zvp5-nginx-ip-ban` 与 `/var/lib/zvp5/nginx-ip-ban`，执行 `systemctl daemon-reload`。

### 坏配置 / role 不匹配的恢复

`install.sh` 检测到配置无法解析、或实际 enabled target 与 `--role` 不一致时会失败。
此时 helper 不可用，但**不会改动 Nginx 流量**（include 仍在则照旧执行旧片段）。恢复步骤：

```bash
# 1. 备份坏配置（不要直接覆盖，先留证据）
sudo cp -a /etc/zvp5/nginx-ip-ban.toml /root/nginx-ip-ban.toml.broken.$(date +%s)

# 2. 最小修复：只保留本机 role 对应 target 一个 enabled = true，其余 false
sudoedit /etc/zvp5/nginx-ip-ban.toml

# 3. 先单独校验，再重跑安装（校验通过才会启用 path 单元）
sudo /usr/local/sbin/zvp5-nginx-ip-ban --config /etc/zvp5/nginx-ip-ban.toml --check-config
cd zvp5/deployment/nginx-ip-ban && sudo ./install.sh --role backend

# 4. 若 unit 因历史/自定义限流处于 failed（本包 unit 已 StartLimitIntervalSec=0，
#    正常不会触发）：先 reset-failed 再 start
sudo systemctl reset-failed zvp5-nginx-ip-ban.service
sudo systemctl start zvp5-nginx-ip-ban.service

# 5. 彻底重置配置（会丢线上 protected_ips，务必先备份）
sudo mv /etc/zvp5/nginx-ip-ban.toml /root/nginx-ip-ban.toml.old
sudo ./install.sh --role backend
```

### 常见失败排障

| 现象 / 错误 | 常见原因 | 排查命令 |
|---|---|---|
| `inbox directory is unavailable` (503) | `tmpfiles.d` 未应用或 `/var/lib/zvp5/nginx-ip-ban` 权限不对 | `sudo systemd-tmpfiles --create /etc/tmpfiles.d/zvp5-nginx-ip-ban.conf && ls -ld /var/lib/zvp5/nginx-ip-ban/*` |
| `AI_AGENT_TOOL_TIMEOUT` (504，审计 `outcome=unknown`) | `zvp5-nginx-ip-ban.path` 未启用、`.service` 失败或 helper 长时间排队 | `systemctl status zvp5-nginx-ip-ban.path zvp5-nginx-ip-ban.service && journalctl -u zvp5-nginx-ip-ban.service -n 50`；随后用 `nginx_ip_ban_list` 核对是否已生效 |
| `AI_AGENT_RESULT_UNVERIFIED` (502，审计 `outcome=unknown`) | result 属主不是 root / 权限过宽 / JSON 损坏 / 结果文件被替换 | `ls -l /var/lib/zvp5/nginx-ip-ban/results/`；必要时删除对应 result 并重新执行幂等操作 |
| `INCLUDE_MISSING` (503) | 尚未在 Nginx 配置中添加 `include` 片段 | 运行 `zvp5-nginx-ip-ban --check-config` 核对 `include_configured` |
| `PROTECTED_IPS_UNCONFIGURED` (503) | `protected_ips` 只有 loopback/内网，封禁被 fail-closed 拒绝 | 编辑 TOML 加入本机公网/上游/管理员出口 IP 后重跑 `--check-config` |
| `NGINX_TEST_FAILED` (502) | `nginx -t` 报错（helper 已自动回滚片段，运行态未变） | 本机手工运行 `nginx -t`；详细输出见 `journalctl -u zvp5-nginx-ip-ban.service` |
| `NGINX_RELOAD_FAILED` (502) | reload 失败，磁盘已回滚但运行态未确认 | 手工 `nginx -t` + reload；再 `nginx_ip_ban_list` 核对片段与实际生效状态 |
| `ROLLBACK_TEST_FAILED` / `ROLLBACK_FAILED` (502) | 回滚后配置仍不合法 / 回滚写盘失败 | 按 3.4 人工修复片段并执行 `nginx -t`；journal 有原始输出 |
| `TARGET_DISABLED` (503) | 请求了本机未启用的 target（Agent 侧本版本只发 `normal`） | 通过 `nginx_ip_ban_list` 查看本机 `available_targets` |

---

## 6. 既有残余风险与运维清理

这些是**当前架构承认的残余风险**，本版本不扩架构解决：

1. **共享 `www-data` uid**：后端进程与该 uid 下任何其他进程都能往 inbox 写请求。
   helper 只能校验文件属主/权限/schema/IP，无法区分「是 zvp5 后端」还是「同 uid 的
   其他进程」。缓解：限制机器上以 www-data 运行的服务，inbox 目录
   `0770 root:www-data`，并依赖双人 TOTP 控制封禁入口。彻底隔离需要 per-service
   uid 或 Unix socket 鉴权，属于后续架构工作。
2. **双人授权 30 分钟缓存**：`dual_auth` 对 `(operator_oid, action)` 缓存成功审批
   默认 1800 秒；窗口内同一管理员再次执行同类写操作不需要另一位管理员重新输码。
   缓解：可用 `DUAL_AUTH_CACHE_TTL_SECONDS=0` 关闭缓存；高危时段结束后可调用
   `clear_grants()`（或重启后端）立即失效。
3. **结果/inbox 无永久 TTL**：helper 每次运行只清理 24 小时前的 result（每次最多
   100 个），inbox 为「不写 result 不删除」策略，正常路径不会堆积；异常遗留需人工
   清理。建议纳入日常巡检：

   ```bash
   # 只看不删：列出超过 3 天仍留在 inbox（说明 result 写失败或 unit 异常）
   sudo find /var/lib/zvp5/nginx-ip-ban/inbox -type f -name '*.json' -mtime +3 -print

   # 清理确认无用的遗留请求与 7 天前 result（先确认 inbox 无待处理项）
   sudo find /var/lib/zvp5/nginx-ip-ban/inbox -type f -name '*.json' -mtime +3 -delete
   sudo find /var/lib/zvp5/nginx-ip-ban/results -type f -name '*.json' -mtime +7 -delete
   sudo find /var/lib/zvp5/nginx-ip-ban/inbox -type f -name '.*.tmp.*' -mtime +1 -delete

   # 清理后触发一次处理，确认队列为空
   sudo systemctl start zvp5-nginx-ip-ban.service
   ```

   如需自动化，可用 tmpfiles.d 的 `e` 规则或独立 systemd timer 做年龄清理，但不要
   清理仍在 inbox 中等待重试的请求（先看 journal 是否点名）。

# Nginx IP 封禁受限 Helper 部署说明

本目录提供 ZVAgent `nginx_ip_ban_*` 工具的宿主机执行侧资产（root helper + systemd `.path`/`.service` + `tmpfiles.d` + TOML 配置模板）。

完整架构、安全边界、失败语义、残余风险与排障见 [`../../docs/NGINX_IP_BAN.md`](../../docs/NGINX_IP_BAN.md)。

## 文件清单

| 文件 | 安装目标 | 权限 | 用途 |
|---|---|---|---|
| `zvp5-nginx-ip-ban` | `/usr/local/sbin/zvp5-nginx-ip-ban` | `0755 root:root` | 受限 Python helper（无第三方依赖） |
| `zvp5-nginx-ip-ban.path` | `/etc/systemd/system/zvp5-nginx-ip-ban.path` | `0644 root:root` | 监听 `inbox` 非空并拉起 `.service` |
| `zvp5-nginx-ip-ban.service` | `/etc/systemd/system/zvp5-nginx-ip-ban.service` | `0644 root:root` | `oneshot` root 服务处理请求并写回 `results`（含最小加固） |
| `zvp5-nginx-ip-ban.tmpfiles.conf` | `/etc/tmpfiles.d/zvp5-nginx-ip-ban.conf` | `0644 root:root` | 创建 `/var/lib/zvp5/nginx-ip-ban/{inbox,results,locks}` |
| `nginx-ip-ban.toml.example` | `/etc/zvp5/nginx-ip-ban.toml` | `0640 root:root` | Target 定义（`normal` / `edge`）与 `protected_ips` |
| `install.sh` | — | `0755` | 幂等安装脚本（`--role backend` / `frontend`），安装末尾校验实际 enabled target |

## 关键约束

- 后端 `zvp5.service` 运行在 `User=www-data`、`NoNewPrivileges=true`、`ProtectSystem=full`，不可用 `sudo`/setuid；必须通过 `/var/lib/zvp5/nginx-ip-ban/inbox` 与 root helper 解耦。
- **Agent 本版本只承诺后端本机 `normal`**：模型可见目标只有 `normal`，不提供 SSH/HTTP 中继。`edge` 仍可由本机 root 运维使用，但前端没有 Agent 生产者。
- `add` 前 `protected_ips` 必须至少有一个 `is_global` 条目（本机公网 IP、上游、管理员出口）；CGNAT `100.64.0.0/10` 不算，`0.0.0.0/0`/`::/0` 会被配置校验拒绝。否则 helper fail-closed 返回 `PROTECTED_IPS_UNCONFIGURED`。`remove` 只做单 IP 语法规范化，事后加入保护名单的地址仍可解封；include 被移除后 add/remove 都 fail-closed，需先恢复 include 或手工处理片段。
- `cmd_timeout_seconds` 上限被 clamp 到 15s（与后端 65s 等待预算匹配）；调用方 timeout 需大于 65s。
- 必须由管理员**人工**将 `include` 指令加入 nginx 配置并执行配置测试后才能生效；本脚本不会自动修改主配置或站点 vhost。
- `install.sh` 先运行 `--check-config` 并按 `--role` 校验实际 enabled target，**通过后才 enable**；失败会 exit 1，并 disable 之前已启用的 unit（不再 `|| true` 掩盖）。恢复步骤见主文档第 5 节；若 unit 因历史/自定义限流处于 failed（本包 unit 已 `StartLimitIntervalSec=0`），先 `reset-failed` 再 `start`。
- service unit 通过 `ReadWritePaths` 只放开 state dir、`/etc/nginx/snippets`、`/etc/edge/snippets` 与 `/run`；若改了 `state_dir` / `deny_file`，必须同步改 unit，否则 helper 会因权限失败（inbox 保留，不丢请求）。

## 快速启用与回滚

```bash
# zvp-backend 安装（仅启用 normal，供 Agent 使用）
sudo ./install.sh --role backend

# zvp-frontend 安装（仅启用 edge，仅本机受控运维）
sudo ./install.sh --role frontend

# 回滚停用（移除 include 后 reload，并停用 path 单元）
sudo systemctl disable --now zvp5-nginx-ip-ban.path
```

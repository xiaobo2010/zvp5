# ZVAgent 运维设计（文件 / SSH / 数据库）

> 状态：**契约冻结**。基线：`feature/agent-core` 工作区（活动域 agent 已落地并通过 101 项测试）。
> 本文只定义「扩到运维」的增量与不可协商的不变量；活动域既有行为不改变。
> **2026-12 权限放开修订（最高优先级）**：全部工具权限放开——任何通过 AI 面鉴权的角色都拿到同一份完整工具声明（`tool_specs` 不再按角色裁剪），工具级 permission 恒真；guard 统一为 `ops_auth.ensure_active_operator`（只现查库确认账号存在且未封禁，不要求 admin）。**全部写工具 `direct=True` 直接执行**：不建提案、不需要管理员授权、不需要双人动态码 / TOTP；`/proposals/{oid}/confirm` 仅保留兼容旧提案，不再要求 `totp_code`。通用 DB 写的表级 policy 拦截对 Agent 放行。新增批量/检查/历史 IP 封禁工具与只读观测工具 `port_list` / `process_list` / `disk_usage`；下文历史条款与本节冲突时以本节为准。
> **2026-12-23 工具粒度优化**：新增 OpenCode 风格的 `fs_edit`（按精确文本局部替换并返回 diff）、`fs_grep`（递归正则搜索）、`fs_glob`（glob 查路径）；`fs_read` 支持 `offset`/`next_offset` 分页。单次工具结果上限放宽到 16000 字符，`fs_list`/`db_rows`/`db_query`/`host_exec`/`ssh_exec` 的上限与超时同步放宽，单轮工具调用上限 12；工具描述统一改为「写操作直接执行」口径。
> **2026-12-23 私有工具细粒度优化**：读工具普遍支持按需投影 `fields`、分页 `page`/`offset`、`limit`/`size` 上限放宽与更完整过滤；`platform_logs` 支持分页、`data_chars`、字段投影与 500 条/页；`ai_call_logs` 支持 90 天窗口、分页、`model`/`key_scope`/`purpose`/`request_id`/`provider` 过滤与 `fields`；`ai_gateway_status`/`ai_prompt_audit_list`/`attachment_stats`/`volunteer_audit`/`settings_snapshot`/`scheduler_jobs`/`scheduler_status`/`agent_queue_status`（`include_runs`）/`user_lookup`/`ban_history`/`port_list`/`process_list`/`nginx_ip_ban_history`/`db_schema`/`user_search`/`list_activities`/`list_activity_members`/`user_activities`/`list_groups`/`activity_statistics`/`user_volunteer_time`/`script_catalog` 均补充可按需参数与更完整的返回信息。
> **2026-10-29 命名与安全修订**：AI 产品统一称 **ZVAgent**（「智能体 / AI 助手 / Agent」同指此产品，「AI 网关」仍是模块名）；新增只读 `ban_history`、只读场景与 fail-closed 审核语义，见 §10。

---

## 0. 不变量（任何实现都不得违反）

1. **模型不是安全边界**。能力由封闭工具注册表 + 权限谓词决定，提示词只影响语气。
2. **写操作直接执行（2026-12 修订）**。全部写工具注册时统一 `direct=True`：模型调用即执行并落 `executed` 事件，不生成提案、不等待人工确认。旧提案接口保留用于兼容历史行。
3. **不需要管理员授权与双人验证（2026-12 修订）**。工具声明向所有 AI 角色开放，permission 恒真，guard 只校验账号当前有效/未封禁；所有写工具不含 `dual_auth_action`，确认旧提案也不需要 TOTP。通用 DB 写的表级 policy 拦截同时对 Agent 放行（`_admin_only` 现为开放访问）。
4. **批准的就是执行的**。`ARGS_PAYLOAD` 全文 + `ARGS_HASH` 覆盖全文；确认时重算失败 → 409，
   一次都不执行。`ARGS_SUMMARY` 只用于展示，永不参与校验。
5. **权限每次现查**。工具执行前每次走 `ops_auth.ensure_active_operator` 现查库：账号存在且未封禁；不信任 token 快照，不再要求 admin 角色。
6. **审计是旁路，但拒绝也要有行**。`AI_CALL_LOGS` 每一轮一行；门禁/preflight 拒绝同样一行
   （`status='rejected'`）。审计写失败只 warning，不改变业务结论。
7. **正文不落审计**。`AI_AGENT_EVENTS.RESULT_SUMMARY` ≤500 字符且必须经 `redact()`：
   文件正文、SQL 参数值、命令输出只在 `PREVIEW`（提案期）与响应体里出现，不复制进事件摘要。
8. **提示词前缀稳定**。服务端 system 段版本化并固定在最前；`tools` 按 name 排序；
   动态内容（工具结果、用户消息）只追加在尾部。前缀一变，缓存全灭。

---

## 1. 线上契约（冻结）

前缀 `/api/ai/agent`，鉴权 `Depends(get_current_user)` + `_has_ai_access`。
成功裸 JSON，失败 `{"error":{message,type,code}}` + `X-AI-Request-Id`。

### 1.1 `POST /run`

```json
{"messages":[{"role":"user","content":"看看 /var/log 最近改了哪些文件"}],"model":"glm-4.6v-flash"}
```

- `messages`：1–50 条，`role ∈ {user, assistant}`。**`system` 由服务端注入，客户端传 → 400
  `AI_AGENT_BAD_ARGUMENTS`**（缓存前缀与行为护栏都归服务端）。
- `model` 可省；显式指定必须在当前用户可见目录内，否则 404 `model_not_found`。
  - **存量 `provider/model` 合格 ID 只是首选**：agent 会话 run 在未传 `provider`
    （自动模式）时仍允许按同裸名跨 provider 兜底。
  - 任务化 run 提交（`POST /api/ai/conversations/{oid}/runs`）另支持 admin-only 可选
    `provider` 字段：按**裸名在目标 provider 上重新解析**（合格 ID 的前缀只用来取裸名），
    目标没声明该模型就是 404 `model_not_found`——不是 400 `model_provider_mismatch`；
    那个 400 只属于 `/v1/chat/completions` 的「`provider` 与合格 ID 前缀指向不同渠道」。
  - 显式 `provider` 是**硬锁**，且约束必须跨进程存活：入队时编码进 `AI_RUNS.MODEL`
    （`lock:<provider>`，零 DDL，见 §13）。进程重启后 queued 的 run 续跑、或
    `run_cache` 被 LRU 淘汰之后，仍然只打这一家；失败/冷却不切候选。标记损坏
    （有前缀、后缀不是规范名）时 run 直接 `failed` + `AI_RUN_PROVIDER_LOCK_INVALID`，
    **绝不**退回自动路由。
  - 实际命中的 provider 以 `AI_CALL_LOGS`（`provider` / `model`，qualified）为唯一真相；
    进程内 `run_cache` 里的 `provider` 只是同进程展示快路径，重启后可以为空。

响应：

```json
{
  "request_id": "hex32",
  "content": "最终回答",
  "stop_reason": null,
  "rounds": 3,
  "usage": {"prompt_tokens": 1200, "completion_tokens": 300, "total_tokens": 1500,
            "cache_read_tokens": 1024, "cache_write_tokens": 0},
  "events": [{"round_no":1,"tool_name":"fs_list","tool_kind":"read",
              "args_summary":"{\"path\":\"/var/log\"}","result_summary":"…",
              "status":"executed"}],
  "proposals": [{
    "oid":"hex32","tool_name":"fs_write","summary":"写入 12 行到 /etc/x.conf",
    "args_summary":"{\"path\":\"/etc/x.conf\",\"content\":\"…\"}",
    "preview":{"kind":"diff","path":"/etc/x.conf","diff":"@@ -1,3 +1,4 @@ …","truncated":false},
    "expires_at":"2026-10-25 12:40:00",
    "requires_dual_auth": true
  }]
}
```

- `stop_reason ∈ {null, "max_iterations", "token_budget", "timeout", "cancelled"}`。
- `rounds` = 实际发生的上游调用轮数；`usage` = 全轮累计（`null` 表示上游未报）。
- 单次 run 的 wall-clock 上限 `AI_AGENT_RUN_TIMEOUT_SECONDS`（默认 300s）；超时**不丢已有结果**：
  返回当前 `content`（可能为 ""）+ `stop_reason="timeout"`，并落一行 `status='timeout'` 审计。

### 1.2 `POST /proposals/{oid}/confirm`

```json
{"totp_code":"123456"}
```

- `totp_code`：工具 `requires_dual_auth=true` 时必填（运维写工具默认 true；活动域两条写工具保持 false，
  不改变既有行为）。**义工业务表的 DML 提案为 false**：`db_insert` / `db_update` / `db_delete`
  的 `table` 命中 `services/agent/policy.py::VOLUNTEER_TABLES` 时，仍需本人确认但不要求动态码；
  非义工表（`USERS` / `AI_*` / `BAN_*` / `SYSTEM_SETTINGS` 等）与 `db_ddl` 仍为 true。
  缺失 → 422 `AI_AGENT_TOTP_REQUIRED`；格式错 → 422；码错/已被用/无第二管理员 → 403/409，
  与 `dual_auth` 的既有语义逐字一致（翻译 `DualAuthError`）。
- **30 分钟授权缓存**：首次校验通过后，同一 `operator` 的同一 `action`（`agent_write`）在
  `DUAL_AUTH_CACHE_TTL_SECONDS`（默认 1800，`0` = 关闭）内**不必再输码**；此时候略 `totp_code` 直接 200。
  缓存命中写一条 `system_dual_auth` 审计并带 `cached=true`。换人/换 action 不继承。
  响应与 `GET /proposals` 必须回 `dual_auth_cached`（布尔）让前端决定是否弹码框。
- 成功 → `{"status":"confirmed","result_summary":"…","approver_oid":"…","dual_auth_cached":false}`。
- 状态机：`proposed → executing → confirmed | failed`；驳回：`proposed → rejected`；
  过期：`proposed → expired`（**CAS**，输掉竞态不得覆盖终态）。
- 并发确认：CAS 失败 → 409 `AI_AGENT_PROPOSAL_CONFLICT`。

### 1.3 `POST /proposals/{oid}/reject`

无请求体；语义同上，`proposed → rejected`。

### 1.4 新增查询端点（本批必须）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/proposals?status=proposed&limit=20` | 本人待确认提案（按 `created_at` 倒序；过期行顺手落 `expired`） |
| GET | `/runs/{request_id}` | 一次 run 的事件时间线（`list_for_request`），用于刷新后回看 |

`GET /proposals` 的 `limit ≤ 50`，只查本人（`actor_oid`）。

---

## 2. `ToolDef` v2（`services/agent/tools.py`）

```python
@dataclass(frozen=True)
class ToolDef:
    name: str
    description: str
    kind: str                                   # READ | WRITE
    params: dict                                # JSON Schema
    permission: Callable[[dict], bool]          # 纯函数，快速否决
    impl: Callable[..., Awaitable[Any]]         # 读：执行；写：执行（apply）
    prepare: Callable[..., Awaitable["ProposalDraft"]] | None = None  # 仅写：生成预览/摘要
    guard: Callable[[dict], Awaitable[None]] | None = None            # 现查库权限闸（运维工具必填）
    dual_auth_action: str | None = None         # 非空 → 确认时必须 TOTP
    dual_auth_exempt: Callable[[dict], bool] | None = None  # 命中 → 本条提案免 TOTP
```

- 注册校验：`READ` 不得声明 `prepare`/`dual_auth_action`/`dual_auth_exempt`；`WRITE` 必须有 `impl`；
  运维写工具必须同时有 `prepare` 与 `guard`；`dual_auth_exempt` 只能与 `dual_auth_action` 同时出现。
- `tool_specs()` 改为**按 name 排序**输出（缓存前缀稳定，不随注册顺序漂移）。
- 现有 10 个活动域工具签名不变；`prepare=None` 时提案预览回落
  `{"kind":"args","args":{...}}`，`requires_dual_auth=false`。

`ProposalDraft`（`services/agent/proposal.py`）：

```python
@dataclass(frozen=True)
class ProposalDraft:
    summary: str          # ≤200 字符，人读的一句话
    preview: dict         # 结构化预览，直接回给前端并落 PREVIEW（CLOB）
```

---

## 3. 提案 v2（`services/agent/proposal.py` + V034）

新增列（`ai_agent_events`）：

| 列 | 类型 | 语义 |
|---|---|---|
| `ARGS_PAYLOAD` | `CLOB` | 完整可复原参数（canonical JSON）；`ARGS_HASH` 覆盖它 |
| `PREVIEW` | `CLOB` | 确认界面用的结构化预览（diff / 命令 / SQL / 行变更） |
| `APPROVER_OID` | `VARCHAR2(32)` | 双人码审批人；活动域无 TOTP 时为 NULL |
| `CONFIRMED_AT` | `TIMESTAMP` | 实际执行时间 |

- `ARGS_SUMMARY` 保留 ≤500，**仅展示**：`ARGS_PAYLOAD` 超过 500 时 summary 做截断并加 `…`，
  不再拒绝建提案（原 `AI_AGENT_ARGS_TOO_LARGE` 删除）。
- 兼容旧行：`ARGS_PAYLOAD IS NULL` 时回落到 `ARGS_SUMMARY` 校验（活动域已落库的提案不失效）。
- `status` CHECK 增加 `executing`（V034 先 `DROP CONSTRAINT` 再重建，幂等吞错）。
- 状态迁移全部走 `WHERE status = <预期>` 的 CAS；`_mark_expired` 必须改 CAS。

---

## 4. 运维工具清单（新增，全部落在 `services/agent/ops_tools.py`）

权限：`permission=_admin_only`（`per` 含 admin）+ `guard=ops_auth.ensure_system_admin`。
读写分界与既有 REST 完全一致；参数上限取 `services/file_ops.py` / `db_content.py` 的常量，不另立。

### 4.1 读（自动执行，仍落事件）

| 工具 | 参数 | 实现 | 结果上限 |
|---|---|---|---|
| `fs_list` | `path`, `limit=100`(1–200), `offset=0` | `file_ops.list_dir` | 100 条、总 8KB |
| `fs_stat` | `path` | `file_ops.stat_entry` | 8KB |
| `fs_read` | `path`, `max_bytes=8000`(≤32768) | `file_ops.preview_file`，仅文本 | 8KB |
| `db_schema` | — | `db_content.list_schema` | 200 表 |
| `db_columns` | `table` | `db_content.get_columns` | 8KB |
| `db_rows` | `table`, `limit=50`(≤200), `offset=0`, `order_by?`, `desc=false` | `db_content.read_rows` | 50 行 |
| `db_query` | `sql`, `limit=100`(≤500) | `validate_readonly_sql` + `db_content.run_query` | 100 行、30s |

`db_*` 一律 `async with session_scope() as s:`。

### 4.2 写（2026-12 起直接执行；下表为工具能力清单）

| 工具 | 参数 | 预览 | 执行 |
|---|---|---|---|
| `fs_write` | `path`, `content`, `encoding="utf-8"` | 统一 diff（`difflib.unified_diff`，超 40KB 截断并标 `truncated`）；新文件 `kind="new_file"` | `file_ops.write_text` |
| `fs_mkdir` | `path` | `{kind:"mkdir",path}` | `file_ops.make_dir` |
| `fs_rename` | `source`, `target` | `{kind:"rename",from,to}` | `file_ops.rename_path` |
| `fs_delete` | `path`, `recursive=false` | `{kind:"delete",path,entries,entries_truncated}`（条目数 >10000 由服务层拒绝） | `file_ops.delete_path` |
| `fs_chmod` | `path`, `mode`(0–511) | `{kind:"chmod",path,from,to}`（八进制字符串） | `file_ops.chmod_path` |
| `db_insert` | `table`, `values`(object) | `{kind:"row_insert",table,columns,values}` | `db_content.insert_row` |
| `db_update` | `table`, `key`(object), `values`(object) | `{kind:"row_update",table,key,values}` | `db_content.update_row` |
| `db_delete` | `table`, `key`(object) | `{kind:"row_delete",table,key}` | `db_content.delete_row` |
| `db_ddl` | `sql`, `confirm?` | `{kind:"sql",sql,summary,verb,target,destructive}`（`validate_ddl_sql` 先行校验，非法直接 `AgentError`） | `db_content.run_ddl` |
| `ssh_exec` | `command`(≤1024), `timeout=30`(≤60) | `{kind:"command",target:"root@127.0.0.1:22",command}` | `agent.ssh_exec.run_once` |
| `host_exec` | `command`(≤2000), `timeout=60`(≤120) | 本机命令 | `agent.host_exec.run_once` |
| `nginx_ip_ban_add_many` / `remove_many` | `ips`(1–50 单 IP), `target`, `reason` | 批量逐个应用并返回每项结果 | `nginx_ip_ban.add_ban/remove_ban` |
| `nginx_ip_ban_check` | `ip`, `target` | 查单个 IP 是否在封禁列表 | `nginx_ip_ban.check_ban` |
| `nginx_ip_ban_history` | `ip?`, `limit`(≤50) | 查询 `nginx_ip_ban` 审计流水 | `app_logs` |
| `port_list` / `process_list` / `disk_usage` | 可选过滤/limit 或绝对路径 | 只读观测 | `tools_ops_observe` |

**SSH 硬约束**：目标只来自 `ssh_bridge.load_target()`，客户端无法指定；单次 `conn.run`，
`check=False`；输出 8KB 截断（stdout/stderr 分别计）；每次执行写一条
`audit_system_op(action="agent_ssh_exec", log_type="system_ssh_command")`，detail 只含命令与退出码。

**敏感值**：`db_*.values` 与 `ssh_exec.command` 允许出现在 `PREVIEW` 与 `ARGS_PAYLOAD`（确认与重放需要），
但 `ARGS_SUMMARY` / `RESULT_SUMMARY` 必须脱敏：`ops_tools.redact()` 抹掉 `password|secret|token|key`
键值、`--password=` 形态、以及超过 200 字符的字符串（换成长度标注）。

---

## 5. 迁移 V034

`db/oracle/ddl/V034__agent_proposal_payload.sql`：

- `ALTER TABLE ai_agent_events ADD (args_payload CLOB, preview CLOB, approver_oid VARCHAR2(32), confirmed_at TIMESTAMP)`（幂等吞 -1430/-955）。
- `DROP CONSTRAINT ck_ai_agent_events_status` + 重建含 `executing`（吞 -2264/-2443/-955）。
- 同步：`db/models.py`、`V001__initial_schema.sql`、`tests/test_ai_ddl_mirror.py`、
  `db/repos/oracle/ai_agent_events.py` 的列投影与 insert/update、`db/repos/protocols.py`、`db/backends.py`。

`db/oracle/ddl/README.md` 增一行；**不得**再改 V032/V033（已定为增量基线）。

---

## 6. 提示词与缓存

`services/agent/prompt.py`：

```python
PROMPT_VERSION = "ops-v1"
SYSTEM_PROMPT = f"[{PROMPT_VERSION}] 你是 zvp 平台运维助手 …（能力边界、只读优先、写操作必须提案、
不得推断未读取的文件内容、路径必须绝对、禁止声称已执行未提案的操作）"
```

- `executor.run` 组装：`[system(PROMPT_VERSION)] + 客户端 messages`。
- `_call_upstream` 内对每个候选 entry 调 `prompt_cache.request_body(payload, entry)`，
  返回 `cache_key` 并透传进 `_audit_round(cache_key=...)`。
- 预算/用量：`total_tokens is None` 时按 `(prompt_tokens or 0) + (completion_tokens or 0)` 累计；
  两者都无 → 按 `prompt_chars/4 + completion_chars/4` 估算，保证预算闸永不为 0。

---

## 7. 车道与文件白名单（互不重叠）

| 车道 | 独占文件 |
|---|---|
| A 核心 | `services/agent/{tools,proposal,executor,prompt}.py`、`routers/ai_agent_router.py`、`db/models.py`、`db/oracle/ddl/V034*.sql`、`V001`、`db/oracle/ddl/README.md`、`db/repos/oracle/ai_agent_events.py`、`db/repos/protocols.py`、`db/backends.py`、`tests/test_agent_{tools,proposals,executor}.py`、`tests/test_ai_ddl_mirror.py`、`tests/test_ban_rule_crud.py` |
| B 运维工具 | `services/agent/{ops_tools,ops_auth,ssh_exec}.py`、`services/agent/__init__.py`、`services/ssh_bridge.py`（仅新增 `connect()`）、`tests/test_agent_ops_tools.py` |
| C 前端 | `src/views/ai/**`、`src/components/ai/**`、`src/api/ai/agent.ts`、`types/ai.d.ts`、`src/i18n/locales/ai.ts` |
| D 集成 | 主会话：跑验证、修跨车道缝隙 |

**禁止**：任何车道改 `services/ai/*`；B 不碰 A 的文件；C 不碰后端。

---

## 8. 验收

后端：
```bash
.venv/bin/python -m pytest -q tests/test_agent_tools.py tests/test_agent_proposals.py \
  tests/test_agent_executor.py tests/test_agent_ops_tools.py tests/test_ai_ddl_mirror.py
.venv/bin/python -m pytest -q                      # 全量，已知 2 条 umask 假失败（0o664 vs 0o644）
.venv/bin/python -m db.ddl_check                   # no drift
```
前端：
```bash
npx vue-tsc --noEmit && npx eslint src/views/ai src/components/ai src/api/ai
npx vitest run src/components/ai src/api/ai
```

功能（离线桩，不打真实上游）：读工具端到端、写工具提案 → TOTP 确认 → 执行、错码 403、
重放 409、过期 410、并发确认 409、`stop_reason` 三态、拒绝路径有审计行。

---

## 9. 平台运维工具与「直接执行」写工具（`services/agent/tools_platform.py`）

第一节的「写操作只出提案」有一个**受控例外**：巡检 agent 需要在管理员上线之前就把
灌爆接口的账号关掉，等确认的窗口里攻击已经完成。例外只覆盖「封禁/解封」这一类
可逆、且**只作用于非管理员**的动作。

### 9.1 `ToolDef.direct`（框架层）

```python
direct: bool = False   # True → 过完 permission + guard + 参数收敛后直接调用 impl
```

注册期（`_register`，import 时执行）四条硬校验，任何一条不满足直接 `ValueError`：

1. `direct=True` 只能用于 `kind=WRITE`；
2. name 必须在 `tools.DIRECT_WRITE_TOOL_NAMES` 里（当前 = `user_ban` / `user_unban`
   / `device_unban`）；
3. 必须有 `guard`（现查库）与 `impl`；
4. 不得同时声明 `dual_auth_action`（`direct` 与 TOTP 互斥，同时声明等于把双人
   授权静默跳过）。

执行期（`executor._run_tool`）：写工具若 `direct` 为真，跳过 `proposal.propose`，
直接执行；事件仍是 `status='executed'`，但 `ARGS_SUMMARY` 里带 `"direct": true`
（`_direct_args_text`），审计侧才能把「模型自己落库」与「用户确认过的提案」分开。
`direct=False` 的写工具路径一个分支都没动。

### 9.2 工具清单

权限全部 `permission=_admin_only` + `guard=ops_auth.ensure_system_admin`（每次现查库、重算
权限、封禁检查，fail closed）。

| 工具 | kind | direct | 参数 | 数据源 / 实现 |
|---|---|---|---|---|
| `platform_logs` | read | — | `keyword?`, `ltype?`（逗号多选）, `exclude_ltype?`, `log_level?`, `user_oid?`, `xuehai_id?`, `time_start?`, `time_end?`, `days?`(1–90), `limit≤50` | `app_logs.list_page` + 一条 `GROUP BY ltype` 聚合（Top 20）；返回含 `client_ip`/UA；时间窗超 90 天自动截断而非报错 |
| `db_diagnostics` | read | — | — | `db_monitor.collect_fast/collect_slow/collect_sessions` + 池状态 |
| `backup_status` | read | — | — | `adb_backup.backup_snapshot()`（冻结结构 + `alerts`） |
| `scheduler_status` | read | — | — | 函数内 `import main` 读 `scheduler.get_jobs()` |
| `device_ban_list` | read | — | `query?`, `page`, `size≤100` | `device_bans.list_page` + `device_ban_counters.get_counts` |
| `user_ban` | write | ✓ | `user_oid` 或 `business_id`、`reason`（必填）、`duration_days?`（空=永久） | `users.set_ban(source="agent")` + `ban_records.insert` + `app_logs(ban_change)` |
| `user_unban` | write | ✓ | `user_oid` 或 `business_id`、`reason`（必填） | `users.clear_ban` + `ban_records.insert` + `app_logs` |
| `device_unban` | write | ✓ | `xuehai_id`、`reason`（必填） | `device_bans.delete` + `device_ban_counters.delete` + `app_logs(device_ban)` |

### 9.3 直接执行为什么不会被滥用

五层，全部在服务端，prompt 只是话术：

1. **能力声明层**：非 admin 的 tools 数组里根本没有这 8 个工具（`DEPARTMENT_TOOL_NAMES`
   不含它们），模型连「有这个能力」都不知道；
2. **注册期**：`direct` 只认三个名字（清单是代码常量，模型改不了）；
3. **执行层 `permission`**：纯函数快速否决 `per` 里没 admin 的调用；`guard` 现查库
   重算角色与封禁状态（token 里的 `per` 只是快照，撤权/封禁立刻生效，闸门自身故障
   时 fail closed）；
4. **目标层（`_assert_target_allowed`）**：不能是操作者自己；目标权限用
   `get_user_permissions(库里 roles)` 重算，含 `admin` 一律 403 `AI_AGENT_FORBIDDEN`
   ——模型无法用「自动封禁灌水账号」的名义把管理组关掉；
5. **留痕**：每次执行写 `ban_records`（`source='agent'`、操作者 oid）+ `app_logs`
   （`ban_change` / `device_ban` + `warning`，属 `PROTECTED_LTYPES` 不被保留期清理）
   + agent 事件行（`direct: true`）。封禁与解封同级，二者都可逆。

### 9.4 已知前置依赖

`ban_records.source` 的 CHECK 目前只允许 `('admin','rule')`（`db/models.py` 与
V013 DDL）。`source='agent'` 需要配套迁移把该约束放宽（`banned_devices.source`
同理，虽然本层的 `device_unban` 只删行）。迁移落地前 `user_ban` / `user_unban`
会在**状态变更之前**被数据库拒绝，并翻译成 503 `AI_AGENT_TOOL_FAILED`（流水先写、
状态后写，所以拒绝时没有任何副作用残留）。

---

## 10. ZVAgent 命名与安全语义（2026-10-29）

### 10.1 命名

AI 产品对外统一称 **ZVAgent**。文档、界面文案、日志描述里的「智能体 / AI 助手 / Agent」都是同一产品的旧称，不再混用；「AI 网关」指 `/api/ai/*` 这一模块，不是产品名。

### 10.2 内容安全：fail-closed + 立即封号

`run_queue.submit` 的审核顺序固定：**密码门（只读场景豁免）→ 关键词规则 → LLM 灰区闸 → 入队**。任何一步拒绝都不产生 run，也不扣额度。

| 情形 | 对外 | 对内 |
|---|---|---|
| 规则命中 / 灰区判定为破坏性 | 422 `AI_SAFETY_REJECTED` + 固定文案「该请求未通过内容安全审核。」 | 记 `ban_violations` 证据（5 分钟去重）+ 警告账本 + 按 `BAN_RULES.penalties` **首档立即封号** |
| 判定跑不起来（无凭据 / 超时 / 5xx / 坏 JSON） | 同样 422 `AI_SAFETY_REJECTED` | **不记违规、不封号**：没有判定结论就没有证据 |
| 已在封禁中 / 同一份证据重试 | 同样 422 | 只记新证据，不再推梯度、不重复处罚 |
| admin | 直接放行 | 写一条 `ai_moderation_unrestricted` 审计（「审核没跑」这个事实必须留痕） |

对外不区分「警告」与「封禁」，也不解释处罚梯度：回给攻击者的差异就是调参信号。「首次只警告」的旧语义已废除——警告给不出阻止力，而命中的原文本身已是可复核证据。

实现：`services/ai/moderation.py`（规则）、`services/ai/safety_guard.py`（灰区判定）、`services/violation_guard.py:record_agent_jailbreak`（证据与封禁）、`services/agent/run_queue.py:_reject_unsafe`（协议翻译）。

### 10.3 只读场景（`terminal` / `file_edit`）

终端页与文件编辑器通过 `POST /api/ai/scenes/{scene}/runs` 提问，与普通 ZVAgent 会话共用会话 + run 管线，但：

1. **工具只读**：执行器按 `scene` 把 `tool_specs` 裁到 `kind='read'`；写工具、提案流、`ssh_exec`、数据库 DML/DDL 都不在 `tools` 数组里。这不是提示词约束，模型连能力声明都看不到。
2. **参考内容不落消息表**：`context`（≤8000）先脱敏再截断，只注入 prompt 与 prompt 留存；`ai_messages` 里只有用户问题本身。
3. **跳过 30 分钟密码门**：只读 + admin 的风险面是「能看」而不是「能改」；豁免条件写死在 `run_queue.submit`，不开放成参数——那等于给调用方一个跳过门禁的开关。
4. **会话隔离与保留**：`ai_conversations.scene` 非空即场景会话，普通列表固定 `scene IS NULL`；14 天保留，级联删除 messages / runs。

### 10.4 新增只读工具 `ban_history`

`services/agent/tools_ops_extra.py`。参数 `user_oid` 或 `business_id` 恰好一个，`limit` 1–20（默认 10）。返回：

| 字段 | 内容 |
|---|---|
| `user` | `oid` / `name` / `business_id` / `banned` / `ban_until` |
| `records` | 最近封禁流水（`source` / `rule_code` / `reason` / `permanent` / `started_at` / `expires_at` / 操作者） |
| `tiers` | 该用户在每个 `rule_code` 下已被封过的次数与最近时间 |
| `violations` | 最近 30 天违规信号按 `trigger_code` 的**批次**计数（同一 batch 多行只算一次） |
| `rules` | 启用规则的 `penalties` 梯度（原样透出） |
| `device` | 绑定设备的 `xuehai_id_masked` / `ban_count` / `last_banned_at` |
| `note` | 解释「`tiers.count + 1` 档即本次应执行档位，超出数组按最后一档」 |

它是**只读**工具，直接执行并落 `ai_agent_events`；权限镜像 `admin` + 现查库。学海 ID 打码后再返回，避免把设备标识写进对话。

### 10.5 文件根目录 jail 与 agent 工具

`fs_list` / `fs_stat` / `fs_read` / `fs_write` / `fs_mkdir` / `fs_rename` / `fs_delete` / `fs_chmod` 全部走 `services/file_ops`，与 HTTP 文件管理端点共用同一条边界：

- 只允许 `ALLOWED_ROOTS = ("/www/zvms4",)`；判定在 `realpath` **之后**按路径段比较（`/www/zvms40` 不会被 `/www/zvms4` 放行），`..` 与符号链接都逃不出去。（2026-11-14：`/home` 分支因生产 `ProtectHome=true` 未生效而删除。）
- 越界 → 403 `FILES_ROOT_FORBIDDEN`；`/proc` / `/sys` 与凭据文件黑名单仍是独立拒绝面。
- 因此「agent 能读全盘」不再成立：它能读的范围与管理员在文件管理器里能点的范围完全一致。

## 11. 工具结果与实时事件（2026-11-15 增补）

- **长度**：单条工具结果超过 8000 字符按 head+tail 截断，标记含
  `original_chars` 与 `sha256`；错误载荷放宽到 16000。未执行/被拒绝的调用仍有
  配对的 `tool` 消息（`error` + `code`），不会因为取消留下残链。
- **重复读**：同一 run 内同工具 + 同参数 + 同 digest 的只读结果压成 `_ref`；
  一旦出现写工具/提案，登记表清空，避免复用写前数据。
- **历史**：回放时最新 2 轮工具链保留原文，更早结果按 1200 字符收紧。
- **实时**：`GET /api/ai/runs/{run_id}/events` 提供 SSE；事件契约、背压、单
  worker 限制见 `AI_CONVERSATION_DESIGN.md` §13。轮询端点不变。

---

## 12. 本机 Nginx IP 封禁工具（`nginx_ip_ban_*`）

针对生产后端 `zvp5.service`（`User=www-data`、`NoNewPrivileges=true`、`ProtectSystem=full`）无法使用 `sudo`/setuid 的约束，新增受限文件队列桥接的本机 Nginx IP 封禁能力（完整设计见 [`NGINX_IP_BAN.md`](./NGINX_IP_BAN.md)）：

- **工具集合**（`services/agent/tools_nginx.py` + `nginx_ip_ban.py`，仅 `admin` 可见且现查库 `guard=ops_auth.ensure_system_admin`）：
  - `nginx_ip_ban_list`（read）：经受限 helper `list` 请求查询本机托管封禁清单与可用 target，不泄露主配置、`protected_ips` 或命令；
  - `nginx_ip_ban_add` / `nginx_ip_ban_remove`（write，走提案 + `WRITE_AUTH_ACTION` 双人 TOTP，不进入 `DIRECT_WRITE_TOOL_NAMES`）：只接受单个公网 IPv4/IPv6，拒绝 CIDR/主机名/端口/空白/注入字符及私网/回环/保留/多播/链路本地/配置保护地址。
- **特权解耦**：`www-data` 只向 `/var/lib/zvp5/nginx-ip-ban/inbox/<request_id>.json` 原子写入期望状态并轮询 `results/<request_id>.json`；由 systemd `zvp5-nginx-ip-ban.path` 拉起 root helper `/usr/local/sbin/zvp5-nginx-ip-ban` 读取 `/etc/zvp5/nginx-ip-ban.toml`、按 target 加 `flock`、原子替换 `deny` 片段并在 `reload` 前强制执行 `nginx -t`（失败自动回滚）。
- **独立性与审计**：`zvp-backend`（`normal`）与 `zvp-frontend`（`edge`）各自独立安装，不跨机同步；所有执行落 `APP_LOGS`（`ltype='nginx_ip_ban'`，纳入 `PROTECTED_LTYPES`）。

---

## 13. 显式 provider 的持久化约束（2026-12 增补）

管理员在提交 run 时选的 `provider` 是**硬约束**：失败、冷却、限流都不切候选。它原来
只活在进程内（`run_queue._OVERRIDES` + `run_cache` 元信息），于是两个场景会把约束
弄丢：进程重启后 `queued` 的 run 续跑、或 `run_cache` 被 LRU 淘汰之后的同一进程。
两种情况下 run 都会退回自动路由——「只跑这一家」变成「谁有空跑谁」。

修法不引入 DDL：把约束编码进唯一一个既有可写列 `AI_RUNS.MODEL`（`VARCHAR2(120)`，
允许 NULL），由 `services/agent/run_lock.py` 统一编解码。

- **编码**：`lock:<provider>`，`<provider>` 必须是规范名
  `[a-z0-9][a-z0-9_-]{1,63}`（与建渠道时的名字校验同一口径），整串最长 69。
- **解码三分支**：无前缀 = 不是锁（该列仍是「本次提交的模型记录」，可为 NULL）；
  有前缀 + 合法后缀 = 锁；有前缀 + 非法后缀 = **损坏**。
- **fail-closed**：损坏时 `_execute` 不发起任何上游调用，run 直接 `failed` +
  `error_code=AI_RUN_PROVIDER_LOCK_INVALID`。「读不懂就当没约束」是明令禁止的行为。
- **真相分层**：`AI_RUNS.MODEL` 的锁标记是唯一真相；`_OVERRIDES` / `run_cache` 只是
  同进程快路径。两者不一致时落库的锁胜出并记 warning。实际命中的 provider 与
  qualified model 以 `AI_CALL_LOGS` 为真相。
- **读侧**：`run_view` 的 `requested_provider` 优先取锁标记、`provider_locked` 暴露
  「这次 run 是否被锁」，锁标记**不会**作为 `model` 回显（显示为 `null`）；实际
  `provider` 仍可来自 `run_cache`，重启后允许为空。标记损坏时 `provider_locked=true`
  但 `requested_provider=null`（不拿内存值假装「请求方已知」）。
- **保留前缀与自动 run**：`lock:` 是保留前缀，而自动路径的模型记录来自用户
  （scene 的按次模型、定时任务里解析不了的裸文本）。这类名字**只丢记录、不丢
  执行**：`_persisted_model`（交互提交）与 `scheduled_runner._canonical_model`
  （定时任务的三个「原样保留」出口）见到任何 `lock:` 前缀（大小写不敏感，含损坏
  形态）一律写 `NULL`；该列本来就不参与选路，所以自动 run 照常按会话/覆盖模型
  执行，`provider_locked=false`、不会 403、也不会钉渠道。
- **不变式**：显式请求必须解析出规范 provider 名。选路层若返回空（未来重构丢了
  锁），`submit` 直接 `AI_RUN_PROVIDER_LOCK_INVALID` 500，绝不静默入队一个
  「看起来显式、实际自动」的 run。
- **损坏标记不可靠旧幂等键恢复**：同一 `client_msg_id` 的重试会被判成
  `AI_RUN_PROVIDER_CONFLICT`（无法证明与旧约束相容），换新键重新提交才会走正常
  入队；旧 run 已经以 `AI_RUN_PROVIDER_LOCK_INVALID` 终止，不会重跑。
- **幂等矩阵**（同一 `client_msg_id` 重试）：

  | 已有 run | 本次请求 | 结果 |
  |---|---|---|
  | 自动（无锁） | 不传 `provider` | 202 dedupe |
  | 自动（无锁） | 指定 X | 409 `AI_RUN_PROVIDER_CONFLICT` |
  | 锁 X | 指定 X | 202 dedupe |
  | 锁 X | 不传 `provider` | 202 dedupe，保留 X |
  | 锁 X | 指定 Y | 409 `AI_RUN_PROVIDER_CONFLICT` |

  冲突额外落一条 `status='rejected'` 的 `AI_CALL_LOGS`，不静默忽略；损坏的旧标记
  同样按冲突处理。
- **权限仍走原路**：锁定的 provider 被删除、不再可见、或执行身份已非 admin 时，
  由既有选路 fail-closed（`provider_not_found` / `provider_forbidden` /
  `provider_unavailable`），不新增旁路。

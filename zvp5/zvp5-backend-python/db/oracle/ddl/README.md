# db/oracle/ddl — Oracle ADB schema

Versioned, hand-written Oracle DDL for the `zvms_new` → Oracle ADB migration.

| File | Purpose |
| ---- | ------- |
| `V001__initial_schema.sql` | 28 tables + 26 indexes for all of `zvms_new` (fresh-install mirror of V002–V015). Idempotent. |
| `V002__add_users_banned.sql` | Adds `USERS.BANNED NUMBER(1)` + `ck_users_banned` to an existing instance. Idempotent. |
| `V003__relax_activities_text_null.sql` | Relaxes `ACTIVITIES.DESCRIPTION/APPROVER/PLACE` to nullable (Mongo `''` → Oracle NULL). Idempotent. |
| `V004__retire_mongo_tables.sql` | Adds `APP_LOGS`/`EXPORT_TASKS`/`IMPORTS` and extends `GROUPS` with `TYPE`/`PERMISSIONS` on an existing instance. Idempotent. |
| `V005__add_groups_description.sql` | Adds `GROUPS.DESCRIPTION VARCHAR2(1000)` on an existing instance. Idempotent. |
| `V007__add_files.sql` | Adds `FILES`/`FILE_OCR`/`FILE_EVENTS` + 8 indexes (Files/attachments API) on an existing instance. Idempotent. |
| `V008__add_app_logs_xuehai_index.sql` | Adds `ix_app_logs_xuehai_id` (APP_LOGS device 学海 ID filter) on an existing instance. Idempotent. |
| `V009__statistics_rework.sql` | Adds the deferred `GROUP_INDICATORS.GROUP_OID` → `GROUPS.OID` FK (`fk_group_indicators_group_oid`). Apply **after** the first `rebuild_statistics` (else ORA-02298 on legacy ids). Idempotent. |
| `V010__add_user_device_bindings.sql` | Adds `USER_DEVICE_BINDINGS` + `uq_udb_user_xuehai` UNIQUE + `ix_udb_xuehai_id` (学海 ID 身份追溯 MVP, observe-only) on an existing instance. Idempotent. |
| `V012__add_dual_auth_uses.sql` | Adds `DUAL_AUTH_USES` + `uq_dual_approver_counter` (Stage 2 双人授权 TOTP 防重放) on an existing instance. Idempotent. |
| `V013__add_ban_rules.sql` | Adds the `USERS` ban metadata columns (`BAN_REASON`/`BAN_UNTIL`/`BAN_SOURCE`/`BAN_RULE`), `BAN_RULES` + `BAN_RECORDS` (+ 2 indexes), the built-in `multi_device_login` rule seed and `ix_app_logs_user_ts` on an existing instance. Idempotent. |
| `V014__device_binding_and_temp_password.sql` | Adds `USERS.PRIMARY_XUEHAI_ID`, `TEMP_LOGIN_PASSWORDS`, `DEVICE_CHALLENGES`, `BANNED_DEVICES` and the `foreign_device_login` rule seed on an existing instance. Idempotent. |
| `V015__add_notifications.sql` | Adds `NOTIFICATIONS` (+ `ix_notifications_active_created`) and the singleton `NOTIFICATION_STATE` counter (seeded `id=1, version=0`) on an existing instance. Idempotent. |
| `V032__add_ai_call_logs_prompt_cache.sql` | Adds `AI_CALL_LOGS.CACHE_READ_TOKENS`/`CACHE_WRITE_TOKENS` (normalised prompt-prefix cache hit/write tokens) + `CACHE_KEY` (stable prefix hash, no user content) and the `ck_ai_call_logs_cache_tokens` check on an existing instance. Idempotent. |
| `V033__agent_and_prompt_audit.sql` | Adds `AI_AGENT_EVENTS` (per tool-call audit rows: executed/proposed/confirmed/rejected/expired/failed/denied) + `ix_ai_agent_events_request_id`/`ix_ai_agent_events_status_created`, `AI_PROMPT_AUDIT` (+ `ix_ai_prompt_audit_user_created`, table only — the writer ships with the monitoring lane) and the `ai_chat_burst` rule seed (`alert`, threshold 80/1h) on an existing instance. Idempotent; independent of the V032 prompt-cache migration — the shared ROUND_NO/ROLES_SNAPSHOT columns are created by whichever runs first, so order does not matter. |
| `V034__agent_proposal_payload.sql` | Adds `AI_AGENT_EVENTS.ARGS_PAYLOAD`/`PREVIEW` (CLOB: full recoverable arguments + structured confirmation preview) and `APPROVER_OID`/`CONFIRMED_AT` (dual-auth approver + actual execution time), and rebuilds `ck_ai_agent_events_status` to accept `executing` (CAS state machine `proposed → executing → confirmed｜failed`). `ARGS_HASH` now covers the full `ARGS_PAYLOAD`; `ARGS_SUMMARY` is display-only (≤500, truncated) and old rows keep confirming via the summary fallback. Idempotent. |
| `V035__ai_conversations.sql` | Adds `AI_CONVERSATIONS` / `AI_MESSAGES` / `AI_RUNS` (persistent conversations, per-message rows, background agent runs) + `ix_ai_conversations_owner_status_updated`, `uq_ai_messages_conv_seq` (+ `ix_ai_messages_conv_created`), `uq_ai_runs_active_conv`/`uq_ai_runs_active_owner` (**function unique indexes** — the key only exists while `status IN ('queued','running')`, so terminal rows never collide and a second concurrent POST hits ORA-00001 → 409), `uq_ai_runs_client_msg` (client idempotency key), `ix_ai_runs_owner_status`/`ix_ai_runs_conv_created`/`ix_ai_runs_status_heartbeat`. Idempotent. |
| `V036__system_settings.sql` | Adds `SYSTEM_SETTINGS` (one row per runtime setting, `VALUE_JSON` as plain CLOB), `USER_QUOTA_OVERRIDES` (per-user daily upload quota; NULL = inherit global) and `ix_ai_prompt_audit_created` (the existing unique index leads with `user_oid`, so the retention sweep by `created_at` cannot use it). Idempotent. |
| `V056__classify_app_log_levels.sql` | Backfills known `APP_LOGS` event types from default `info` into `debug` / `warning` / `error`; preserves explicitly assigned levels and is safe to rerun. |
| `V057__correct_safety_guard_error_level.sql` | Corrects every `ai_safety_guard_error` row to `error`, including historical rows previously mislabeled as `warning`; safe to rerun. |
| `V058__classify_audit_reads_as_info.sql` | Reclassifies normal attachment, prompt and database read audit events from `debug` to `info`, while preserving `warning` and `error`; safe to rerun. |
| `V059__ai_prompt_audit_session_id.sql` | Adds nullable `AI_PROMPT_AUDIT.SESSION_ID VARCHAR2(128 CHAR)` (prompt audit session correlation; historical rows stay NULL) and `ix_ai_prompt_audit_session_created (session_id, created_at)` for exact session filtering and per-session aggregation on an existing instance. Idempotent (ALTER swallows -1430/-942, CREATE INDEX swallows -955/-1408). |
| `V060__user_default_model_and_schedule_model_width.sql` | Adds nullable `USERS.DEFAULT_MODEL VARCHAR2(120 CHAR)` (per-user default model preference; NULL = unset, validity checked against the user's visible catalog by `services.ai.defaults`) and widens `AI_SCHEDULED_TASKS.MODEL` from `VARCHAR2(64)` to `VARCHAR2(120 CHAR)` to fit qualified `provider/model` ids. Idempotent (users ADD swallows -1430/-942, MODIFY swallows -942/-904). |
| `../models.py` (`db/models.py`) | SQLAlchemy 2.0 Core `MetaData` mirror of V001. |
| `../ddl_check.py` (`db/ddl_check.py`) | Offline drift check between the two. |

`USERS.BANNED` is the login gate (`banned = 1` → the user cannot log in;
absent/`0` → not banned). It is declared in `V001` for fresh instances and
added by `V002` for instances where `V001` was already applied.

`ACTIVITIES.DESCRIPTION`/`APPROVER`/`PLACE` are nullable: Oracle treats the
empty string as NULL, so V001's original `DEFAULT '' NOT NULL` was
unsatisfiable for the `''` values production Mongo stores there. Fresh
instances get the nullable form from `V001`; existing instances are relaxed by
`V003`.

`APP_LOGS`, `EXPORT_TASKS` and `IMPORTS` are the last three retired Mongo
collections (`zvms_new.app_logs` / `tasks` / `imports`), and `GROUPS` gains the
permission-group columns `TYPE` and `PERMISSIONS`. Fresh instances get them from
`V001`; existing instances are extended by `V004`.

`GROUPS.DESCRIPTION` backs the group-description endpoint (currently no group
carries one). Fresh instances get it from `V001`; existing instances are
extended by `V005`.

`FILES` / `FILE_OCR` / `FILE_EVENTS` back the Files/attachments API
(`zvp5/docs/FILES_API_DESIGN.md` §3): attachment metadata plus normalised bytes in a
`BLOB` (continuing the `IMPORTS.CONTENT` precedent), per-file OCR results, and an
append-only audit trail. `FILES.STATUS` is the single source of truth for the
serve gate; `OWNER_OID` carries no foreign key (same relaxation as `V006`).
Fresh instances get the three tables from `V001`; existing instances are
extended by `V007`.

`USER_DEVICE_BINDINGS` backs the 学海 ID 身份追溯 MVP: which 学海 device id a
user logs in from. It is **observe-only** — no login is ever blocked; the rows
are written by the login-time auto-bind and feed the `device_bind` /
`binding_mismatch` audit logs. 管理端的绑定列表/改绑/解绑端点已于 2026-11-19
删除（前端零调用），因此没有 HTTP 面读取全量绑定行。`USER_OID`
carries a real FK to `USERS(OID)` (the table starts empty, so no legacy id can
violate it). A revoked row is kept (`status='revoked'`); the
`(user_oid, xuehai_id)` pair is unique so a re-bind reactivates in place. Fresh
instances get the table from `V001`; existing instances are extended by `V010`.

Design conventions (JSON→CLOB+`IS JSON`, ObjectId→`VARCHAR2(24)` lowercase hex,
naive `TIMESTAMP`, deferred `GROUP_INDICATORS` FK) are documented in the header
of `V001__initial_schema.sql` and in `zvp5/docs/ADB_SCHEMA_SPEC.md` §1–§4.

`BAN_RULES` / `BAN_RECORDS` back 规则封禁（同学号多设备登录 …）while
`USERS.BANNED` stays the **only** login gate: the four new `USERS` columns
(`BAN_REASON`/`BAN_UNTIL`/`BAN_SOURCE`/`BAN_RULE`) only answer "why, until when,
and who/which rule". `BAN_UNTIL IS NULL` with `BANNED = 1` means a permanent ban;
an expiry task unbans rule bans at their `BAN_UNTIL`. `BAN_RECORDS` is the
append-only ledger that drives escalating penalties (one row per ban event, the
row count for `(USER_OID, RULE_CODE)` picks the next step from the rule's
`PENALTIES`). `BAN_RULES.CONFIG`/`PENALTIES` are **bounded** JSON documents and
therefore `VARCHAR2(2000 CHAR)` + `IS JSON` rather than CLOB. The built-in
`multi_device_login` rule is seeded with the fixed oid
`0b0000000000000000000001` via an idempotent `MERGE ... WHEN NOT MATCHED THEN
INSERT`, so re-running never overwrites admin edits. `ix_app_logs_user_ts`
(`APP_USER, TS_RAW`) backs the rule's evidence query
`COUNT(DISTINCT XUEHAI_ID)` over a time window. Fresh instances get all of this
from `V001` (same seed); existing instances are extended by `V013`.

`AI_CONVERSATIONS` / `AI_MESSAGES` / `AI_RUNS` back the 持久会话 + 后台任务化智能体
(`zvp5/docs/AI_CONVERSATION_DESIGN.md` §2). `AI_CONVERSATIONS` holds one row per session
(`summary` + `summary_upto_seq` are the compaction watermark; `tokens_*` /
`context_tokens` / `message_count` are accumulators defaulting to `0`),
`AI_MESSAGES` holds one row per message (`seq` is per-conversation and unique —
allocated inside the conversation row lock), and `AI_RUNS` holds one row per agent
execution whose `oid` is also `ai_call_logs.request_id` / `ai_agent_events.request_id`.
**Active-run uniqueness is enforced by the database**, not only by the application:
`uq_ai_runs_active_conv` / `uq_ai_runs_active_owner` are `CASE WHEN status IN
('queued','running')` function unique indexes, so terminal rows (NULL key, which
Oracle does not index) never conflict, while two concurrent submits on the same
conversation collapse into one ORA-00001 → `409 AI_RUN_CONFLICT`.
`uq_ai_runs_client_msg` gives a retried `client_msg_id` the same `run_id` instead of
a second run. No foreign keys between the three tables: deletion is explicit and
batched (`messages → runs → conversation`, ROWNUM batches), because Oracle has no
`ON DELETE CASCADE` here. `MODE` is an Oracle reserved word, so its physical name is
the quoted `"MODE"` (stored upper-case; unquoted `mode` still resolves). Fresh
instances get everything from `V001`; existing instances are extended by `V035`.

`SYSTEM_SETTINGS` / `USER_QUOTA_OVERRIDES` back the 在线设置中心
(`services/settings_runtime.py`). `SETTING_KEY` is the registry key (e.g.
`ai.allowed_roles`); `VALUE_JSON` is a **plain CLOB holding JSON text**, not
`CLOB + IS JSON`: the common values are scalars (`"department"`, `120`, `true`)
and Oracle 19c's `IS JSON` rejects scalars (21c's `IS JSON SCALAR` would be
needed). `USER_QUOTA_OVERRIDES` NULL means "inherit the global setting", not
"zero" — zero is a real limit (uploads disabled for that user). Neither table
carries a foreign key. `ix_ai_prompt_audit_created` backs the retention sweep,
which filters by `created_at` alone and therefore cannot use the existing
`(user_oid, created_at)` unique index. Fresh instances get all of this from
V001; existing instances are extended by `V036`.

`NOTIFICATIONS` / `NOTIFICATION_STATE` back the 站内通知 feature
(`docs/NOTIFICATIONS_API.md`). A notification stores its immutable send-time
identity (`AUTHOR_OID`, `AUTHOR_NAME`, `CREATED_AT`) plus a per-notice
`VERSION` revision. The singleton `NOTIFICATION_STATE` row (`id = 1`) holds the
global version, incremented in the same transaction as every successful
create/edit/delete so clients can use a single cheap version check. `AUTHOR_OID`
carries **no** foreign key: notices must survive deletion of the sending
account. Fresh instances get both tables and the `id=1, version=0` seed from
`V001`; existing instances are extended by `V015`.

## Applying V001

Targets, in order (spec §4): **`<ADB_TEST>` first, verify, then `<ADB_PROD>`.**

Run the whole file as the schema owner with SQLcl (`sql`) or SQLcl/sqlplus:

```bash
# SQLcl (recommended)
sql admin@<ADB_TEST> @V001__initial_schema.sql

# or sqlplus
sqlplus admin/<password>@<ADB_TEST> @V001__initial_schema.sql
```

Each statement is wrapped in a PL/SQL `EXECUTE IMMEDIATE` block, so run the file
in a client that executes `/` line terminators (SQLcl / sqlplus both do).

### Applying versioned migrations

`V002` onward are applied one file at a time. The bundled runner uses the
application's own session factory (wallet/DSN/credentials from `settings.py`),
so it works on hosts that ship neither SQLcl nor sqlplus:

```bash
.venv/bin/python misc/apply_ddl.py --dry-run v052   # parse only, no connection
.venv/bin/python misc/apply_ddl.py v052             # apply
```

Statements are split on a line containing only `/`, exactly like SQLcl. Every
file is idempotent (each `ALTER`/`CREATE` swallows the "already exists" codes),
so re-running is the supported way to repair a half-applied migration. Nothing
is applied automatically at application startup — production runs are done by
hand in a release window.

### Verify after applying

```sql
-- 12 tables
SELECT table_name FROM user_tables ORDER BY table_name;

-- constraints per table (PK / UQ / FK / CHECK)
SELECT table_name, constraint_type, constraint_name
FROM   user_constraints
WHERE  table_name IN (
       'USERS','GROUPS','ACTIVITIES','ACTIVITY_MEMBERS','USER_TIME',
       'TIME_ACADEMIC_YEAR','TIME_WITH_ORIGIN','TIME_WITH_ORIGIN_STAT',
       'GROUP_INDICATORS','INDICATORS','DAILY_EXPORTS','LOGS')
ORDER BY table_name, constraint_type;

-- 7 indexes
SELECT index_name, table_name, uniqueness
FROM   user_indexes
WHERE  table_name IN ('USERS','ACTIVITIES','ACTIVITY_MEMBERS','TIME_ACADEMIC_YEAR');

-- CLOB columns with IS JSON checks
SELECT table_name, column_name FROM user_tab_columns
WHERE  data_type = 'CLOB' ORDER BY table_name, column_name;
```

Then repeat on `<ADB_PROD>`.

## Idempotency

Every object is created inside:

```sql
BEGIN
  EXECUTE IMMEDIATE 'CREATE ...';
EXCEPTION
  WHEN OTHERS THEN
    IF SQLCODE != -955 THEN RAISE; END IF;   -- ORA-00955: name already used
END;
/
```

`CREATE INDEX` also swallows **ORA-01408** (index already exists):

```sql
IF SQLCODE NOT IN (-955, -1408) THEN RAISE; END IF;
```

So re-running `V001__initial_schema.sql` against an instance that already has
some or all objects is safe and is a no-op for the ones that exist. Any other
error is re-raised.

## Application user quota (ORA-01950)

The DB user that owns these objects needs **tablespace quota**, otherwise the
first `CREATE TABLE` fails with `ORA-01950: no privileges on tablespace
'<TS>'`. Grant it before applying:

```sql
ALTER USER zvp5_app QUOTA UNLIMITED ON DATA;   -- or a specific size, e.g. 2G
```

(`DATA` is the ADB default tablespace for the user's schema; adjust if yours
differs.)

## Offline drift check

`db/ddl_check.py` compares `db/models.py` against V001 **without any DB
access**. Run it after editing either side:

```bash
python -m db.ddl_check
```

It compiles each `Table` with the Oracle dialect, parses both sides into a
canonical structure (case-folded, whitespace-collapsed, `VARCHAR2(n CHAR)` ≙
`VARCHAR2(n)`, order- and name-insensitive for constraints/indexes) and prints
a per-table `PASS`/`FAIL`. Exit code is non-zero on any drift. See the module
docstring for the full normalization rules.

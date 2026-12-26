-- ============================================================================
-- V060__user_default_model_and_schedule_model_width.sql
-- ----------------------------------------------------------------------------
-- 在 V001~V059 已应用的实例上：
--   1. USERS += DEFAULT_MODEL VARCHAR2(120 CHAR) —— 用户默认模型（可空）
--   2. AI_SCHEDULED_TASKS.MODEL: VARCHAR2(64) → VARCHAR2(120 CHAR)
--
-- 为什么要有这一列：
--   * 模型选择此前只跟随「目录里第一个可见模型」，用户每次新建会话/定时任务
--     都得重新挑；把偏好落库才能跨设备、跨客户端一致。
--   * 只存字符串（可空，NULL = 未设置）。合法性由 services.ai.defaults 在读写
--     时对照该用户当前可见目录判定：个人 key 可能过期/删除，历史值失效时必须
--     回落到可用列表，而不是让读路径 500。因此这里刻意不做 CHECK / 外键。
--
-- 为什么放宽定时任务的 MODEL：
--   * 模型 ID 已统一为合格 ID ``provider/model``，最长 120 字符；原来的
--     VARCHAR2(64) 装不下，建任务时会在落库处 ORA-12899。
--
-- 形状：
--   USERS.DEFAULT_MODEL VARCHAR2(120 CHAR) NULL
--   * 无默认值、无索引：NULL 就是「未设置」；单用户读写都按主键 OID 定位。
--   AI_SCHEDULED_TASKS.MODEL VARCHAR2(120 CHAR) NULL
--   * 只放宽长度，保留原有可空语义（NULL = 执行期回落默认模型）。
--
-- 回滚：
--   ALTER TABLE users DROP COLUMN default_model;   -- 只丢默认模型偏好
--   -- 若已有 >64 字符的 model 数据，不能直接缩回 VARCHAR2(64)，先清洗再缩容：
--   -- ALTER TABLE ai_scheduled_tasks MODIFY (model VARCHAR2(64 CHAR));
--
-- 幂等性：
--   * ADD 吞 ORA-01430（列已存在 = 重跑）与 ORA-00942（表不存在，由更新的基线建齐）；
--   * MODIFY 同类型重复执行无副作用；表/列不存在时吞 ORA-00942 / ORA-00904，
--     其它错误（如缩容 ORA-01441）照常 RAISE。
--
-- 执行：本文件只入库，不会自动执行（应用启动不跑 DDL）。生产在发版窗口用
--   python misc/apply_ddl.py v060
-- 手工执行（--dry-run 只解析不连库）。
--
-- 前置：无（V001 的 USERS 与 V040 的 AI_SCHEDULED_TASKS 已存在）。注意后端必须
-- **先**上列再发新版本：新接口会读写这一列，列不存在时表现为 ORA-00904 → 500。
--
-- This file is mirrored by db/models.py / V001 (fresh instances get the same
-- columns); run `python -m db.ddl_check` to verify models/V001 stay in sync
-- (offline, no DB access).
-- ============================================================================

BEGIN
  EXECUTE IMMEDIATE 'ALTER TABLE users ADD (default_model VARCHAR2(120 CHAR))';
EXCEPTION
  -- -1430: 列已存在；-942: 表不存在（由更新的基线建成）。
  WHEN OTHERS THEN
    IF SQLCODE NOT IN (-1430, -942) THEN RAISE; END IF;
END;
/

BEGIN
  EXECUTE IMMEDIATE 'ALTER TABLE ai_scheduled_tasks MODIFY (model VARCHAR2(120 CHAR))';
EXCEPTION
  -- -942: 表不存在；-904: 列不存在（由更新的基线建成）。
  WHEN OTHERS THEN
    IF SQLCODE NOT IN (-942, -904) THEN RAISE; END IF;
END;
/

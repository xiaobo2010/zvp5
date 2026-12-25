-- ============================================================================
-- V059: ai_prompt_audit 增加 session_id（prompt 审计按会话统计）
--
-- 目的：把同一段对话/同一次 agent run 的 prompt 审计行归到同一个 session_id，
-- 支持按会话过滤与会话聚合统计（GET /api/ai/prompts/stats）。历史行保持 NULL，
-- 聚合时作为独立 NULL 桶保留。
--
-- Idempotency:
--   ALTER TABLE ADD 列吞 ORA-01430（列已存在）/ ORA-00942（表不存在，由更新基线建）；
--   CREATE INDEX 吞 ORA-00955（索引名已存在）/ ORA-01408（同列索引已存在）。
-- ============================================================================

BEGIN
  EXECUTE IMMEDIATE 'ALTER TABLE ai_prompt_audit ADD (session_id VARCHAR2(128 CHAR))';
EXCEPTION
  WHEN OTHERS THEN
    IF SQLCODE NOT IN (-1430, -942) THEN RAISE; END IF;
END;
/

BEGIN
  EXECUTE IMMEDIATE 'CREATE INDEX ix_ai_prompt_audit_session_created ON ai_prompt_audit (session_id, created_at)';
EXCEPTION
  WHEN OTHERS THEN
    IF SQLCODE NOT IN (-955, -1408) THEN RAISE; END IF;
END;
/

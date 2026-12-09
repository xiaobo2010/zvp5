-- ============================================================================
-- V058: 正常业务访问与审计事件归为 info
--
-- 附件查看/审核、管理员查看提示词及只读数据库操作都需要常规审计留痕，
-- 不属于开发诊断信息。仅修正空、debug、info 级别；保留既有 warning/error。
-- ============================================================================

UPDATE app_logs
   SET log_level = 'info'
 WHERE (log_level IS NULL OR log_level IN ('debug', 'info'))
   AND ltype IN (
     'attachment_view', 'attachment_status', 'attachment_verify',
     'system_db_read', 'system_db_query', 'ai_prompt_access'
   );
/

COMMIT;
/

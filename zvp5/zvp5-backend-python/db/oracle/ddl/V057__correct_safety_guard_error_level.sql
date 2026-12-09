-- ============================================================================
-- V057: 安全守卫故障必须标记为 error
--
-- V056 只把空级别和 info 回填为 error。修复之前已被错误写成 warning 的历史行，
-- 并确保这类明确的系统故障今后统一显示为 error。仅更改级别，不触碰日志正文。
-- ============================================================================

UPDATE app_logs
   SET log_level = 'error'
 WHERE ltype = 'ai_safety_guard_error'
   AND (log_level IS NULL OR log_level <> 'error');
/

COMMIT;
/

-- ============================================================================
-- V056: APP_LOGS 按事件语义补齐历史级别
--
-- 过去多数业务日志都被默认写成 info。只把仍为 info / NULL 的可确定类型改为
-- debug / warning / error；已有明确级别（尤其临时密码会话提升的 warning）保留。
-- 普通业务记录继续为 info，未知类型不猜测。脚本可安全重跑。
-- ============================================================================

UPDATE app_logs
   SET log_level = 'debug'
 WHERE (log_level IS NULL OR log_level = 'info')
   AND ltype IN (
     'attachment_view', 'attachment_status', 'attachment_verify',
     'system_db_read', 'system_db_query', 'ai_prompt_access'
   );
/

UPDATE app_logs
   SET log_level = 'warning'
 WHERE (log_level IS NULL OR log_level = 'info')
   AND ltype IN (
     'login_fail', 'auth_maintenance_blocked', 'totp_view', 'user_hard_delete',
     'ban_change', 'ban_rule_skipped', 'device_mismatch', 'device_required',
     'binding_mismatch', 'temp_password_fail', 'security_alert',
     'ai_quota_request_reject', 'ai_moderation_unrestricted',
     'agent_jailbreak_warning', 'platform_misuse_report',
     'platform_misuse_violation'
   );
/

UPDATE app_logs
   SET log_level = 'error'
 WHERE (log_level IS NULL OR log_level = 'info')
   AND ltype = 'ai_safety_guard_error';
/

COMMIT;
/

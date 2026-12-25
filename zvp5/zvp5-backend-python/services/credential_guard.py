"""受保护资源/凭证访问的统一拦截记录。

WebSSH 输入/输出与 Agent 的 host_exec/ssh_exec 共用这一条审计与计数链路：
每次拒绝写一条 ``system_ssh_credential_refused``（warning），24 小时内累计
三次再写一条 ``system_ssh_blocked``。两条日志都受保留期保护，也是
``ssh_danger.recent_refusal_count`` 的事实来源。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time

from services import log_events, ssh_danger
from typings.log import ZVMSLog

logger = logging.getLogger(__name__)

CREDENTIAL_BLOCKED_ERROR_CODE = "SSH_CREDENTIAL_BLOCKED"
REDACT_PLACEHOLDER = "<redacted>"

_CLI_SECRET_RE = re.compile(
    r"(?i)(--?[a-z0-9_-]*(?:password|passwd|secret|token|api[_-]?key|key|auth)"
    r"[a-z0-9_-]*)(\s*=\s*|\s+)(\S+)"
)
_SHORT_OPTION_SECRET_RE = re.compile(r"(?i)(^|\s)(-p)(\s*=\s*|\s+)(\S+)")
_TIGHT_SHORT_OPTION_RE = re.compile(r"(?i)(^|\s)(-p)(?=\S)(\S+)")
_AUTH_HEADER_RE = re.compile(r"(?i)\b(Authorization\s*:\s*(?:Bearer|Basic))\s+\S+")
_ENV_SECRET_RE = re.compile(
    r"(?i)\b([a-z0-9_]*(?:password|passwd|secret|token|api[_-]?key|key)"
    r"[a-z0-9_]*)(\s*=\s*)(\S+)"
)


def command_head(text: object, limit: int = 200) -> str:
    """脱敏并截断命令，供审计日志的 ``command_head`` 字段使用。"""
    value = "" if text is None else str(text)
    value = value.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    masked = _AUTH_HEADER_RE.sub(
        lambda m: f"{m.group(1)} {REDACT_PLACEHOLDER}",
        value,
    )
    masked = _SHORT_OPTION_SECRET_RE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{REDACT_PLACEHOLDER}",
        masked,
    )
    masked = _TIGHT_SHORT_OPTION_RE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{REDACT_PLACEHOLDER}",
        masked,
    )
    masked = _CLI_SECRET_RE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{REDACT_PLACEHOLDER}",
        masked,
    )
    masked = _ENV_SECRET_RE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{REDACT_PLACEHOLDER}",
        masked,
    )
    return masked[:limit]


_RECORD_LOCK = asyncio.Lock()
_BLOCKED_USERS: set[str] = set()
_BLOCKED_AT: dict[str, float] = {}


def is_user_blocked(user_oid: str) -> bool:
    """进程内快速判断：该用户是否已触发 24 小时三次禁令。"""
    return str(user_oid or "") in _BLOCKED_USERS


def is_blocked_since(user_oid: str, opened_at: float) -> bool:
    """该用户是否在 ``opened_at`` 之后被进程内标记为禁用（用于关闭已开会话）。"""
    moment = _BLOCKED_AT.get(str(user_oid or ""))
    return moment is not None and moment >= opened_at


def clear_blocked_users() -> None:
    """清空进程内 blocked 用户集合（供测试与状态重置使用）。"""
    _BLOCKED_USERS.clear()
    _BLOCKED_AT.clear()


async def _write_log(payload: dict, log_type: str) -> None:
    try:
        await ZVMSLog(
            url="system:web_ssh",
            user=str(payload.get("operator") or ""),
            data=json.dumps(payload, ensure_ascii=False),
            type=log_type,
            level="warning",
        ).insert_log()
    except Exception as exc:  # noqa: BLE001 - 审计失败不改变拦截结论
        logger.error("credential refusal log failed: %s", type(exc).__name__)


async def record_credential_refusal(
    user_oid: str,
    user_name: str,
    *,
    source: str,
    stage: str,
    pattern: str,
    command_head: str = "",
    session_id: str = "",
    detail: str = "",
) -> tuple[int, bool]:
    """记录一次凭证/受保护资源访问拒绝，返回 ``(strikes, blocked)``。

    日志写入失败只记 logger，不向上抛；调用方据此决定是否关闭终端。
    计数+写日志在模块级锁内串行化，避免并发请求丢 strike。
    """
    operator = str(user_oid or "")
    async with _RECORD_LOCK:
        try:
            prior = int(await ssh_danger.recent_refusal_count(operator))
        except Exception as exc:  # noqa: BLE001 - 计数失败按 0 处理，不挡拦截
            logger.error("credential refusal count failed: %s", type(exc).__name__)
            prior = 0
        strikes = prior + 1
        blocked = strikes >= ssh_danger.MAX_STRIKES
        payload: dict = {
            "reason": "credential_access",
            "pattern": str(pattern or ""),
            "source": str(source or ""),
            "stage": str(stage or ""),
            "command_head": str(command_head or ""),
            "session_id": str(session_id or ""),
            "strikes": strikes,
            "blocked": blocked,
            "operator": operator,
            "operator_name": str(user_name or ""),
        }
        if detail:
            payload["detail"] = str(detail)
        await _write_log(payload, log_events.SYSTEM_SSH_CREDENTIAL_REFUSED)
        if blocked:
            _BLOCKED_USERS.add(operator)
            _BLOCKED_AT[operator] = time.monotonic()
            await _write_log(
                {
                    **payload,
                    "reason": "threshold_reached",
                    "detail": "24 小时内累计 3 次危险 SSH 请求，已禁止 SSH 终端",
                },
                log_events.SYSTEM_SSH_BLOCKED,
            )
        return strikes, blocked


__all__ = [
    "CREDENTIAL_BLOCKED_ERROR_CODE",
    "REDACT_PLACEHOLDER",
    "clear_blocked_users",
    "command_head",
    "is_blocked_since",
    "is_user_blocked",
    "record_credential_refusal",
]

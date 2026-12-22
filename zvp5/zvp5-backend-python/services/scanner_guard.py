"""扫描/诱饵命中的自动处置：日志限频与 Nginx 自动封禁。

命中 scanner decoy 或 honeypot 的请求原先每个都写一条 ``security_alert``，
外部扫描器一天能打出数万行；这里做两件事：

1. 同一 ``(client_ip, reason)`` 在 :data:`ALERT_DEDUPE_SECONDS` 内只落一条日志，
   被合并掉的次数在窗口过后的下一条日志里以 ``suppressed`` 回填；
2. 异步把公网来源 IP 交给 ``services.agent.nginx_ip_ban`` 的受限 helper 封禁。

``127.0.0.1`` / ``::1`` 以及其它非公网地址永远不触发封禁（显式排除本机，也交给
helper 原有的公网校验兜底）。封禁本身有独立节流，避免扫描器在 helper 完成前
连续触发多次 inbox 请求。
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import time
from collections import OrderedDict

logger = logging.getLogger(__name__)

#: 同一来源 + 原因的告警合并窗口（秒）。
ALERT_DEDUPE_SECONDS = 300.0
#: 同一 IP 的自动封禁重试节流窗口（秒）。
BAN_THROTTLE_SECONDS = 300.0
#: 记录表上限；攻击源很多时按最旧淘汰，避免常驻内存随扫描增长。
MAX_TRACKED_KEYS = 4096

# key -> [窗口起始 monotonic, 窗口内被合并次数]
_alert_windows: OrderedDict[tuple[str, str], list[float | int]] = OrderedDict()
# ip -> 最近一次提交封禁的 monotonic
_ban_recent: OrderedDict[str, float] = OrderedDict()
_ban_tasks: set[asyncio.Task] = set()


def reset_state() -> None:
    """清空限频状态（测试用；生产不调用）。"""
    _alert_windows.clear()
    _ban_recent.clear()


def should_log_alert(client_ip: str, reason: str, *, now: float | None = None) -> tuple[bool, int]:
    """判断这次命中是否落日志；返回 ``(是否写入, 上次窗口合并次数)``。"""
    moment = time.monotonic() if now is None else now
    key = ((client_ip or "").strip()[:64], (reason or "").strip()[:32])
    entry = _alert_windows.get(key)
    if entry is not None and moment - float(entry[0]) < ALERT_DEDUPE_SECONDS:
        entry[1] = int(entry[1]) + 1
        return False, 0
    suppressed = int(entry[1]) if entry is not None else 0
    _alert_windows[key] = [moment, 0]
    _alert_windows.move_to_end(key)
    while len(_alert_windows) > MAX_TRACKED_KEYS:
        _alert_windows.popitem(last=False)
    return True, suppressed


def classify_ip(raw_ip: str) -> tuple[str, str]:
    """校验来源是否可封禁；返回 ``(归一化 IP 或空串, 状态)``。

    状态为 ``eligible`` 或 ``skipped_*``。只允许公网单地址，显式排除回环。
    """
    text = (raw_ip or "").strip()
    if not text:
        return "", "skipped_no_ip"
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return "", "skipped_invalid"
    if addr.is_loopback:
        return "", "skipped_loopback"
    if (
        addr.is_unspecified
        or addr.is_multicast
        or addr.is_link_local
        or addr.is_private
        or addr.is_reserved
        or getattr(addr, "is_site_local", False)
        or not addr.is_global
    ):
        return "", "skipped_non_global"
    return str(addr), "eligible"


def _mark_ban_attempt(ip: str, *, now: float | None = None) -> bool:
    moment = time.monotonic() if now is None else now
    previous = _ban_recent.get(ip)
    if previous is not None and moment - previous < BAN_THROTTLE_SECONDS:
        return False
    _ban_recent[ip] = moment
    _ban_recent.move_to_end(ip)
    while len(_ban_recent) > MAX_TRACKED_KEYS:
        _ban_recent.popitem(last=False)
    return True


def schedule_auto_ban(client_ip: str, reason: str, *, now: float | None = None) -> str:
    """按需在后台提交自动封禁，返回可直接写进告警日志的状态。"""
    clean_ip, status = classify_ip(client_ip)
    if status != "eligible":
        return status
    if not _mark_ban_attempt(clean_ip, now=now):
        return "throttled"
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return "skipped_no_loop"
    task = loop.create_task(_run_auto_ban(clean_ip, reason))
    _ban_tasks.add(task)
    task.add_done_callback(_ban_tasks.discard)
    return "queued"


async def _run_auto_ban(ip: str, reason: str) -> None:
    try:
        from services.agent import nginx_ip_ban

        result = await nginx_ip_ban.auto_ban_scanner_ip(
            ip=ip,
            reason=f"scanner:{reason}",
        )
    except Exception as exc:  # noqa: BLE001 - 后台封禁失败不能影响请求响应
        logger.warning("scanner auto ban failed ip=%s error=%s", ip, type(exc).__name__)
        return
    logger.info(
        "scanner auto ban ip=%s changed=%s already_banned=%s",
        ip,
        bool(result.get("changed")),
        bool(result.get("already_banned")),
    )


__all__ = [
    "ALERT_DEDUPE_SECONDS",
    "BAN_THROTTLE_SECONDS",
    "classify_ip",
    "reset_state",
    "schedule_auto_ban",
    "should_log_alert",
]

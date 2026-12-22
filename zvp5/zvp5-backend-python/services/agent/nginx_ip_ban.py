"""Agent Nginx IP 封禁桥接服务（www-data 侧只写 inbox + 轮询 results）。

权限隔离边界：
- 后端进程以 ``www-data`` 运行且受 ``NoNewPrivileges=true`` / ``ProtectSystem=full``
  限制，不得调用 ``sudo``、setuid、``host_exec`` 或任何 shell。
- 本模块只负责：校验 target / IP / reason、将期望状态原子写入
  ``/var/lib/zvp5/nginx-ip-ban/inbox/<request_id>.json``、轮询
  ``/var/lib/zvp5/nginx-ip-ban/results/<request_id>.json``，以及写入不可清理审计。
- 实际文件替换、``nginx -t``、``reload``、配置内 ``protected_ips`` 与 ``flock``
  全权由 root 侧受限 helper（``/usr/local/sbin/zvp5-nginx-ip-ban``）执行。

Agent 能力边界（本版本）：
- 只承诺**后端本机 normal target**。``edge`` 仍由 helper 支持，但仅用于本机受控
  运维，前端 Agent 侧没有生产者；本模块不接受模型传入 ``edge``。
- 不引入 SSH / HTTP 中继，不跨机同步。

失败语义：
- 等待 helper 的超时预算覆盖 ``flock`` 排队 + ``nginx -t`` + ``reload`` 余量；
  超时只代表「本进程没等到结果」，请求可能稍后才被执行，因此审计记
  ``outcome=unknown`` 并保留可诊断的 ``request_id``，绝不误报为「未执行」。
- result 文件必须 root 属主且非 group/world 可写；不符合即按「结果不可验证」
  处理（``AI_AGENT_RESULT_UNVERIFIED``），同样记 ``outcome=unknown``。
- helper 的 ``test_output`` / ``reload_output`` 原文只留在本机 journal，本模块
  只回传 exit code 与磁盘/运行态摘要，避免把主机配置细节泄露给模型。
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import re
import stat
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from services import log_events
from util.dual_auth import audit_system_op

from .tool_impl import AgentError

logger = logging.getLogger(__name__)

STATE_DIR = Path("/var/lib/zvp5/nginx-ip-ban")

#: 模型可见的 target 只有后端本机 normal。``edge`` 只保留在 root helper 侧。
ALLOWED_TARGETS = frozenset({"normal"})
DEFAULT_TARGET = "normal"

#: 覆盖 helper 侧 ``flock`` 排队 + 每条命令最长 15s（test + reload）+ path 单元
#: 拉起与结果落盘余量。低于 65s 会把「正在执行」误报成超时。
DEFAULT_TIMEOUT_SECONDS = 65.0
POLL_INTERVAL_SECONDS = 0.05
MAX_REASON_CHARS = 200
MAX_IP_CHARS = 64
MAX_RESULT_BYTES = 65536
MAX_BATCH_IPS = 50

#: helper 以 root 写 results（0640）。后端只信任 root 属主的结果文件。
RESULT_OWNER_UIDS: frozenset[int] = frozenset({0})

FORBIDDEN_IP_CHARS = set("/[];#{},\x00\\")

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")


def normalize_target(value: object, *, allow_none: bool = False) -> str | None:
    if value is None:
        return None if allow_none else DEFAULT_TARGET
    if not isinstance(value, str):
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT",
            "target must be 'normal'",
            400,
        )
    cleaned = value.strip()
    if cleaned not in ALLOWED_TARGETS:
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT",
            f"unknown target {value!r}; this Agent only supports the local 'normal' nginx target",
            400,
        )
    return cleaned


def _ensure_routable_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    if addr.is_loopback:
        raise AgentError("AI_AGENT_BAD_ARGUMENT", f"refusing loopback IP: {addr}", 400)
    if addr.is_unspecified:
        raise AgentError("AI_AGENT_BAD_ARGUMENT", f"refusing unspecified IP: {addr}", 400)
    if addr.is_multicast:
        raise AgentError("AI_AGENT_BAD_ARGUMENT", f"refusing multicast IP: {addr}", 400)
    if addr.is_link_local:
        raise AgentError("AI_AGENT_BAD_ARGUMENT", f"refusing link-local IP: {addr}", 400)
    if addr.is_private:
        raise AgentError("AI_AGENT_BAD_ARGUMENT", f"refusing private/internal IP: {addr}", 400)
    if addr.is_reserved:
        raise AgentError("AI_AGENT_BAD_ARGUMENT", f"refusing reserved IP: {addr}", 400)
    if getattr(addr, "is_site_local", False):
        raise AgentError("AI_AGENT_BAD_ARGUMENT", f"refusing site-local IP: {addr}", 400)
    if not addr.is_global:
        raise AgentError("AI_AGENT_BAD_ARGUMENT", f"refusing non-global IP: {addr}", 400)


def _parse_single_ip(raw_ip: object) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """只做单地址语法校验（不含公网/保护名单判定）。"""
    if not isinstance(raw_ip, str) or not raw_ip:
        raise AgentError("AI_AGENT_BAD_ARGUMENT", "ip must be a non-empty string", 400)
    if len(raw_ip) > MAX_IP_CHARS:
        raise AgentError("AI_AGENT_BAD_ARGUMENT", "ip exceeds maximum length", 400)
    if any(ch.isspace() for ch in raw_ip):
        raise AgentError("AI_AGENT_BAD_ARGUMENT", "ip must not contain whitespace", 400)
    if any(ch in FORBIDDEN_IP_CHARS for ch in raw_ip):
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT",
            "ip must be a single IPv4/IPv6 address (CIDR/port/injection chars rejected)",
            400,
        )
    try:
        return ipaddress.ip_address(raw_ip)
    except ValueError:
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT",
            f"invalid single IPv4/IPv6 address: {raw_ip!r}",
            400,
        ) from None


def normalize_single_ip(raw_ip: object) -> str:
    """仅做单 IP 语法规范化，不做 global / protected 拒绝（供解封使用）。

    解封必须能在保护名单后来加入某地址（例如事后把管理员出口 IP 加进
    ``protected_ips``）时仍然生效，因此这里不允许套用封禁侧的公网判定。
    """
    return str(_parse_single_ip(raw_ip))


def validate_ban_ip(raw_ip: object) -> str:
    """严格校验单个公网 IPv4/IPv6 并返回规范化字符串（仅用于封禁）。"""
    addr = _parse_single_ip(raw_ip)
    _ensure_routable_ip(addr)
    for attr in ("ipv4_mapped", "sixtofour", "teredo"):
        embedded = getattr(addr, attr, None)
        if embedded is None:
            continue
        if isinstance(embedded, tuple):
            for item in embedded:
                _ensure_routable_ip(item)
        else:
            _ensure_routable_ip(embedded)
    return str(addr)


def validate_reason(raw_reason: object) -> str:
    if raw_reason is None:
        return ""
    if not isinstance(raw_reason, str):
        raise AgentError("AI_AGENT_BAD_ARGUMENT", "reason must be a string", 400)
    if any(ch in raw_reason for ch in ("\r", "\n", "\x00")):
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT",
            "reason must be a single line without control characters",
            400,
        )
    cleaned = " ".join(raw_reason.strip().split())
    if len(cleaned) > MAX_REASON_CHARS:
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT",
            f"reason must be <= {MAX_REASON_CHARS} characters",
            400,
        )
    return cleaned


def validate_ban_ips(raw_ips: object, *, max_ips: int = MAX_BATCH_IPS) -> list[str]:
    """批量封禁：校验并去重一组单公网 IP；空列表/超限/任一非法直接 400。"""
    if not isinstance(raw_ips, list) or not raw_ips:
        raise AgentError("AI_AGENT_BAD_ARGUMENT", "ips must be a non-empty array", 400)
    if len(raw_ips) > max_ips:
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT", f"ips must contain at most {max_ips} entries", 400
        )
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw_ips:
        if not isinstance(item, str):
            raise AgentError("AI_AGENT_BAD_ARGUMENT", "each ip must be a string", 400)
        normalized = validate_ban_ip(item)
        if normalized not in seen:
            seen.add(normalized)
            cleaned.append(normalized)
    return cleaned


def normalize_ip_list(raw_ips: object, *, max_ips: int = MAX_BATCH_IPS) -> list[str]:
    """批量解封：只做单 IP 语法规范化与去重（不套公网/保护名单判定）。"""
    if not isinstance(raw_ips, list) or not raw_ips:
        raise AgentError("AI_AGENT_BAD_ARGUMENT", "ips must be a non-empty array", 400)
    if len(raw_ips) > max_ips:
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT", f"ips must contain at most {max_ips} entries", 400
        )
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw_ips:
        if not isinstance(item, str):
            raise AgentError("AI_AGENT_BAD_ARGUMENT", "each ip must be a string", 400)
        normalized = normalize_single_ip(item)
        if normalized not in seen:
            seen.add(normalized)
            cleaned.append(normalized)
    return cleaned


def _require_real_dir(path: Path, label: str) -> None:
    try:
        st = os.lstat(path)
    except OSError:
        raise AgentError(
            "AI_AGENT_TOOL_FAILED",
            f"nginx-ip-ban {label} directory is unavailable (tmpfiles/systemd unit not initialized)",
            503,
        ) from None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise AgentError(
            "AI_AGENT_TOOL_FAILED",
            f"nginx-ip-ban {label} path must be a real directory",
            503,
        )


def _write_inbox_atomic(inbox_dir: Path, request_id: str, payload: dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    tmp_path = inbox_dir / f".{request_id}.tmp.{os.getpid()}"
    dest_path = inbox_dir / f"{request_id}.json"
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
    try:
        view = memoryview(raw)
        written = 0
        while written < len(raw):
            written += os.write(fd, view[written:])
        os.fsync(fd)
    except BaseException:
        os.close(fd)
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    os.close(fd)
    try:
        os.chmod(tmp_path, 0o640)
        os.replace(tmp_path, dest_path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _read_result_bytes(result_path: Path) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(result_path, flags)
    except OSError as exc:
        raise AgentError(
            "AI_AGENT_RESULT_UNVERIFIED", f"failed to open helper result: {exc}", 502
        ) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise AgentError(
                "AI_AGENT_RESULT_UNVERIFIED", "helper result is not a regular file", 502
            )
        if st.st_uid not in RESULT_OWNER_UIDS:
            raise AgentError(
                "AI_AGENT_RESULT_UNVERIFIED",
                "helper result file owner is not trusted (must be root-owned)",
                502,
            )
        if st.st_mode & 0o022:
            raise AgentError(
                "AI_AGENT_RESULT_UNVERIFIED",
                "helper result file must not be group/world writable",
                502,
            )
        if st.st_size <= 0 or st.st_size > MAX_RESULT_BYTES:
            raise AgentError(
                "AI_AGENT_RESULT_UNVERIFIED", "helper result file size is invalid", 502
            )
        chunks: list[bytes] = []
        remaining = MAX_RESULT_BYTES + 1
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
    finally:
        os.close(fd)
    if not raw or len(raw) > MAX_RESULT_BYTES:
        raise AgentError(
            "AI_AGENT_RESULT_UNVERIFIED", "helper result file size is invalid", 502
        )
    return raw


def _read_result_file(result_path: Path, request_id: str) -> dict[str, Any]:
    raw = _read_result_bytes(result_path)
    if b"\x00" in raw:
        raise AgentError(
            "AI_AGENT_RESULT_UNVERIFIED", "helper result contains NUL bytes", 502
        )
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise AgentError(
            "AI_AGENT_RESULT_UNVERIFIED", "helper returned invalid JSON result", 502
        ) from None
    if not isinstance(data, dict) or data.get("request_id") != request_id:
        raise AgentError(
            "AI_AGENT_RESULT_UNVERIFIED", "helper result request_id mismatch", 502
        )
    return data


def _with_request_id(exc: AgentError, request_id: str) -> AgentError:
    """把 request_id 挂在错误上，供上层审计与排障引用。"""
    setattr(exc, "request_id", request_id)
    return exc


def _sanitize_audit_text(value: object, *, limit: int = 160) -> str:
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    text = _CONTROL_CHARS_RE.sub(" ", text).strip()
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


_HELPER_ERROR_SUMMARIES = {
    "BAD_IP": "host helper rejected the IP syntax",
    "PROTECTED_IP": "host helper refused the IP (protected list or non-routable range)",
    "UNKNOWN_TARGET": "host nginx target is not defined",
    "TARGET_DISABLED": "host nginx target is disabled",
    "INCLUDE_MISSING": "ban snippet is not included in host nginx config",
    "STATE_DIR_ERROR": "host helper state directory is unavailable",
    "PROTECTED_IPS_UNCONFIGURED": "host protected_ips is not configured yet; bans are fail-closed",
    "MAX_ENTRIES_EXCEEDED": "host deny list reached max_entries",
    "UNMANAGED_DENY_FILE": "host deny snippet is not managed by the zvp5 helper",
    "DENY_FILE_ERROR": "host deny snippet is unreadable",
    "NGINX_TEST_FAILED": "host nginx config test failed",
    "NGINX_RELOAD_FAILED": "host nginx reload failed",
    "ROLLBACK_TEST_FAILED": "host deny snippet was restored but nginx config test still fails",
    "ROLLBACK_FAILED": "host deny snippet rollback failed",
    "BAD_REQUEST_SCHEMA": "host helper rejected the request schema",
    "BAD_REQUEST_SIZE": "host helper rejected the request size",
    "BAD_REQUEST_JSON": "host helper rejected the request JSON",
    "BAD_REQUEST_OWNER": "host helper rejected the request owner",
    "BAD_REQUEST_MODE": "host helper rejected the request permissions",
    "BAD_REQUEST_FILE": "host helper rejected the request file",
    "INTERNAL_ERROR": "host helper hit an internal error",
}


def _translate_helper_failure(result: dict[str, Any], request_id: str) -> AgentError:
    code = _sanitize_audit_text(result.get("error_code") or "HELPER_ERROR", limit=64)
    # helper 的 error 文案可能带主机路径、片段行或 nginx 输出；原文只进后端
    # journal，给模型的只有稳定 code + 预置短文案 + 结构化 exit/状态摘要。
    logger.warning(
        "nginx-ip-ban helper failed request_id=%s code=%s detail=%s",
        request_id,
        code,
        _sanitize_audit_text(result.get("error"), limit=600),
    )
    summary_parts: list[str] = []
    for key in ("test_exit", "reload_exit", "rollback_test_exit"):
        val = result.get(key)
        if isinstance(val, int) and not isinstance(val, bool):
            summary_parts.append(f"{key}={val}")
    for key in ("disk_rollback", "runtime_state"):
        val = result.get(key)
        if isinstance(val, str) and val in {"restored", "failed", "unchanged", "unknown"}:
            summary_parts.append(f"{key}={val}")

    base = _HELPER_ERROR_SUMMARIES.get(code, "host helper failed")
    message = f"{base} (code={code}"
    if summary_parts:
        message += " " + " ".join(summary_parts)
    message += ")"

    if code in {
        "BAD_IP",
        "PROTECTED_IP",
        "UNKNOWN_TARGET",
        "BAD_REQUEST_SCHEMA",
        "BAD_REQUEST_SIZE",
        "BAD_REQUEST_JSON",
        "BAD_REQUEST_OWNER",
        "BAD_REQUEST_MODE",
        "BAD_REQUEST_FILE",
    }:
        return _with_request_id(
            AgentError("AI_AGENT_BAD_ARGUMENT", message, 400), request_id
        )
    if code in {
        "TARGET_DISABLED",
        "INCLUDE_MISSING",
        "STATE_DIR_ERROR",
        "PROTECTED_IPS_UNCONFIGURED",
    }:
        return _with_request_id(AgentError("AI_AGENT_TOOL_FAILED", message, 503), request_id)
    return _with_request_id(AgentError("AI_AGENT_TOOL_FAILED", message, 502), request_id)


async def submit_and_wait(
    *,
    action: str,
    target: str | None,
    ip: str | None,
    reason: str,
    actor_oid: str,
    state_dir: Path | None = None,
    timeout: float | None = None,
    poll_interval: float | None = None,
) -> dict[str, Any]:
    base = state_dir or STATE_DIR
    inbox_dir = base / "inbox"
    results_dir = base / "results"
    _require_real_dir(inbox_dir, "inbox")
    _require_real_dir(results_dir, "results")

    request_id = uuid4().hex
    payload: dict[str, Any] = {
        "request_id": request_id,
        "action": action,
        "actor_oid": actor_oid[:64],
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if target is not None:
        payload["target"] = target
    if ip is not None:
        payload["ip"] = ip
    if reason:
        payload["reason"] = reason

    await asyncio.to_thread(_write_inbox_atomic, inbox_dir, request_id, payload)

    wait_limit = DEFAULT_TIMEOUT_SECONDS if timeout is None else max(0.05, float(timeout))
    interval = POLL_INTERVAL_SECONDS if poll_interval is None else max(0.01, float(poll_interval))
    result_path = results_dir / f"{request_id}.json"
    deadline = time.monotonic() + wait_limit

    while True:
        if result_path.exists():
            data = await asyncio.to_thread(_read_result_file, result_path, request_id)
            if data.get("status") != "ok":
                raise _translate_helper_failure(data, request_id)
            return data
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _with_request_id(
                AgentError(
                    "AI_AGENT_TOOL_TIMEOUT",
                    (
                        "timed out waiting for nginx-ip-ban helper result; the request may "
                        "still execute later, so current state is unknown - check "
                        f"nginx_ip_ban_list before retrying (request_id={request_id})"
                    ),
                    504,
                ),
                request_id,
            )
        await asyncio.sleep(min(interval, remaining))


_OUTCOME_UNKNOWN_CODES = frozenset({"AI_AGENT_TOOL_TIMEOUT", "AI_AGENT_RESULT_UNVERIFIED"})


def _outcome_for_error(exc: AgentError) -> str:
    return "unknown" if exc.code in _OUTCOME_UNKNOWN_CODES else "failed"


async def _audit(
    user: dict,
    *,
    action: str,
    target: str | None,
    ip: str | None,
    reason: str,
    outcome: str,
    detail: str = "",
    request_id: str | None = None,
) -> None:
    parts = [
        f"action={action}",
        f"target={_sanitize_audit_text(target, limit=40) or 'auto'}",
        f"outcome={outcome}",
    ]
    if request_id:
        parts.append(f"request_id={_sanitize_audit_text(request_id, limit=64)}")
    if ip:
        parts.append(f"ip={_sanitize_audit_text(ip, limit=MAX_IP_CHARS)}")
    if reason:
        parts.append(f"reason={_sanitize_audit_text(reason, limit=MAX_REASON_CHARS)}")
    if detail:
        parts.append(_sanitize_audit_text(detail, limit=220))
    level = "info" if action == "list" else "warning"
    try:
        await audit_system_op(
            str(user.get("id") or ""),
            action=f"nginx_ip_ban_{action}",
            detail=" ".join(parts)[:500],
            log_type=log_events.NGINX_IP_BAN,
            level=level,
        )
    except Exception:  # noqa: BLE001 - 审计是独立辅助路径，写失败不改变工具结论
        logger.warning("nginx_ip_ban audit write failed", exc_info=True)


async def audit_rejected_arguments(
    user: dict,
    *,
    action: str,
    target: object,
    ip: object,
    reason: object,
    exc: AgentError,
) -> None:
    """参数校验失败也留应用审计（供 tools 层 prepare 阶段调用）。"""
    code = _sanitize_audit_text(getattr(exc, "code", None) or "AI_AGENT_BAD_ARGUMENT", limit=64)
    message = _sanitize_audit_text(getattr(exc, "message", None) or str(exc), limit=220)
    await _audit(
        user,
        action=action,
        target=_sanitize_audit_text(target, limit=40) or None,
        ip=_sanitize_audit_text(ip, limit=MAX_IP_CHARS) or None,
        reason=_sanitize_audit_text(reason, limit=MAX_REASON_CHARS) or None,
        outcome="failed",
        detail=f"rejected={code}: {message}",
    )


async def list_bans(
    user: dict,
    *,
    target: str | None = None,
    state_dir: Path | None = None,
    timeout: float | None = None,
    poll_interval: float | None = None,
) -> dict[str, Any]:
    try:
        clean_target = normalize_target(target, allow_none=True)
    except AgentError as exc:
        await audit_rejected_arguments(
            user, action="list", target=target, ip=None, reason=None, exc=exc
        )
        raise

    try:
        result = await submit_and_wait(
            action="list",
            target=clean_target,
            ip=None,
            reason="",
            actor_oid=str(user.get("id") or ""),
            state_dir=state_dir,
            timeout=timeout,
            poll_interval=poll_interval,
        )
    except AgentError as exc:
        await _audit(
            user,
            action="list",
            target=clean_target,
            ip=None,
            reason="",
            outcome=_outcome_for_error(exc),
            detail=f"error={exc.code}:{exc.message[:160]}",
            request_id=getattr(exc, "request_id", None),
        )
        raise

    resolved_target = str(result.get("target") or clean_target or "")
    if resolved_target not in ALLOWED_TARGETS:
        exc = AgentError(
            "AI_AGENT_TOOL_FAILED",
            (
                f"host nginx target {resolved_target!r} is not enabled for Agent use; "
                "this Agent only supports the local 'normal' target"
            ),
            503,
        )
        _with_request_id(exc, str(result.get("request_id") or ""))
        await _audit(
            user,
            action="list",
            target=resolved_target,
            ip=None,
            reason="",
            outcome="failed",
            detail=f"error={exc.code}:{exc.message[:160]}",
            request_id=getattr(exc, "request_id", None),
        )
        raise exc

    entries = list(result.get("entries") or [])
    available_targets = [
        name
        for name in (result.get("available_targets") or [])
        if isinstance(name, str) and name in ALLOWED_TARGETS
    ]
    await _audit(
        user,
        action="list",
        target=resolved_target,
        ip=None,
        reason="",
        outcome="ok",
        detail=f"count={len(entries)}",
    )
    return {
        "kind": "nginx_ip_ban_list",
        "target": resolved_target,
        "available_targets": available_targets,
        "entries": entries,
        "count": int(result.get("count", len(entries))),
        "include_configured": bool(result.get("include_configured", True)),
    }


async def check_ban(
    user: dict,
    *,
    ip: str,
    target: str = DEFAULT_TARGET,
    state_dir: Path | None = None,
    timeout: float | None = None,
    poll_interval: float | None = None,
) -> dict[str, Any]:
    """查询单个 IP 当前是否在封禁列表中（只做单 IP 语法规范化）。"""
    try:
        clean_target = normalize_target(target, allow_none=False) or DEFAULT_TARGET
        clean_ip = normalize_single_ip(ip)
    except AgentError as exc:
        await audit_rejected_arguments(
            user, action="check", target=target, ip=ip, reason=None, exc=exc
        )
        raise
    data = await list_bans(
        user,
        target=clean_target,
        state_dir=state_dir,
        timeout=timeout,
        poll_interval=poll_interval,
    )
    entry = next(
        (
            row
            for row in data.get("entries") or []
            if str((row or {}).get("ip") or "") == clean_ip
        ),
        None,
    )
    return {
        "kind": "nginx_ip_ban_check",
        "target": data.get("target", clean_target),
        "ip": clean_ip,
        "banned": entry is not None,
        "entry": entry,
        "count": int(data.get("count", 0)),
        "available_targets": data.get("available_targets", []),
        "include_configured": bool(data.get("include_configured", True)),
    }


async def add_ban(
    user: dict,
    *,
    ip: str,
    target: str = DEFAULT_TARGET,
    reason: str = "",
    state_dir: Path | None = None,
    timeout: float | None = None,
    poll_interval: float | None = None,
) -> dict[str, Any]:
    clean_target: str = DEFAULT_TARGET
    clean_ip = ""
    clean_reason = ""
    try:
        clean_target = normalize_target(target, allow_none=False) or DEFAULT_TARGET
        clean_ip = validate_ban_ip(ip)
        clean_reason = validate_reason(reason)
    except AgentError as exc:
        await audit_rejected_arguments(
            user, action="add", target=target, ip=ip, reason=reason, exc=exc
        )
        raise

    try:
        result = await submit_and_wait(
            action="add",
            target=clean_target,
            ip=clean_ip,
            reason=clean_reason,
            actor_oid=str(user.get("id") or ""),
            state_dir=state_dir,
            timeout=timeout,
            poll_interval=poll_interval,
        )
    except AgentError as exc:
        await _audit(
            user,
            action="add",
            target=clean_target,
            ip=clean_ip,
            reason=clean_reason,
            outcome=_outcome_for_error(exc),
            detail=f"error={exc.code}:{exc.message[:160]}",
            request_id=getattr(exc, "request_id", None),
        )
        raise

    changed = bool(result.get("changed"))
    already_banned = bool(result.get("already_banned"))
    await _audit(
        user,
        action="add",
        target=clean_target,
        ip=clean_ip,
        reason=clean_reason,
        outcome="ok",
        detail=f"changed={changed} already_banned={already_banned} count={result.get('count', 0)}",
        request_id=str(result.get("request_id") or "") or None,
    )
    return {
        "kind": "nginx_ip_ban_add",
        "target": clean_target,
        "ip": clean_ip,
        "changed": changed,
        "already_banned": already_banned,
        "count": int(result.get("count", 0)),
    }


async def auto_ban_scanner_ip(
    *,
    ip: str,
    reason: str = "",
    state_dir: Path | None = None,
    timeout: float | None = None,
    poll_interval: float | None = None,
) -> dict[str, Any]:
    """扫描/诱饵命中的自动封禁入口（没有登录管理员操作者）。

    与 :func:`add_ban` 共用 inbox 队列与 helper 校验；区别只在审计操作者记成
    ``system:scanner-guard``。回环地址直接跳过，``validate_ban_ip`` 再兜底拒绝
    私网/保留/非公网地址。helper 未安装或不可用时抛出的 ``AgentError`` 由调用方
    （后台任务）吞掉并写进程日志，不影响请求响应。
    """
    if isinstance(ip, str):
        cleaned = ip.strip()
        try:
            if ipaddress.ip_address(cleaned).is_loopback:
                return {
                    "kind": "nginx_ip_ban_auto",
                    "ip": cleaned,
                    "changed": False,
                    "already_banned": False,
                    "skipped": "loopback",
                }
        except ValueError:
            pass

    clean_ip = validate_ban_ip(ip)
    clean_reason = validate_reason(reason) or "scanner/honeypot access"
    system_actor = {"id": "system:scanner-guard"}
    try:
        result = await submit_and_wait(
            action="add",
            target=DEFAULT_TARGET,
            ip=clean_ip,
            reason=clean_reason,
            actor_oid="system:scanner-guard",
            state_dir=state_dir,
            timeout=timeout,
            poll_interval=poll_interval,
        )
    except AgentError as exc:
        await _audit(
            system_actor,
            action="auto_ban",
            target=DEFAULT_TARGET,
            ip=clean_ip,
            reason=clean_reason,
            outcome=_outcome_for_error(exc),
            detail=f"error={exc.code}:{exc.message[:160]}",
            request_id=getattr(exc, "request_id", None),
        )
        raise

    changed = bool(result.get("changed"))
    already_banned = bool(result.get("already_banned"))
    await _audit(
        system_actor,
        action="auto_ban",
        target=DEFAULT_TARGET,
        ip=clean_ip,
        reason=clean_reason,
        outcome="ok",
        detail=f"changed={changed} already_banned={already_banned} count={result.get('count', 0)}",
        request_id=str(result.get("request_id") or "") or None,
    )
    return {
        "kind": "nginx_ip_ban_auto",
        "target": DEFAULT_TARGET,
        "ip": clean_ip,
        "changed": changed,
        "already_banned": already_banned,
        "count": int(result.get("count", 0)),
    }


async def remove_ban(
    user: dict,
    *,
    ip: str,
    target: str = DEFAULT_TARGET,
    reason: str = "",
    state_dir: Path | None = None,
    timeout: float | None = None,
    poll_interval: float | None = None,
) -> dict[str, Any]:
    clean_target: str = DEFAULT_TARGET
    clean_ip = ""
    clean_reason = ""
    try:
        # 解封只做单 IP 语法规范化：不套公网/保护名单判定，保证事后新增的
        # protected_ips 仍能解封（否则保护名单会变成「永久封禁」）。
        clean_target = normalize_target(target, allow_none=False) or DEFAULT_TARGET
        clean_ip = normalize_single_ip(ip)
        clean_reason = validate_reason(reason)
    except AgentError as exc:
        await audit_rejected_arguments(
            user, action="remove", target=target, ip=ip, reason=reason, exc=exc
        )
        raise

    try:
        result = await submit_and_wait(
            action="remove",
            target=clean_target,
            ip=clean_ip,
            reason=clean_reason,
            actor_oid=str(user.get("id") or ""),
            state_dir=state_dir,
            timeout=timeout,
            poll_interval=poll_interval,
        )
    except AgentError as exc:
        await _audit(
            user,
            action="remove",
            target=clean_target,
            ip=clean_ip,
            reason=clean_reason,
            outcome=_outcome_for_error(exc),
            detail=f"error={exc.code}:{exc.message[:160]}",
            request_id=getattr(exc, "request_id", None),
        )
        raise

    changed = bool(result.get("changed"))
    not_found = bool(result.get("not_found"))
    await _audit(
        user,
        action="remove",
        target=clean_target,
        ip=clean_ip,
        reason=clean_reason,
        outcome="ok",
        detail=f"changed={changed} not_found={not_found} count={result.get('count', 0)}",
        request_id=str(result.get("request_id") or "") or None,
    )
    return {
        "kind": "nginx_ip_ban_remove",
        "target": clean_target,
        "ip": clean_ip,
        "changed": changed,
        "not_found": not_found,
        "count": int(result.get("count", 0)),
    }


__all__ = [
    "ALLOWED_TARGETS",
    "DEFAULT_TARGET",
    "DEFAULT_TIMEOUT_SECONDS",
    "MAX_BATCH_IPS",
    "POLL_INTERVAL_SECONDS",
    "RESULT_OWNER_UIDS",
    "STATE_DIR",
    "add_ban",
    "audit_rejected_arguments",
    "auto_ban_scanner_ip",
    "check_ban",
    "list_bans",
    "normalize_ip_list",
    "normalize_single_ip",
    "normalize_target",
    "remove_ban",
    "submit_and_wait",
    "validate_ban_ip",
    "validate_ban_ips",
    "validate_reason",
]

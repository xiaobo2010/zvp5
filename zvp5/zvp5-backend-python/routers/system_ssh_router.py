"""Web SSH 终端端点。

``POST /session`` 先过「严格 admin + 双人 TOTP」，发一张一次性 ticket；
``WS /ws`` 用 ticket 建终端。浏览器发起 WebSocket 握手时带不了
``Authorization`` 头，所以 WS 侧只认 ticket —— ticket 的发放已经过完整 HTTP
鉴权，且 120 秒内单次有效。

``GET /targets`` 只列出服务端配置的命名目标（id/label/display）；连接参数
（host/port/user/密钥路径）永远不出现在响应里。``POST /session`` 的 ``target``
只是一个 id，未配置的 id 一律 400 ``SSH_UNKNOWN_TARGET``。

``POST /suggest`` 只让 AI 起草一条命令文本（生成 ≠ 执行）：它不发 ticket、不开
连接、不执行任何东西，执行仍然只发生在 ``/ws`` 里，由人粘贴并亲自回车。

连接目标固定来自服务端配置（``services/ssh_bridge.py``），本文件不接受客户端
指定 host/port/user。
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import time
from uuid import uuid4

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    WebSocket,
    WebSocketDisconnect,
)
from pydantic import BaseModel, Field

from db import backends
from services import credential_guard, ssh_bridge, ssh_danger
from services.ai import routing as ai_routing
from services.ai import textgen
from services.ai import thinking as ai_thinking
from services.ssh_command_log import CommandLineBuffer, SessionTranscript
from typings.log import ZVMSLog
from util import env as env_config
from util.dual_auth import (
    DualAuthError,
    audit_system_op,
    require_dual_auth,
    resolve_names,
)
from util.ban import ban_is_active, raise_banned
from util.group import get_user_permissions
from util.object_id import get_current_user

router = APIRouter()

logger = logging.getLogger(__name__)

# 终端尺寸上限：只防明显异常的数值把 PTY 撑坏，正常 xterm 在几百以内。
MAX_TERM_DIMENSION = 1000

# 一次粘贴 N 行会派生 N 个审计写任务；限制并发只是为了避免占满连接池，
# 超出上限的命令排队，不丢弃。
AUDIT_CONCURRENCY_DEFAULT = 8


def audit_concurrency() -> int:
    raw = env_config.getenv("ZVP5_SSH_AUDIT_CONCURRENCY")
    try:
        value = int(str(raw))
    except (TypeError, ValueError):
        return AUDIT_CONCURRENCY_DEFAULT
    return value if value > 0 else AUDIT_CONCURRENCY_DEFAULT


_audit_semaphore = asyncio.Semaphore(audit_concurrency())


class SessionRequest(BaseModel):
    # 长度/字符集留给守卫判：它要区分「格式非法 422」与「码不对 403」，
    # 在这里用 Field 提前拦截会把两种错误混成同一条 Pydantic 报错。
    totp_code: str
    # 只接受目标 id，连接参数仍由服务端配置决定；未知 id 在端点里判 400。
    target: str | None = None


async def _require_system_admin(user: dict) -> dict:
    """严格 admin + 即时查库复核（与 ``routers/system_router.py`` 同一条校验规则）。"""
    if "admin" not in (user.get("per") or []):
        raise HTTPException(status_code=403, detail="权限不足")

    me = await backends.get_users_repo().get_by_oid(user["id"])
    if me is None:
        raise HTTPException(status_code=403, detail="权限不足")
    # 到期封禁会保留 banned=1，只有 ban_is_active 才能反映「此刻是否可放行」。
    if ban_is_active(me):
        raise_banned(me)
    if "admin" not in (await get_user_permissions(me)):
        raise HTTPException(status_code=403, detail="权限不足")

    return me


@router.get("/targets")
async def list_ssh_targets(user=Depends(get_current_user)):
    """列出可选目标：只回 id/label/display，密钥路径与 known_hosts 永不出圈。"""
    await _require_system_admin(user)
    targets = ssh_bridge.load_targets()
    default = ssh_bridge.load_target()
    return {
        "status": "ok",
        "code": 200,
        "data": {
            "targets": [
                {"id": t.id, "label": t.label, "display": t.display} for t in targets
            ],
            "default": default.id,
        },
    }


@router.post("/session")
async def create_ssh_session(
    payload: SessionRequest,
    user=Depends(get_current_user),
):
    """校验双人码后发放 ticket；ticket 只能消费一次。"""
    me = await _require_system_admin(user)
    operator_oid = str(me.get("_id") or user["id"])
    if await ssh_danger.is_blocked(operator_oid):
        names = await resolve_names([operator_oid])
        await _write_danger_log(
            operator_oid,
            names.get(operator_oid, ""),
            ssh_danger.BLOCKED_LOG_TYPE,
            {
                "operator": operator_oid,
                "operator_name": names.get(operator_oid, ""),
                "reason": "blocked_access",
                "target": "session",
            },
        )
        raise HTTPException(
            status_code=403, detail=ssh_danger.BLOCKED_ERROR_CODE
        )

    # 先解析目标再验码：未知 id 不是「批准过的动作」，没必要消耗一次动态码。
    target_id = (payload.target or "").strip()
    if target_id:
        target = ssh_bridge.get_target(target_id)
        if target is None:
            raise HTTPException(status_code=400, detail="SSH_UNKNOWN_TARGET")
    else:
        # 兼容老前端：不传 target 就是默认目标。
        target = ssh_bridge.load_target()

    try:
        approver_oid = await require_dual_auth(me, payload.totp_code, action="web_ssh")
    except DualAuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    ticket, expires_in = ssh_bridge.issue_ticket(
        operator_oid, approver_oid, target_id=target.id
    )
    return {
        "status": "ok",
        "code": 200,
        "data": {
            "ticket": ticket,
            "expires_in": expires_in,
            "target": {"id": target.id, "label": target.label},
        },
    }


class SuggestRequest(BaseModel):
    """AI 起草命令的入参。

    这里**没有** host/port/user/command 字段：能生成什么只由意图文本决定，落点
    永远由服务端配置决定。``intent`` 与 ``context`` 的长度上限是「别把网关当
    长文入口」的硬边界，不是安全边界（真正的安全边界在 system prompt 与人工审阅）。

    ``thinking`` 是平台档位（``low`` / ``medium`` / ``high``，空 = 上游默认）：档位
    合法性在端点里判（400 中文），不用 pydantic 枚举——那会变成 422。
    """

    intent: str = Field(min_length=1, max_length=1000)
    context: str | None = Field(default=None, max_length=2000)
    model: str | None = Field(default=None, max_length=64)
    thinking: str | None = Field(default=None, max_length=16)


def _clean_thinking(value: object) -> str | None:
    """思考强度归一：``low`` / ``medium`` / ``high``，空串/None → ``None``。

    与会话/场景面同一份档位常量（:data:`services.ai.thinking.LEVELS`），未知值 400：
    静默退默认会让管理员以为「这次用了 high」。
    """
    text = str(value or "").strip().lower()
    if not text:
        return None
    if text not in ai_thinking.LEVELS:
        raise HTTPException(
            status_code=400, detail="思考强度只能是 low、medium、high，或留空"
        )
    return text


#: 审计里只留命令的头部：足够复盘「生成的是不是危险命令」，又不至于把整条命令
#: （可能带密码）复制到第二张表里。
SUGGEST_HEAD_CHARS = 200


def _command_head(command: str) -> str:
    """脱敏后的命令头部（``redact`` 见 ``services.agent.ops_tools``）。

    截断放在脱敏之前：``redact`` 对超过 200 字符的字符串直接换成 ``<len N>``，
    先截再抹才能保住「前 200 字符」这个可读的复核窗口。
    """
    # 局部导入：路由模块加载时不必拉起整张 agent 工具注册表。
    from services.agent.ops_tools import redact

    return str(redact(command[:SUGGEST_HEAD_CHARS]))


async def _write_suggest_audit(
    operator_oid: str,
    intent_len: int,
    model: str,
    command: str,
    *,
    operator_name: str = "",
) -> None:
    """落一条「AI 生成过一次命令建议」。

    与 ``system_ssh_command``（真的被执行过的命令）分开存：生成不等于执行，混在
    一起会让「谁执行过什么」失真。写失败只打印——审计是独立辅助路径。
    """
    try:
        await ZVMSLog(
            url="system:web_ssh",
            user=operator_oid,
            data=json.dumps(
                {
                    "intent_len": intent_len,
                    "model": model,
                    "command_head": _command_head(command),
                    "operator": operator_oid,
                    "operator_name": operator_name,
                },
                ensure_ascii=False,
            ),
            type="system_ssh_suggest",
            level="info",
        ).insert_log()
    except Exception as exc:  # noqa: BLE001 - 审计失败不改变本请求结论
        logger.error("web ssh suggest audit failed: %s", type(exc).__name__)


async def _write_danger_log(
    operator_oid: str,
    operator_name: str,
    log_type: str,
    payload: dict,
) -> None:
    """写一条高优先级 SSH 安全日志（warning 级别，保留期受保护）。"""
    try:
        await ZVMSLog(
            url="system:web_ssh",
            user=operator_oid,
            data=json.dumps(
                {
                    **payload,
                    "operator": operator_oid,
                    "operator_name": operator_name,
                },
                ensure_ascii=False,
            ),
            type=log_type,
            level="warning",
        ).insert_log()
    except Exception as exc:  # noqa: BLE001 - 审计失败不改变本请求结论
        logger.error("web ssh danger log failed: %s", type(exc).__name__)


async def _refuse_danger_suggest(
    operator_oid: str,
    intent: str,
    command: str | None,
    match: ssh_danger.DangerMatch,
) -> None:
    """拒绝一次危险 SSH Suggest 请求，累计 24 小时三次时同时记录终端禁令。"""
    prior = await ssh_danger.recent_refusal_count(operator_oid)
    strikes = prior + 1
    blocked = strikes >= ssh_danger.MAX_STRIKES
    names = await resolve_names([operator_oid])
    name = names.get(operator_oid, "")
    payload = {
        "reason": match.category,
        "pattern": match.pattern,
        "intent_head": _command_head(intent),
        "strikes": strikes,
        "blocked": blocked,
    }
    if command:
        payload["command_head"] = _command_head(command)
    await _write_danger_log(
        operator_oid, name, ssh_danger.REFUSAL_LOG_TYPE, payload
    )
    if blocked:
        await _write_danger_log(
            operator_oid,
            name,
            ssh_danger.BLOCKED_LOG_TYPE,
            {
                **payload,
                "reason": "threshold_reached",
                "detail": "24 小时内累计 3 次危险 SSH 请求，已禁止 SSH 终端",
            },
        )


@router.post("/suggest")
async def suggest_ssh_command(
    payload: SuggestRequest,
    user=Depends(get_current_user),
):
    """让 AI 起草一条 SSH 命令，**只返回文本**。

    本端点不建立 SSH 连接、不执行命令、不发 ticket：执行只发生在已过双人 TOTP
    的终端（``/ws``）里，由人把命令插进去并亲自按回车。也因此这里不要 TOTP——
    没有可被批准的动作；但频控与月额度照旧，避免它变成免费的上游用量入口。
    """
    me = await _require_system_admin(user)
    operator_oid = str(me.get("_id") or user["id"])
    thinking = _clean_thinking(payload.thinking)
    # 额度默认值按「有效权限」算（admin 的 chat 额度比学生高），而 ``me`` 是库文档、
    # 不含 ``per``；认证态里的 ``per`` 已经过 ``_require_system_admin`` 复核，直
    # 接用，缺了再查一次权限表。
    actor = {
        **me,
        "per": list(user.get("per") or await get_user_permissions(me)),
    }

    danger = ssh_danger.classify_text(payload.intent)
    if danger is not None:
        await _refuse_danger_suggest(
            operator_oid, payload.intent, None, danger
        )
        raise HTTPException(
            status_code=403, detail=ssh_danger.DANGEROUS_ERROR_CODE
        )

    try:
        data = await textgen.suggest_ssh_command(
            actor,
            intent=payload.intent,
            context=payload.context,
            model=payload.model,
            thinking=thinking,
        )
    except ai_routing.RouteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.code) from None

    danger = ssh_danger.classify_text(data["command"])
    if danger is not None:
        await _refuse_danger_suggest(
            operator_oid, payload.intent, data["command"], danger
        )
        raise HTTPException(
            status_code=403, detail=ssh_danger.DANGEROUS_ERROR_CODE
        )

    await _write_suggest_audit(
        operator_oid,
        len(payload.intent),
        data["model"],
        data["command"],
        operator_name=str(me.get("name") or ""),
    )
    return {"status": "ok", "code": 200, "data": data}


async def _send(websocket: WebSocket, payload: dict) -> None:
    await websocket.send_json(payload)


async def _send_quietly(websocket: WebSocket, payload: dict) -> None:
    try:
        await websocket.send_json(payload)
    except (RuntimeError, WebSocketDisconnect):
        pass


async def _close(websocket: WebSocket, code: int, reason: str = "") -> None:
    try:
        await websocket.close(code=code, reason=reason)
    except (RuntimeError, WebSocketDisconnect):
        # 客户端可能已经先断了：关闭码送不到，但清理仍要继续。
        pass


def _valid_size(value) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and 1 <= value <= MAX_TERM_DIMENSION
    )


_OUTPUT_SCAN_WINDOW_CHARS = 1024
_OUTPUT_REDACTED_PLACEHOLDER = "\n[回显已拦截：检测到受保护内容]\n"


async def _pump_output(
    websocket: WebSocket,
    session: ssh_bridge.SshSession,
    transcript: SessionTranscript | None = None,
    transcript_lock: asyncio.Lock | None = None,
    *,
    operator_oid: str = "",
    operator_name: str = "",
    session_id: str = "",
    guard_state: dict | None = None,
) -> None:
    """SSH → WS：分片下发，进程退出时补一个 exit 帧再收尾。

    输出侧兜底：命令分类可能被交互式读取/历史命令绕过，这里对回显再做一次
    高置信扫描；命中后不再下发原文，并持续抑制到下一次安全命令开始。
    """
    state = (
        guard_state
        if guard_state is not None
        else {"tainted": False, "leak_logged": False, "tail": ""}
    )
    try:
        while True:
            chunk = await session.read_output()
            if chunk is None:
                code = await session.wait_exit()
                await _send(websocket, {"type": "exit", "code": code})
                await _close(websocket, 1000, "process exited")
                return
            if chunk:
                window = str(state.get("tail") or "") + chunk
                state["tail"] = window[-_OUTPUT_SCAN_WINDOW_CHARS:]
                hit = (
                    None
                    if state.get("tainted")
                    else ssh_danger.scan_credential_output(window)
                )
                if hit is not None:
                    state["tainted"] = True
                if state.get("tainted"):
                    if hit is not None and not state.get("leak_logged"):
                        state["leak_logged"] = True
                        if transcript is not None:
                            if transcript_lock is not None:
                                async with transcript_lock:
                                    transcript.append_output(
                                        _OUTPUT_REDACTED_PLACEHOLDER
                                    )
                            else:
                                transcript.append_output(
                                    _OUTPUT_REDACTED_PLACEHOLDER
                                )
                        _, blocked = (
                            await credential_guard.record_credential_refusal(
                                operator_oid,
                                operator_name,
                                source="web_ssh_output",
                                stage="output",
                                pattern=hit,
                                session_id=session_id,
                            )
                        )
                        await _send_quietly(
                            websocket,
                            {
                                "type": "error",
                                "code": credential_guard.CREDENTIAL_BLOCKED_ERROR_CODE,
                                "detail": "检测到受保护内容，回显已阻止并记录审计",
                            },
                        )
                        await _send_quietly(
                            websocket,
                            {
                                "type": "output",
                                "data": (
                                    "\r\n\x1b[31m[已拦截] 检测到受保护内容，"
                                    "回显已阻止并记录审计\x1b[0m\r\n"
                                ),
                            },
                        )
                        if blocked:
                            await _send_quietly(
                                websocket,
                                {
                                    "type": "error",
                                    "code": credential_guard.CREDENTIAL_BLOCKED_ERROR_CODE,
                                    "detail": "SSH 终端已禁用：24 小时内累计 3 次危险操作请求",
                                },
                            )
                            await _close(
                                websocket, ssh_bridge.WS_CLOSE_BLOCKED, "SSH 终端已禁用"
                            )
                            return
                    continue
                if transcript is not None:
                    if transcript_lock is not None:
                        async with transcript_lock:
                            transcript.append_output(chunk)
                    else:
                        transcript.append_output(chunk)
                # 分片本身由 bridge 限到 32KB；这里不再攒包，终端要的是低延迟。
                await _send(websocket, {"type": "output", "data": chunk})
    except (RuntimeError, WebSocketDisconnect):
        return
    except Exception as exc:  # noqa: BLE001 - 泵异常必须转成明确 error 帧
        logger.error("web ssh output pump failed: %s", type(exc).__name__)
        await _send_quietly(websocket, {"type": "error", "detail": "终端连接已断开"})
        await _close(websocket, ssh_bridge.WS_CLOSE_FAILURE, "终端连接已断开")


LOG_DATA_MAX_BYTES = 1900


def _command_log_payloads(
    command: str,
    operator_oid: str,
    operator_name: str,
    output: str,
    output_truncated: bool,
    session_id: str,
) -> list[dict]:
    """把一条命令及其回显拆成每行都能落在 ``APP_LOGS.DATA`` 单行内的 JSON 负载。"""
    base: dict = {
        "command": command,
        "operator": operator_oid,
        "operator_name": operator_name,
    }
    if session_id:
        base["session_id"] = session_id
    if not output:
        return [{**base, "output": "", "output_truncated": bool(output_truncated)}]

    def _fits(value: str) -> bool:
        candidate = {
            **base,
            "output": value,
            "output_truncated": bool(output_truncated),
            "output_chunk": 999,
            "output_chunks": 999,
        }
        return (
            len(json.dumps(candidate, ensure_ascii=False).encode("utf-8"))
            <= LOG_DATA_MAX_BYTES
        )

    chunks: list[str] = []
    position = 0
    total = len(output)
    while position < total:
        low, high = 1, total - position
        best = 0
        while low <= high:
            mid = (low + high) // 2
            if _fits(output[position : position + mid]):
                best = mid
                low = mid + 1
            else:
                high = mid - 1
        if best == 0:
            best = 1
        chunks.append(output[position : position + best])
        position += best
    count = len(chunks)
    return [
        {
            **base,
            "output": value,
            "output_truncated": bool(output_truncated),
            "output_chunk": index,
            "output_chunks": count,
        }
        for index, value in enumerate(chunks, start=1)
    ]


async def _write_command_audit(
    operator_oid: str,
    operator_name: str,
    command: str,
    *,
    output: str = "",
    output_truncated: bool = False,
    session_id: str = "",
) -> None:
    """落一条「执行过的命令」及其全部回显。

    命令原文会进库，可能包含用户在终端里敲的密码等敏感值：这是运维审计的
    既定要求（目标机侧的 shell 历史同样保存明文），这里**不做脱敏**，否则
    ``mysql -p***`` 这种记录既不能复核也不能重现。回显同样保留，但按
    ``APP_LOGS.DATA`` 的列宽拆成多条自洽 JSON 行；写失败只打印，绝不影响
    会话本身——审计是独立辅助路径，不能成为终端的单点故障。
    """
    try:
        async with _audit_semaphore:
            for payload in _command_log_payloads(
                command,
                operator_oid,
                operator_name,
                output,
                output_truncated,
                session_id,
            ):
                await ZVMSLog(
                    url="system:web_ssh",
                    user=operator_oid,
                    data=json.dumps(payload, ensure_ascii=False),
                    type="system_ssh_command",
                    level="info",
                ).insert_log()
    except Exception as exc:  # noqa: BLE001 - 审计失败不改变会话结论
        logger.error("web ssh command audit failed: %s", type(exc).__name__)


def _spawn_command_audit(
    pending: set[asyncio.Task],
    operator_oid: str,
    operator_name: str,
    command: str,
    *,
    output: str = "",
    output_truncated: bool = False,
    session_id: str = "",
) -> None:
    """异步写审计。

    不能 ``await``：一次粘贴几十行会把写库延迟叠加到终端输入上，交互感立刻
    崩溃。任务放进 ``pending`` 集合防止被 GC 回收（``asyncio`` 只持弱引用），
    会话结束时由调用方 ``gather`` 收尾，保证「断开前敲的命令」不会丢。
    """
    task = asyncio.create_task(
        _write_command_audit(
            operator_oid,
            operator_name,
            command,
            output=output,
            output_truncated=output_truncated,
            session_id=session_id,
        )
    )
    pending.add(task)
    task.add_done_callback(pending.discard)


async def _pump_input(
    websocket: WebSocket,
    session: ssh_bridge.SshSession,
    operator_oid: str = "",
    operator_name: str = "",
    pending: set[asyncio.Task] | None = None,
    transcript: SessionTranscript | None = None,
    transcript_lock: asyncio.Lock | None = None,
    session_id: str = "",
    guard_state: dict | None = None,
    session_opened_at: float = 0.0,
) -> str:
    """WS → SSH；返回关闭原因（只用于审计）。

    输入侧拦截：先用影子缓冲试跑本帧，得到「本帧将完成的命令行」；命中凭证
    规则时整帧不写入远端（危险命令不会到达 shell），必要时发 Ctrl-U 清掉远端
    已敲入的半行，记录审计并返回错误帧。
    """
    buffer = CommandLineBuffer()
    pending = pending if pending is not None else set()
    state = (
        guard_state
        if guard_state is not None
        else {"tainted": False, "leak_logged": False, "tail": ""}
    )
    last_block_check = 0.0
    while True:
        try:
            message = await asyncio.wait_for(
                websocket.receive_json(),
                timeout=ssh_bridge.IDLE_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            await _send_quietly(
                websocket, {"type": "error", "detail": "空闲超时，终端已关闭"}
            )
            await _close(websocket, ssh_bridge.WS_CLOSE_IDLE, "空闲超时")
            return "idle"
        except WebSocketDisconnect:
            return "client"
        except RuntimeError:
            # 读端已经先一步 close（例如 shell 退出）后，再 receive 会抛这个。
            return "client"
        except (ValueError, TypeError):
            await _send_quietly(
                websocket, {"type": "error", "detail": "消息不是合法的 JSON"}
            )
            continue

        if not isinstance(message, dict):
            await _send_quietly(
                websocket, {"type": "error", "detail": "消息必须是 JSON 对象"}
            )
            continue

        if operator_oid:
            if credential_guard.is_blocked_since(operator_oid, session_opened_at):
                await _send_quietly(
                    websocket,
                    {
                        "type": "error",
                        "code": credential_guard.CREDENTIAL_BLOCKED_ERROR_CODE,
                        "detail": "SSH 终端已禁用：24 小时内累计 3 次危险操作请求",
                    },
                )
                await _close(websocket, ssh_bridge.WS_CLOSE_BLOCKED, "SSH 终端已禁用")
                return "blocked"
            # DB 校验用轻量节流缓存，避免每键都查库。
            now = time.monotonic()
            if now - last_block_check >= 2.0:
                last_block_check = now
                try:
                    if await ssh_danger.is_blocked(operator_oid):
                        await _send_quietly(
                            websocket,
                            {
                                "type": "error",
                                "code": credential_guard.CREDENTIAL_BLOCKED_ERROR_CODE,
                                "detail": "SSH 终端已禁用：24 小时内累计 3 次危险操作请求",
                            },
                        )
                        await _close(
                            websocket, ssh_bridge.WS_CLOSE_BLOCKED, "SSH 终端已禁用"
                        )
                        return "blocked"
                except Exception:  # noqa: BLE001 - 查询失败不打断终端
                    pass

        kind = message.get("type")

        if kind == "input":
            data = message.get("data")
            if not isinstance(data, str):
                await _send_quietly(
                    websocket, {"type": "error", "detail": "input.data 必须是字符串"}
                )
                continue
            # 按字节算：前端可能一次粘贴多字节字符，按字符数算会放过 3 倍流量。
            if len(data.encode("utf-8")) > ssh_bridge.MAX_INPUT_BYTES:
                await _send_quietly(
                    websocket, {"type": "error", "detail": "输入过长（单条上限 8KB）"}
                )
                continue
            probe = copy.deepcopy(buffer)
            lines = probe.feed(data)
            if probe.unsupported:
                # 无法在服务端推断结果的编辑键：整帧拒发，避免影子缓冲与真实
                # shell 不一致导致绕过（不计入凭证三次禁令）。
                had_pending = bool(buffer.pending)
                if had_pending:
                    try:
                        await session.write("\x15")
                    except (OSError, RuntimeError):
                        await _send_quietly(
                            websocket, {"type": "error", "detail": "终端连接已断开"}
                        )
                        return "write_failed"
                buffer = CommandLineBuffer()
                await _send_quietly(
                    websocket,
                    {
                        "type": "output",
                        "data": (
                            "\r\n\x1b[31m[已拦截] 不支持 Tab 补全/历史命令/"
                            "光标编辑，请直接输入完整命令\x1b[0m\r\n"
                        ),
                    },
                )
                continue
            match = None
            blocked_command = ""
            for command in lines:
                match = ssh_danger.classify_terminal_command(command)
                if match is not None:
                    blocked_command = command
                    break
            if match is not None:
                had_pending = bool(buffer.pending)
                if had_pending:
                    try:
                        await session.write("\x15")
                    except (OSError, RuntimeError):
                        await _send_quietly(
                            websocket, {"type": "error", "detail": "终端连接已断开"}
                        )
                        return "write_failed"
                buffer = CommandLineBuffer()
                _, blocked = await credential_guard.record_credential_refusal(
                    operator_oid,
                    operator_name,
                    source="web_ssh_input",
                    stage="input",
                    pattern=match.pattern,
                    command_head=credential_guard.command_head(blocked_command),
                    session_id=session_id,
                )
                await _send_quietly(
                    websocket,
                    {
                        "type": "error",
                        "code": credential_guard.CREDENTIAL_BLOCKED_ERROR_CODE,
                        "detail": "命令涉及读取受保护资源或凭证，已拒绝执行并记录审计",
                    },
                )
                await _send_quietly(
                    websocket,
                    {
                        "type": "output",
                        "data": (
                            "\r\n\x1b[31m[已拦截] 命令涉及读取受保护资源或凭证，"
                            "已拒绝执行并记录审计\x1b[0m\r\n"
                        ),
                    },
                )
                if blocked:
                    await _send_quietly(
                        websocket,
                        {
                            "type": "error",
                            "code": credential_guard.CREDENTIAL_BLOCKED_ERROR_CODE,
                            "detail": "SSH 终端已禁用：24 小时内累计 3 次危险操作请求",
                        },
                    )
                    await _close(
                        websocket, ssh_bridge.WS_CLOSE_BLOCKED, "SSH 终端已禁用"
                    )
                    return "blocked"
                continue
            try:
                if transcript_lock is not None:
                    await transcript_lock.acquire()
                try:
                    if lines:
                        state["tainted"] = False
                        state["leak_logged"] = False
                        state["tail"] = ""
                    await session.write(data)
                    buffer = probe
                    # 只解析已经写成功的输入：写失败说明这行没到达远端，不该留成命令。
                    # 与输出泵共用一把锁，保证「命令登记」先于其后的回显到达。
                    for command in lines:
                        if operator_oid:
                            completed = (
                                transcript.start_command(command)
                                if transcript is not None
                                else None
                            )
                            if transcript is not None:
                                if completed is not None:
                                    cmd, out, truncated = completed
                                    _spawn_command_audit(
                                        pending,
                                        operator_oid,
                                        operator_name,
                                        cmd,
                                        output=out,
                                        output_truncated=truncated,
                                        session_id=session_id,
                                    )
                            else:
                                _spawn_command_audit(
                                    pending, operator_oid, operator_name, command
                                )
                finally:
                    if transcript_lock is not None:
                        transcript_lock.release()
            except (OSError, RuntimeError):
                await _send_quietly(
                    websocket, {"type": "error", "detail": "终端连接已断开"}
                )
                return "write_failed"
            continue

        if kind == "resize":
            cols = message.get("cols")
            rows = message.get("rows")
            if not (_valid_size(cols) and _valid_size(rows)):
                await _send_quietly(
                    websocket,
                    {"type": "error", "detail": "resize 参数非法（1-1000 的整数）"},
                )
                continue
            try:
                session.resize(cols, rows)
            except (OSError, RuntimeError):
                await _send_quietly(
                    websocket, {"type": "error", "detail": "终端连接已断开"}
                )
                return "resize_failed"
            continue

        if kind == "ping":
            await _send_quietly(websocket, {"type": "pong"})
            continue

        await _send_quietly(
            websocket, {"type": "error", "detail": "未知消息类型"}
        )


async def _drain_audit_tasks(tasks: set[asyncio.Task]) -> None:
    """等所有已排队的命令审计落库；外层取消也要把清理走完。"""
    pending = [task for task in tasks if not task.done()]
    if not pending:
        return
    gather = asyncio.gather(*pending, return_exceptions=True)
    while not gather.done():
        try:
            await asyncio.shield(gather)
        except asyncio.CancelledError:
            # 断开/取消瞬间不能丢最后几条审计：吞掉取消，继续等写完。
            continue
    try:
        gather.result()
    except Exception:  # noqa: BLE001 - return_exceptions 已兜底
        pass


@router.websocket("/ws")
async def open_terminal(websocket: WebSocket, ticket: str = Query(default="")):
    entry = ssh_bridge.consume_ticket(ticket)

    # 必须先完成握手再 close：握手阶段直接拒绝时浏览器拿不到 4401 这个自定义
    # 关闭码，前端只能看到「连接失败」，没法区分「重开一个 ticket」以外的处置。
    await websocket.accept()
    if entry is None:
        await _close(
            websocket, ssh_bridge.WS_CLOSE_UNAUTHORIZED, "ticket 无效或已过期"
        )
        return

    operator_oid = entry.operator_oid

    if await ssh_danger.is_blocked(operator_oid):
        names = await resolve_names([operator_oid])
        name = names.get(operator_oid, "")
        await _write_danger_log(
            operator_oid,
            name,
            ssh_danger.BLOCKED_LOG_TYPE,
            {
                "reason": "blocked_access",
                "target": "terminal",
            },
        )
        await _send_quietly(
            websocket,
            {"type": "error", "detail": "SSH 终端已被禁用：24 小时内 3 次危险操作请求"},
        )
        await _close(websocket, ssh_bridge.WS_CLOSE_BLOCKED, "SSH 终端已禁用")
        return

    # 目标由 ticket 决定：发 ticket 之后配置被改掉时宁可拒绝，也不静默连到别的
    # 机器——否则审计里的 target 会和实际落点不一致。空 target_id 是升级前/测试
    # 里手工造的 ticket，按默认目标处理，老语义不变。
    target_id = getattr(entry, "target_id", "") or ""
    target = (
        ssh_bridge.get_target(target_id) if target_id else ssh_bridge.load_target()
    )
    if target is None:
        logger.error("web ssh target unavailable: %s", target_id)
        await _send_quietly(
            websocket, {"type": "error", "detail": "终端目标不可用"}
        )
        await _close(websocket, ssh_bridge.WS_CLOSE_FAILURE, "终端目标不可用")
        await audit_system_op(
            operator_oid,
            action="web_ssh",
            detail=f"reject:target target={target_id}",
            log_type="system_ssh",
        )
        return

    registry = ssh_bridge.registry()
    if not registry.acquire(operator_oid):
        await _send_quietly(
            websocket, {"type": "error", "detail": "并发会话已达上限"}
        )
        await _close(websocket, ssh_bridge.WS_CLOSE_LIMIT, "并发会话已达上限")
        await audit_system_op(
            operator_oid,
            action="web_ssh",
            detail="reject:concurrency",
            log_type="system_ssh",
        )
        return

    session: ssh_bridge.SshSession | None = None
    output_task: asyncio.Task | None = None
    # 命令审计在后台跑：集合持有引用，finally 里统一收尾。
    audit_tasks: set[asyncio.Task] = set()
    session_id = uuid4().hex[:12]
    operator_name = ""
    transcript = SessionTranscript()
    transcript_lock = asyncio.Lock()
    guard_state = {"tainted": False, "leak_logged": False, "tail": ""}
    reason = "client"
    try:
        try:
            session = await ssh_bridge.SshSession.open(target=target)
        except Exception as exc:  # noqa: BLE001 - 连接失败只回笼统提示
            # 只记录异常类型：异常消息里可能带私钥路径或主机指纹。
            logger.error("web ssh connect failed: %s", type(exc).__name__)
            await _send_quietly(
                websocket, {"type": "error", "detail": "终端连接失败"}
            )
            await _close(websocket, ssh_bridge.WS_CLOSE_FAILURE, "终端连接失败")
            reason = "connect_failed"
            return

        # 姓名只查一次：之后每条命令审计复用，避免「每敲一行查一次库」。
        operator_name = (await resolve_names([operator_oid])).get(operator_oid, "")

        await audit_system_op(
            operator_oid,
            action="web_ssh",
            detail=f"open approver={entry.approver_oid} target={target.id}",
            log_type="system_ssh",
        )

        session_opened_at = time.monotonic()
        output_task = asyncio.create_task(
            _pump_output(
                websocket,
                session,
                transcript,
                transcript_lock,
                operator_oid=operator_oid,
                operator_name=operator_name,
                session_id=session_id,
                guard_state=guard_state,
            )
        )
        reason = await _pump_input(
            websocket,
            session,
            operator_oid,
            operator_name,
            audit_tasks,
            transcript,
            transcript_lock,
            session_id,
            guard_state=guard_state,
            session_opened_at=session_opened_at,
        )
    except WebSocketDisconnect:
        reason = "client"
    finally:
        try:
            # 先关闭 SSH 再取消队列泵：让阻塞在 read 上的协程尽快拿到 EOF 退出。
            if session is not None:
                session.close()
            if output_task is not None:
                output_task.cancel()
            # 先把当前命令封口并排进审计队列，再等待任何协程：外层被取消时
            # 也不会漏掉最后一条命令审计。
            completed = transcript.finish()
            if completed is not None and operator_oid:
                cmd, out, truncated = completed
                _spawn_command_audit(
                    audit_tasks,
                    operator_oid,
                    operator_name,
                    cmd,
                    output=out,
                    output_truncated=truncated,
                    session_id=session_id,
                )
            if output_task is not None:
                try:
                    await asyncio.gather(output_task, return_exceptions=True)
                except asyncio.CancelledError:
                    pass
            if audit_tasks:
                # 等命令审计落库：断开瞬间还在排队的几条不能丢。审计自身
                # 捕获所有异常，return_exceptions 只处理调度层的意外。
                await _drain_audit_tasks(audit_tasks)
        finally:
            registry.release(operator_oid)
            await audit_system_op(
                operator_oid,
                action="web_ssh",
                detail=f"close:{reason} target={target.id}",
                log_type="system_ssh",
            )

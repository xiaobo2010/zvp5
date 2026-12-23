"""上游会话 ID 的请求上下文（ContextVar）与派生规则。

OpenCode Go 的 ``/chat/completions`` 要求请求带稳定的 ``x-opencode-session``
（缺失时返回 ``400 MissingSessionID``）。会话 ID 由入口层决定：

* 持久会话（ZVAgent conversations / scenes）：用 ``conversation_oid``，同一会话
  的所有 run、压缩轮共享同一个 ID；
* 无状态 ``/v1/chat/completions``：优先透传调用方的 session 头，否则按用户 +
  模型 + 首条 user 正文稳定派生；
* 其他辅助调用（SSH 起草、安全认证、定时任务）：各自带稳定兜底，不与其他会话
  混用。

ContextVar 是异步任务局部的：并发 run 各自在自己的 task 里绑定，不会串会话；
``session_scope`` 退出时恢复上一层，嵌套调用（安全认证套在 chat 里）也安全。
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
from typing import Mapping

#: OpenCode Go 的会话头名（发往 OpenCode 官方 host 时由 providers 注入）。
OPENCODE_SESSION_HEADER = "x-opencode-session"
SESSION_ID_MAX_LEN = 128

_SESSION_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "zvp5_ai_session_id", default=None
)


def clean_session_id(value: object) -> str | None:
    """规范化会话 ID：去掉空白，拒绝控制字符与超长值；不合法返回 ``None``。"""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > SESSION_ID_MAX_LEN:
        return None
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in text):
        return None
    return text


def conversation_session(conversation_oid: object) -> str:
    """持久会话的稳定会话 ID：同一个 conversation 的所有 run 共用。"""
    raw = clean_session_id(str(conversation_oid or "")) or "unknown"
    return f"zvp5-{raw}"


def current_session() -> str | None:
    """当前异步上下文里的会话 ID（没有设置时返回 ``None``）。"""
    return _SESSION_ID.get()


@contextlib.contextmanager
def session_scope(session_id: object):
    """在上下文内绑定上游会话 ID；退出时恢复上一层值。"""
    token = _SESSION_ID.set(clean_session_id(session_id))
    try:
        yield
    finally:
        _SESSION_ID.reset(token)


def derive_session_id(payload: object, user_oid: object = "") -> str:
    """无状态接口的会话 ID 兜底：按用户 + 模型 + 首条 user 正文稳定哈希。

    同一段对话即使每轮都重新发完整 ``messages``，首条 user 不变，session 也不变；
    不同对话只要开场白不同就落到不同 session。
    """
    owner = str(user_oid or "")
    model = ""
    first_user = ""
    if isinstance(payload, Mapping):
        raw_model = payload.get("model")
        if isinstance(raw_model, str):
            model = raw_model
        messages = payload.get("messages")
        if isinstance(messages, list):
            for message in messages:
                if not isinstance(message, Mapping):
                    continue
                if message.get("role") != "user":
                    continue
                content = message.get("content")
                if isinstance(content, str):
                    first_user = content
                elif isinstance(content, list):
                    parts: list[str] = []
                    for part in content:
                        if isinstance(part, str):
                            parts.append(part)
                        elif isinstance(part, Mapping) and isinstance(part.get("text"), str):
                            parts.append(str(part["text"]))
                    first_user = "\n".join(parts)
                break
    canonical = json.dumps(
        [owner, model, first_user],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
    return f"zvp5-{digest}"

"""运维工具的权限校验：只确认操作者当前仍然有效，不再要求管理员角色。

2026-12 产品决定：ZVAgent 工具权限全量放开，所有能被 AI 面放行的账号都可以调用
任意已注册工具；写操作直接执行，不再走提案、管理员授权或双人动态码。

仍然保留的唯一门禁是**账号本身当前有效**：查不到用户或封禁生效就拒绝，不信 token
里的快照（撤权/封禁必须立刻生效）。任何非预期异常一律 fail closed。
"""

from __future__ import annotations

from fastapi import HTTPException

from .tool_impl import AgentError

# ``util.ban.raise_banned`` 的 detail 就是这个字面量（403 + 该 detail + 原因/到期头），
# 平台前端已按它分流到「账号封禁」页，所以原样透传成 AgentError 的 code。
BANNED_DETAIL = "USER_BANNED"


def _code_of(detail: str) -> str:
    return "USER_BANNED" if detail == BANNED_DETAIL else "AI_FORBIDDEN"


async def ensure_active_operator(user: dict) -> None:
    """现查库确认操作者仍存在且未被封禁；不检查角色/权限位。

    失败口径：

    * 没有操作者 id / 查不到用户 → 403 ``AI_FORBIDDEN``；
    * 封禁生效 → 403 ``USER_BANNED``（带原因/到期头）；
    * 任何**非预期**异常（仓储异常、字段缺失）→ 403 ``AI_FORBIDDEN``（fail closed）。
    """
    if not isinstance(user, dict) or not user.get("id"):
        raise AgentError("AI_FORBIDDEN", "权限不足", 403)
    try:
        from db import backends
        from util.ban import ban_is_active, raise_banned

        row = await backends.get_users_repo().get_by_oid(str(user["id"]))
        if row is None:
            raise AgentError("AI_FORBIDDEN", "权限不足", 403)
        if ban_is_active(row):
            raise_banned(row)
    except AgentError:
        raise
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        raise AgentError(
            _code_of(detail),
            detail,
            exc.status_code,
            headers=dict(exc.headers or {}),
        ) from None
    except Exception:  # noqa: BLE001 - 校验故障按拒绝处理（fail closed）
        raise AgentError("AI_FORBIDDEN", "权限不足", 403) from None


# 历史名字保留为别名：工具注册表与外部测试仍按旧名字引用，语义已统一为「账号有效」。
ensure_system_admin = ensure_active_operator
ensure_ban_operator = ensure_active_operator


__all__ = [
    "BANNED_DETAIL",
    "ensure_active_operator",
    "ensure_ban_operator",
    "ensure_system_admin",
]

"""维护模式（maintenance mode）管理端点。

前缀 ``/api/system/maintenance``（main.py 挂载；每个子系统一个资源段，
后续 ``/api/system/otp`` 同形）。维护中间件放行整个 ``/api/system`` 前缀，
所以维护模式开启期间管理员仍能开关维护模式。

权限：开关仅需**单个 admin**（严格 ``admin``，不含 department）。未来双人
授权的唯一挂点见 ``_require_system_admin``。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from db import backends
from db.system_state import get_state, set_state
from realtime import disconnect_all_clients
from typings.log import inject_log
from util.ban import ban_is_active, raise_banned
from util.group import get_user_permissions
from util.object_id import get_current_user, is_admin_token
from util.user import get_user_display_name

router = APIRouter()

logger = logging.getLogger(__name__)


class EnableRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=200)
    announcement: str | None = Field(default=None, max_length=300)


class DisableRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=200)


async def _require_system_admin(user: dict) -> dict:
    """严格 admin + 即时查库复核（不信 token 里的 per 快照）。"""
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

    # 未来双人授权校验（grant）插入此层。
    return me


def _public_state(admin: bool = False) -> dict:
    """对外只暴露公开字段：reason / updated_by 属内部信息，不外泄。

    ``admin`` 是给维护页/登录页的准入提示：维护期间前端需要立刻知道当前
    token 是否具备 admin 权限，才能决定放行管理员入口；前端 store 里的
    position 由小组权限推导，登录未就绪时可能为空，不可作为唯一依据。
    """
    state = get_state()
    return {
        "enabled": state["enabled"],
        "since": state["since"],
        "announcement": state["announcement"],
        "admin": admin,
    }


@router.get("")
async def read_maintenance_state(request: Request):
    """公开端点：无需登录，维护模式开启期间仍可用。

    admin 判定复用 ``is_admin_token``：它内部走与 ``get_current_user`` 相同的
    校验链（签名/过期/scope/sid/封禁/当前 roles），且永不抛异常 —— 缺失或
    非法 token 一律按 False 返回，公开端点不会因此变成 401。
    """
    admin = await is_admin_token(request.headers.get("authorization"))
    return {"status": "ok", "code": 200, "data": _public_state(admin)}


@router.post("/enable")
async def enable_maintenance(
    payload: EnableRequest,
    user=Depends(get_current_user),
    log=Depends(inject_log),
):
    await _require_system_admin(user)

    state = set_state(True, payload.reason, payload.announcement, user["id"])

    # 状态已落库 ⇒ 新连接由 realtime.MaintenanceSocketGuard 在握手阶段拒绝；
    # 已建立的连接必须在这里立刻断开（前端不会自己掉线）。断开失败不能影响
    # enable 的返回，所以逐个 try/except 由 disconnect_all_clients 内部捕获处理。
    disconnected = await disconnect_all_clients()
    logger.info(
        "Maintenance enabled: disconnected %s socket.io client(s)", disconnected
    )

    log.with_text(
        f"管理员 {await get_user_display_name(user['id'])} 开启了系统维护模式：{payload.reason}",
        type="system_maintenance_enable",
        level="warning",
    )
    await log.insert_log()

    data = _public_state(admin=True)
    data["reason"] = state["reason"]
    return {"status": "ok", "code": 200, "data": data}


@router.post("/disable")
async def disable_maintenance(
    payload: DisableRequest | None = None,
    user=Depends(get_current_user),
    log=Depends(inject_log),
):
    await _require_system_admin(user)

    reason = payload.reason if payload is not None else None
    state = set_state(False, reason, None, user["id"])

    log.with_text(
        f"管理员 {await get_user_display_name(user['id'])} 关闭了系统维护模式",
        type="system_maintenance_disable",
        level="warning",
    )
    await log.insert_log()

    data = _public_state(admin=True)
    data["reason"] = state["reason"]
    return {"status": "ok", "code": 200, "data": data}

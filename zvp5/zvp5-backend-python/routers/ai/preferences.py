"""用户 AI 偏好端点（``/api/ai/me/...``）。

* ``GET /me/default-model`` —— 当前用户**显式保存**的默认模型（合格 ID）。
  ``null`` = 未设置或存储值已失效，语义是「跟随可用列表第一项」；不返回回落后
  的具体模型，否则前端下拉选完「跟随」会立刻跳成某个模型 ID。
* ``PUT /me/default-model`` —— 保存 / 清空默认模型。空值 = 清除偏好；非空先
  校验属于该用户当前可见目录并规范化成 ``provider/model``，不可用返回 400
  ``AI_DEFAULT_MODEL_NOT_AVAILABLE`` 且不写库。改偏好不轮换 ``session_id``。

响应沿用仓库 envelope：``{"status": "ok", "code": 200, "data": ...}``。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from db import backends
from services.ai import defaults
from util.object_id import get_current_user

router = APIRouter()

_DEFAULT_MODEL_MAX = 120
NOT_AVAILABLE_DETAIL = "AI_DEFAULT_MODEL_NOT_AVAILABLE"


class DefaultModelUpdate(BaseModel):
    """``PUT /me/default-model`` 的请求体；长度上限与 ``USERS.DEFAULT_MODEL`` 一致。"""

    model: str | None = Field(default=None, max_length=_DEFAULT_MODEL_MAX)


@router.get("/me/default-model")
async def read_my_default_model(user=Depends(get_current_user)):
    """当前账号显式保存的默认模型；未设置/失效时 ``null``（跟随目录第一项）。"""
    user_id = str(user.get("id") or "")
    model = await defaults.stored_default_model_for(user_id)
    return {"status": "ok", "code": 200, "data": {"model": model}}


@router.put("/me/default-model")
async def update_my_default_model(
    payload: DefaultModelUpdate,
    user=Depends(get_current_user),
):
    """保存或清空当前账号的默认模型（不可用模型 400，且不触碰仓储）。

    返回实际保存的规范 ID；清空或空值返回 ``null``（跟随目录第一项）。
    """
    user_id = str(user.get("id") or "")
    raw = payload.model.strip() if isinstance(payload.model, str) else ""
    repo = backends.get_users_repo()

    saved: str | None = None
    if raw:
        qualified = await defaults.resolve_allowed_model(user_id, raw)
        if qualified is None:
            raise HTTPException(status_code=400, detail=NOT_AVAILABLE_DETAIL)
        await repo.set_default_model(user_id, qualified)
        saved = qualified
    else:
        await repo.set_default_model(user_id, None)

    return {"status": "ok", "code": 200, "data": {"model": saved}}

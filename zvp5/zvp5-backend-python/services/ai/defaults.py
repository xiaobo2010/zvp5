"""用户默认模型解析（``USERS.DEFAULT_MODEL`` + 当前可见目录）。

读路径一律 best-effort：目录查询或仓储读取失败不能让建会话 / 执行 run / 生成
建议变成 500，最差按「未设置」回落。存储值是历史偏好，可能因为个人 key 过期、
渠道下线而不再可用；失效时同样回落到可用列表第一项（与未设置同口径）。
"""

from __future__ import annotations

from db import backends

from . import config as ai_config
from . import credentials


async def _available_for(user_oid: str) -> dict[str, str]:
    try:
        return await ai_config.allowed_models_for(user_oid) or {}
    except Exception:  # noqa: BLE001 - 偏好解析不该让调用方 500
        return {}


async def _stored_preference(user_oid: str) -> str | None:
    try:
        stored = await backends.get_users_repo().get_default_model(user_oid)
    except Exception:  # noqa: BLE001 - 仓储不可用/旧假仓储 → 按未设置处理
        return None
    return stored if isinstance(stored, str) else None


async def stored_default_model_for(user_oid: str) -> str | None:
    """用户显式保存且当前仍可用的默认模型；未设置或已失效返回 ``None``。

    给偏好端点回显用：``None`` 表示「跟随可用列表第一项」，不能把回落结果
    写回成显式选择，否则前端选完「跟随」会立刻跳成具体模型 ID。
    """
    available = await _available_for(user_oid)
    if not available:
        return None
    stored = await _stored_preference(user_oid)
    if stored is not None and stored in available:
        return stored
    return None


async def default_model_for(user_oid: str) -> str | None:
    """当前用户的有效默认模型（合格 ID）；无可用模型时 ``None``。

    优先返回已存储且仍在可见目录里的值，否则取目录顺序第一项。目录查询异常
    视为没有可用模型；仓储读取异常（含旧测试假仓储未实现该方法）视为未设置。
    """
    available = await _available_for(user_oid)
    if not available:
        return None
    stored = await _stored_preference(user_oid)
    if stored is not None and stored in available:
        return stored
    return next(iter(available), None)


async def resolve_allowed_model(user_oid: str, model: object) -> str | None:
    """把客户端给的模型校验成可落库的合格 ID；不可用返回 ``None``。

    先要求 raw 值出现在 ``allowed_models_for`` 中（限定该用户可见目录），再经
    ``credentials.resolve_model`` 规范化为 ``provider/model`` 并复核仍在可用
    集合里——裸名唯一别名会被解析成对应的合格 ID，歧义或不存在一律拒绝。
    """
    raw = str(model).strip() if model is not None else ""
    if not raw:
        return None
    try:
        available = await ai_config.allowed_models_for(user_oid)
    except Exception:  # noqa: BLE001 - 校验失败按不可用处理
        return None
    if not available or raw not in available:
        return None
    try:
        entries = await credentials.catalog(user_oid)
        resolved = credentials.resolve_model(entries, raw)
    except Exception:  # noqa: BLE001 - ModelAmbiguous / 目录异常一律拒绝
        return None
    if resolved is None:
        return None
    qualified = resolved.qualified
    if qualified not in available:
        return None
    return qualified

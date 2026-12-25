"""热点仓储的 Redis 读穿缓存代理。

注入点在 :mod:`db.backends` 的工厂 —— 接口不变，只把返回对象包一层：

* **事务内直通**：``session`` 非空时整条代理不做缓存。调用方把 session 传进来
  就是为了读自己未提交的写，缓存会把它打回旧值。
* **写后失效**：每个写方法落库后 ``FORGET`` 受影响的 key；整类列表用
  ``epoch`` 版本号整体失效（见 :mod:`db.cache`）。
* **缓存不可用 = 原仓储**：``db.cache`` 在无 ``REDIS_URI``/Redis 故障时全部
  回源，代理是透明的一层。
* **测试安全**：仓库测试普遍 ``monkeypatch.setattr(backends, "get_xxx_repo", ...)``，
  打桩直接绕过工厂，因此 SQL 语句计数类断言不受影响。

缓存对象选择依据（``zvp-frontend`` 的 perfdb，13 天窗口）：

========================  ==============  ==================
对象                       读频             失效方式
========================  ==============  ==================
``users.get_for_auth``     每请求 1 次      写用户后精确删除（30s TTL 后备）
``users.get_by_oid``       详情/权限判定     同上（60s）
``users.get_names``        每次写审计文案    用户 epoch + 300s
``users.list_by_class``    班级成员/统计页   用户 epoch + 300s
``groups.get``             权限校验+详情     写 group 后精确删除（300s）
``groups.list_classes``    ``GET /api/v1/groups``  group epoch + 60s
``activities.get``         详情/成员页       写活动后精确删除（60s）
``activities.list_effective`` 时长重算/导出  活动 epoch + 600s
``ai_conversations.get``   会话打开/run 启动 写会话后按 oid 删除（30s）
``..latest_by_scene``      场景会话定位      新建会话后删除（30s）
========================  ==============  ==================

刻意**不**缓存的对象：``get_for_update``（行锁语义）、``ai_runs.claim_next``
等 CAS 写、``messages.list_after``（追加写、顺序敏感）、任何带 ``session``
的事务内读。
"""

from __future__ import annotations

import hashlib
import random
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from db import cache
from db.ids import normalize_oid

# TTL 仅作为后备，覆盖「失效未送达」这一种意外。真正的正确性由写路径负责：每个写方法都会
# 精确 forget 自己的 key 并 bump 域 epoch（见本文件下方的 `_forget_*` 与各写方法），
# 绕过代理的事务型写（Excel 导入、DB 控制台）也在提交后显式 bump。因此这里可以
# 放长，把跨洋回源压到最低；单 worker 部署下不存在多进程 read-after-write 竞争。
#
# 认证窄投影：封禁/角色改动会精确失效 auth key，TTL 只是后备保障。
TTL_AUTH = 180.0
#: 用户全量文档（含 password_hash；Redis 只监听 127.0.0.1 且不落盘）。
TTL_USER = 600.0
#: 显示名与班级成员列表：写用户时 epoch 整体失效，TTL 仅作为跨进程遗漏的后备。
TTL_NAMES = 3600.0
TTL_CLASS_MEMBERS = 1800.0
#: 班级/权限组本身几乎不变。
TTL_GROUP = 3600.0
TTL_GROUP_LIST = 600.0
#: 活动详情中等频；有效活动全集变化极慢。
TTL_ACTIVITY = 600.0
TTL_ACTIVITIES_EFFECTIVE = 7200.0
#: 会话在 run 期间频繁 touch（每次 touch 都 forget），TTL 只覆盖「重新打开」。
TTL_CONVERSATION = 120.0
#: TTL 抖动比例（±10%）。同一批 key（比如一次首页把所有班级名单都读一遍）如果
#: 用同一个 TTL，就会在同一秒集体过期，然后一起回源——典型的「缓存雪崩」场景。
#: 抖动把过期时刻摊开，代价只是最长多活 10% 的时间。
_TTL_JITTER = 0.1


def _ttl(seconds: float) -> float:
    """给固定 TTL 加 ±10% 抖动（保留原来的量级与语义）。"""
    return seconds * (1.0 + random.uniform(-_TTL_JITTER, _TTL_JITTER))


def _k(*parts: Any) -> str:
    return ":".join((cache.NS, *map(str, parts)))


def _digest(parts: list[str]) -> str:
    return hashlib.sha1("\x1f".join(parts).encode("utf-8")).hexdigest()


def _norm(value: Any) -> str:
    """写路径拿到的 oid 与读路径同口径（``normalize_oid``），否则 key 对不上。"""
    try:
        return normalize_oid(str(value))
    except Exception:  # noqa: BLE001 - 非 oid 形态原样返回
        return str(value)


async def invalidate_activity(oid: Any) -> None:
    """Invalidate one activity's detail cache and the whole activities scope.

    Public helper for callers that write through a caller-owned session
    (``use_cache=False``): the proxy deliberately skips invalidation there, so
    the route must call this **after** the transaction commits.
    """
    await cache.forget(_k("activity", _norm(oid)))
    await cache.bump_epoch("activities")


class _CachedRepo:
    """代理基类：未覆盖的属性/方法原样透传给内层仓储。"""

    def __init__(self, inner: Any, *, use_cache: bool = True) -> None:
        self._inner = inner
        self._use_cache = use_cache

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def _read(self, key: str, ttl: float, loader: Any) -> Any:
        if not self._use_cache:
            return await loader()
        # 代理层的写只是「让缓存早点热」：不占响应时间（Redis 抖动不能拖慢读请求）。
        return await cache.remember(
            key, _ttl(ttl), loader, async_backfill=True
        )


class CachedUsersRepo(_CachedRepo):
    """``users`` 读写热点。"""

    # ------------------------------------------------------------------ 读
    async def get_by_oid(self, oid: str) -> Any:
        oid = normalize_oid(oid)
        return await self._read(
            _k("user", oid), TTL_USER, lambda: self._inner.get_by_oid(oid)
        )

    async def get_for_auth(self, oid: str) -> Any:
        # 窄投影单独一套 key：认证文档不含 password，任何「整行文档」都不得
        # 冒充它（``tests/test_users_auth_projection.py`` 是这条契约）。
        oid = normalize_oid(oid)
        return await self._read(
            _k("auth", oid), TTL_AUTH, lambda: self._inner.get_for_auth(oid)
        )

    async def get_names(self, oids: list[str]) -> dict[str, str]:
        unique = sorted({normalize_oid(oid) for oid in oids})
        if not unique:
            return {}
        if not self._use_cache:
            return await self._inner.get_names(oids)
        version = await cache.epoch("users")
        key = _k("names", version, _digest(unique))
        return await cache.remember(
            key,
            _ttl(TTL_NAMES),
            lambda: self._inner.get_names(oids),
            async_backfill=True,
        )

    async def list_by_class(self, class_oid: str) -> list[Any]:
        class_oid = normalize_oid(class_oid)
        if not self._use_cache:
            return await self._inner.list_by_class(class_oid)
        version = await cache.epoch("users")
        key = _k("class", version, class_oid)
        return await cache.remember(
            key,
            _ttl(TTL_CLASS_MEMBERS),
            lambda: self._inner.list_by_class(class_oid),
            async_backfill=True,
        )

    # ------------------------------------------------------------------ 写
    async def _forget_user(self, oid: Any, *, epoch: bool = False) -> None:
        if oid is None:
            return
        oid = _norm(oid)
        await cache.forget(_k("user", oid), _k("auth", oid))
        if epoch:
            await cache.bump_epoch("users")

    async def create(self, *args: Any, **kwargs: Any) -> str:
        oid = await self._inner.create(*args, **kwargs)
        await cache.bump_epoch("users")
        return oid

    async def set_password(self, *args: Any, **kwargs: Any) -> None:
        result = await self._inner.set_password(*args, **kwargs)
        await self._forget_user(args[0] if args else kwargs.get("oid"))
        return result

    async def set_password_guarded(self, *args: Any, **kwargs: Any) -> int:
        result = await self._inner.set_password_guarded(*args, **kwargs)
        await self._forget_user(args[0] if args else kwargs.get("oid"))
        return result

    async def set_roles(self, *args: Any, **kwargs: Any) -> None:
        result = await self._inner.set_roles(*args, **kwargs)
        await self._forget_user(args[0] if args else kwargs.get("oid"))
        return result

    async def set_business_id(self, *args: Any, **kwargs: Any) -> None:
        result = await self._inner.set_business_id(*args, **kwargs)
        # ``business_id`` 出现在列表/显示名场景（名单索引），整类失效更省心。
        await self._forget_user(
            args[0] if args else kwargs.get("oid"), epoch=True
        )
        return result

    async def rotate_session(self, *args: Any, **kwargs: Any) -> None:
        result = await self._inner.rotate_session(*args, **kwargs)
        await self._forget_user(args[0] if args else kwargs.get("oid"))
        return result

    async def delete_user_cascade(self, *args: Any, **kwargs: Any) -> str:
        result = await self._inner.delete_user_cascade(*args, **kwargs)
        await self._forget_user(args[0] if args else kwargs.get("oid"), epoch=True)
        return result

    async def purge_trash_batch(self, *args: Any, **kwargs: Any) -> int:
        result = await self._inner.purge_trash_batch(*args, **kwargs)
        await cache.bump_epoch("users")
        return result

    async def set_banned(self, *args: Any, **kwargs: Any) -> None:
        result = await self._inner.set_banned(*args, **kwargs)
        await self._forget_user(args[0] if args else kwargs.get("oid"))
        return result

    async def set_ban(self, *args: Any, **kwargs: Any) -> Any:
        result = await self._inner.set_ban(*args, **kwargs)
        # 守卫：事务内（_use_cache=False 的 caller-owned session）禁止提前 FORGET，
        # 提交前删 key 等于把旧值重新写入缓存，提交后又没人再删。
        if self._use_cache:
            await self._forget_user(args[0] if args else kwargs.get("oid"))
        return result

    async def set_ban_if_stronger(self, *args: Any, **kwargs: Any) -> Any:
        result = await self._inner.set_ban_if_stronger(*args, **kwargs)
        if self._use_cache:
            await self._forget_user(args[0] if args else kwargs.get("oid"))
        return result

    async def clear_ban(self, *args: Any, **kwargs: Any) -> None:
        result = await self._inner.clear_ban(*args, **kwargs)
        if self._use_cache:
            await self._forget_user(args[0] if args else kwargs.get("oid"))
        return result

    @asynccontextmanager
    async def ban_unit(self, oid: str) -> AsyncIterator[Any]:
        """封禁事务单元：**内层提交之后**才失效缓存，事务内写不提前删 key。

        内层 ``ban_unit`` 交出 caller-owned session，调用方在其上写 USERS 行；
        这里把失效推迟到 ``yield`` 正常退出（内层 commit 之后）——否则事务内
        的写还没提交，缓存先被清掉，读路径会把旧值重新灌回，被禁用户最长
        TTL_AUTH（180s）仍能过认证。
        """
        async with self._inner.ban_unit(oid) as session:
            yield session
        await self._forget_user(oid)

    async def set_primary_xuehai(self, *args: Any, **kwargs: Any) -> None:
        result = await self._inner.set_primary_xuehai(*args, **kwargs)
        await self._forget_user(args[0] if args else kwargs.get("oid"))
        return result

    async def clear_primary_xuehai(self, *args: Any, **kwargs: Any) -> None:
        result = await self._inner.clear_primary_xuehai(*args, **kwargs)
        await self._forget_user(args[0] if args else kwargs.get("oid"))
        return result

    async def set_theme(self, *args: Any, **kwargs: Any) -> None:
        # 主题不进 ``_user_doc``/认证投影，但整行缓存是同一个 oid 的读穿对象：
        # 写后失效一次，避免将来某个调用方从整行文档里读 theme 时拿到旧值。
        result = await self._inner.set_theme(*args, **kwargs)
        await self._forget_user(args[0] if args else kwargs.get("oid"))
        return result

    async def set_class(self, *args: Any, **kwargs: Any) -> None:
        result = await self._inner.set_class(*args, **kwargs)
        await self._forget_user(
            args[0] if args else kwargs.get("user_oid"), epoch=True
        )
        return result

    async def detach_class(self, *args: Any, **kwargs: Any) -> int:
        result = await self._inner.detach_class(*args, **kwargs)
        # 整个班的成员都变了，逐 oid 失效不现实；epoch 一把掀桌。
        await cache.bump_epoch("users")
        return result

    async def add_past(self, *args: Any, **kwargs: Any) -> None:
        result = await self._inner.add_past(*args, **kwargs)
        await self._forget_user(args[0] if args else kwargs.get("oid"))
        return result

    async def remove_past(self, *args: Any, **kwargs: Any) -> None:
        result = await self._inner.remove_past(*args, **kwargs)
        await self._forget_user(args[0] if args else kwargs.get("oid"))
        return result


class CachedGroupsRepo(_CachedRepo):
    """``groups``：班级/权限组读极多、写极少。"""

    async def get(self, oid: str) -> Any:
        oid = normalize_oid(oid)
        return await self._read(
            _k("group", oid), TTL_GROUP, lambda: self._inner.get(oid)
        )

    async def get_permission_group(self, oid: str) -> Any:
        oid = normalize_oid(oid)
        return await self._read(
            _k("pgroup", oid), TTL_GROUP, lambda: self._inner.get_permission_group(oid)
        )

    async def list_classes(
        self, query: str = "", page: int = 1, size: int | None = None
    ) -> Any:
        # ``size`` 用 None 表示「用仓储自己的上限」（_CLASS_LIST_CAP），
        # 代理不复制那个默认值，否则仓储改上限时代理会静默截断。
        def _call() -> Any:
            if size is None:
                return self._inner.list_classes(query, page)
            return self._inner.list_classes(query, page, size)

        if not self._use_cache:
            return await _call()
        version = await cache.epoch("groups")
        # 用户输入的查询串（可能是姓名片段、班级名）不落 key 空间，只带摘要。
        key = _k(
            "glist", version, _digest([query]), page, size if size is not None else "-"
        )
        return await cache.remember(key, _ttl(TTL_GROUP_LIST), _call, async_backfill=True)

    async def list_permission_groups(
        self, query: str = "", permissions: list[str] | None = None
    ) -> Any:
        if not self._use_cache:
            return await self._inner.list_permission_groups(query, permissions)
        version = await cache.epoch("groups")
        key = _k(
            "pglist", version, _digest([query]), _digest(sorted(permissions or []))
        )
        return await cache.remember(
            key,
            _ttl(TTL_GROUP_LIST),
            lambda: self._inner.list_permission_groups(query, permissions),
            async_backfill=True,
        )

    async def create(self, *args: Any, **kwargs: Any) -> str:
        oid = await self._inner.create(*args, **kwargs)
        await cache.bump_epoch("groups")
        return oid

    async def rename(self, *args: Any, **kwargs: Any) -> None:
        result = await self._inner.rename(*args, **kwargs)
        oid = _norm(args[0] if args else kwargs.get("oid"))
        await cache.forget(_k("group", oid), _k("pgroup", oid))
        await cache.bump_epoch("groups")
        return result

    async def set_description(self, *args: Any, **kwargs: Any) -> None:
        result = await self._inner.set_description(*args, **kwargs)
        oid = _norm(args[0] if args else kwargs.get("oid"))
        await cache.forget(_k("group", oid), _k("pgroup", oid))
        await cache.bump_epoch("groups")
        return result

    async def delete(self, *args: Any, **kwargs: Any) -> None:
        result = await self._inner.delete(*args, **kwargs)
        oid = _norm(args[0] if args else kwargs.get("oid"))
        await cache.forget(_k("group", oid), _k("pgroup", oid))
        await cache.bump_epoch("groups")
        return result

    async def delete_cascade(self, *args: Any, **kwargs: Any) -> Any:
        result = await self._inner.delete_cascade(*args, **kwargs)
        oid = _norm(args[0] if args else kwargs.get("oid"))
        await cache.forget(_k("group", oid), _k("pgroup", oid))
        await cache.bump_epoch("groups")
        # 级联里把整班成员的 class_oid 置 NULL：用户缓存与「按班取人」的列表
        # 都得一起失效，逐 oid 不现实，epoch 一把掀桌。
        await cache.bump_epoch("users")
        return result


class CachedActivitiesRepo(_CachedRepo):
    """``activities``：详情与「有效活动全集」两条读路径。"""

    async def get(self, oid: str) -> Any:
        oid = normalize_oid(oid)
        return await self._read(
            _k("activity", oid), TTL_ACTIVITY, lambda: self._inner.get(oid)
        )

    async def list_effective(
        self, date_start: Any = None, date_end: Any = None
    ) -> Any:
        # 只有「不带日期区间」才是全量稳定结果；带区间的按调用方参数缓存
        # 收益低（每用户重算的区间都不同），直接回源。
        if not self._use_cache or date_start is not None or date_end is not None:
            return await self._inner.list_effective(date_start, date_end)
        version = await cache.epoch("activities")
        key = _k("activities", "effective", version)
        return await cache.remember(
            key,
            _ttl(TTL_ACTIVITIES_EFFECTIVE),
            lambda: self._inner.list_effective(date_start, date_end),
            async_backfill=True,
        )

    async def create(self, *args: Any, **kwargs: Any) -> str:
        oid = await self._inner.create(*args, **kwargs)
        if self._use_cache:
            await cache.bump_epoch("activities")
        return oid

    async def update(self, *args: Any, **kwargs: Any) -> None:
        result = await self._inner.update(*args, **kwargs)
        if self._use_cache:
            oid = _norm(args[0] if args else kwargs.get("oid"))
            await cache.forget(_k("activity", oid))
            await cache.bump_epoch("activities")
        return result

    async def cas_status(self, oid: str, expected: str, fields: Any) -> bool:
        """审核状态 CAS 写也必须失效详情缓存。

        审核路由先 ``get`` 再 ``cas_status``：详情 ``activity:{oid}`` 缓存
        （TTL 600s）若不在这里失效，第一次审核成功后它仍是旧状态。紧接着的
        第二次审核会拿旧状态当 ``expected``，CAS 落空并回 409——用户看到的就是
        「状态已被其他操作修改」，短时间内连续审核必然失败。

        失败（``rowcount=0``）同样失效：它说明缓存里的 ``expected`` 已经落后于
        库里的真实状态，留着只会让重试继续读旧值。失效是幂等且廉价的，最多多
        回源一次。
        """
        changed = await self._inner.cas_status(oid, expected, fields)
        if self._use_cache:
            oid = normalize_oid(oid)
            await cache.forget(_k("activity", oid))
            await cache.bump_epoch("activities")
        return changed

    async def delete(self, *args: Any, **kwargs: Any) -> None:
        result = await self._inner.delete(*args, **kwargs)
        if self._use_cache:
            oid = _norm(args[0] if args else kwargs.get("oid"))
            await cache.forget(_k("activity", oid))
            await cache.bump_epoch("activities")
        return result


class CachedAIConversationsRepo(_CachedRepo):
    """AI 会话（agent session）的「打开 / 场景定位」两条读路径。

    刻意不缓存消息列表与 run 记录：``messages`` 是追加写、``ai_runs`` 有 CAS
    状态机，任何缓存都会破坏顺序/认领语义。
    """

    async def get(self, oid: str, owner_oid: str) -> Any:
        oid, owner_oid = str(oid), str(owner_oid)
        key = _k("conv", oid)
        if not self._use_cache:
            return await self._inner.get(oid, owner_oid)
        row = await cache.remember(
            key,
            _ttl(TTL_CONVERSATION),
            lambda: self._inner.get(oid, owner_oid),
            async_backfill=True,
        )
        # key 只带 oid（写方法大多只知道 oid），所以归属校验在命中后补一次：
        # 别人的会话读出来必须返回 None，且不落缓存。
        if row is not None and str(row.get("owner_oid")) != owner_oid:
            return None
        return row

    async def latest_by_scene(self, owner_oid: str, scene: str) -> Any:
        owner_oid, scene = str(owner_oid), str(scene)
        key = _k("convlatest", owner_oid, scene)
        return await self._read(
            key,
            TTL_CONVERSATION,
            lambda: self._inner.latest_by_scene(owner_oid, scene),
        )

    async def create(self, *args: Any, **kwargs: Any) -> Any:
        row = await self._inner.create(*args, **kwargs)
        scene = kwargs.get("scene")
        owner_oid = kwargs.get("owner_oid")
        if scene and owner_oid:
            await cache.forget(_k("convlatest", owner_oid, scene))
        return row

    async def update(self, *args: Any, **kwargs: Any) -> bool:
        result = await self._inner.update(*args, **kwargs)
        oid = _norm(args[0] if args else kwargs.get("oid"))
        await cache.forget(_k("conv", oid))
        return result

    async def touch(self, *args: Any, **kwargs: Any) -> None:
        await self._inner.touch(*args, **kwargs)
        oid = _norm(args[0] if args else kwargs.get("oid"))
        await cache.forget(_k("conv", oid))

    async def add_tokens(self, *args: Any, **kwargs: Any) -> None:
        await self._inner.add_tokens(*args, **kwargs)
        oid = _norm(args[0] if args else kwargs.get("oid"))
        await cache.forget(_k("conv", oid))

    async def set_summary(self, *args: Any, **kwargs: Any) -> None:
        await self._inner.set_summary(*args, **kwargs)
        oid = _norm(args[0] if args else kwargs.get("oid"))
        await cache.forget(_k("conv", oid))

    async def set_context_tokens(self, *args: Any, **kwargs: Any) -> None:
        await self._inner.set_context_tokens(*args, **kwargs)
        oid = _norm(args[0] if args else kwargs.get("oid"))
        await cache.forget(_k("conv", oid))

    async def mark_compaction_degraded(self, *args: Any, **kwargs: Any) -> None:
        await self._inner.mark_compaction_degraded(*args, **kwargs)
        oid = _norm(args[0] if args else kwargs.get("oid"))
        await cache.forget(_k("conv", oid))

    async def delete_batched(self, *args: Any, **kwargs: Any) -> int:
        result = await self._inner.delete_batched(*args, **kwargs)
        oid = _norm(args[0] if args else kwargs.get("oid"))
        await cache.forget(_k("conv", oid))
        return result


__all__ = [
    "CachedUsersRepo",
    "CachedGroupsRepo",
    "CachedActivitiesRepo",
    "CachedAIConversationsRepo",
    "invalidate_activity",
]

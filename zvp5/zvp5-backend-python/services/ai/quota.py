"""AI 配额：月份口径 + 读写封装。

``consume`` 的原子性由仓储保证（``AI_QUOTA`` 单语句自增），本层只补默认额度与
月份字符串。月份用**本地时区**：用户看到的是「本月额度」，服务器时区就是运营口径。
"""

from __future__ import annotations

from datetime import datetime

from db import backends
from db.repos.protocols import SHARED_OWNER_OID
from services.roles import policy as role_policy

from .config import (
    DEFAULT_QUOTA,
    ROLE_QUOTA_PRIORITY,
    default_site_ocr_limit,
    role_quota,
    site_quota,
)
from .ocr_engines import ENGINE_KINDS

KINDS = ("af",)
"""用户侧额度 kind（封闭集合，与 ``ck_ai_quota_kind`` 一致）。

V051 起 OCR 与对话共用一个 AF 池：一次识别折 ``AI_OCR_AF_COST`` 点 AF，一次
对话按 token × 倍率折 AF。历史 kind ``chat`` / ``ocr`` 只在迁移的归并段里出现，
代码不再读写它们。站点级 ``ocr_<engine>`` 是**另一条链路**（平台出资），见
:data:`SITE_KINDS`。
"""


class QuotaError(Exception):
    """额度参数错误；``code`` 直接回给客户端（路由层转换为 HTTP）。"""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def check_kind(kind: object) -> str:
    """能力名是封闭集合（与 ``ck_ai_quota_kind`` 一致），别把拼错的 key 写进库。

    用户侧只有一个 kind ``af``；此外**还放行站点级 ``ocr_<engine>``**：管理端要能
    给单条引擎设站点月额度（``PUT /api/ai/quota/{oid}`` → ``set_user_limit``），而
    ``site_consume`` 内部本来就拿这些 kind 记账。不放行的话，管理员只能靠
    ``settings.AI_SITE_QUOTA`` 重启生效，管理接口等于对站点额度失效。
    """
    if not isinstance(kind, str) or (kind not in KINDS and kind not in SITE_KINDS):
        allowed = ", ".join(KINDS + SITE_KINDS)
        raise QuotaError("AI_QUOTA_BAD_KIND", f"kind must be one of: {allowed}")
    return kind


def check_limit(limit_count: object) -> int:
    """上限必须是非负整数：负数会让所有人立刻超额，也违反表上的 CHECK。"""
    if (
        isinstance(limit_count, bool)
        or not isinstance(limit_count, int)
        or limit_count < 0
    ):
        raise QuotaError("AI_QUOTA_BAD_LIMIT", "limit_count must be a non-negative integer")
    return limit_count


def period_now(now: datetime | None = None) -> str:
    moment = now or datetime.now()
    return moment.strftime("%Y%m")


def _default_limit(kind: str) -> int:
    """默认月额度。

    站点级 ``ocr_*`` 走**站点口径**（``settings.AI_SITE_QUOTA`` → 默认
    ``AI_DEFAULT_SITE_OCR_MONTHLY_UNITS``），**不**回落到用户的
    ``DEFAULT_QUOTA["af"]``：后者是「一个用户每月可用多少 AF」，前者是「平台愿意
    为全站承担多少上游调用」，两者不是同一维度。回退会让几十个用户一天耗尽站点
    额度，之后全站 OCR 一起返回 503（2026-10-24 上线实测 limit=100 即此问题）。

    用户侧只有 ``af`` 一个 kind，没有「按前缀回落到大类」这回事了（V051 之前的
    ``ocr`` / ``chat`` 已归并）。
    """
    if kind in SITE_KINDS:
        override = site_quota().get(kind)
        return override if override is not None else default_site_ocr_limit()
    try:
        return int(DEFAULT_QUOTA.get(kind, 0))
    except (TypeError, ValueError):
        return 0


def _role_default(roles: list[str] | None, kind: str) -> int | None:
    """按角色表取默认月额度；没有任何角色命中时回 ``None``（调用方再回退全局）。

    顺序：**角色策略表（``ROLE_QUOTAS``, V043）** → 运行期 ``ai.role_quota`` /
    ``settings.AI_ROLE_QUOTA`` / ``config.AI_ROLE_QUOTA`` → 全局默认。新表排在
    前面是因为它才是管理员在「角色策略」页真正编辑的那一份；后两者保留是为了
    「策略表没覆盖这个角色」时行为与改造前一致（也保住既有的配置回退路径）。

    站点级 ``ocr_*`` 在这里天然落空：两个角色表都只认用户侧 kind（``af`` /
    ``schedule``），所以最终仍走 :func:`_default_limit` 的站点口径——站点额度没有
    角色维度，它是平台出资的。
    """
    hit = role_policy.monthly_limit(roles, kind)
    if hit is not None:
        return hit

    role_set = {item for item in (roles or []) if isinstance(item, str)}
    table = role_quota()
    for role in ROLE_QUOTA_PRIORITY:
        if role not in role_set:
            continue
        value = (table.get(role) or {}).get(kind)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return None


def default_limit_for(roles: list[str] | None, kind: str) -> int:
    """按角色取默认月额度；未列出的角色回退 ``AI_DEFAULT_*``。

    ``roles`` 是 ``get_current_user`` 的 ``per``（原始角色）。按
    :data:`ROLE_QUOTA_PRIORITY` 的顺序取**第一个命中**的角色：一个人同时有
    ``admin`` 与 ``department`` 时按管理员算，不叠加、不取最大值——叠加会让
    「角色组合」变成一条没人能预测的额度曲线。

    **只影响新建行/新月份**：``limit_count`` 是写进库的事实，行一旦存在就按库
    里的值走（管理端 ``PUT /api/ai/quota/{oid}`` 可改）。所以这里不做「每次调用
    重算上限」——那会让管理员手动调整的值被下一次调用静默覆盖。

    ``ocr_*`` 站点级 kind 与 ``_default_limit`` 一样回落到大类（站点额度没有角色
    维度，它是平台出资的）。
    """
    hit = _role_default(roles, kind)
    return hit if hit is not None else _default_limit(kind)


def _row_state(
    row: dict | None, kind: str, roles: list[str] | None = None
) -> tuple[int, int, str]:
    """读行的 ``(used, limit, source)``。

    ``source`` 是**展示口径**，不影响扣费：

    * ``explicit`` —— 库里已有该用户该月该能力的行，``limit_count`` 就是管理员
      设置/历史落下的值（含 0）；扣费也读它。
    * ``role_default`` / ``global_default`` —— 没有行（或行缺上限列），上限是按
      角色表/全局默认算出来的。下次真实扣费时 ``consume`` 会把这个值写进新行，
      所以此刻展示的就是「将要生效」的那一个。
    """
    # 只算一次角色表：``default_limit_for`` 与「来源标记」必须来自同一次判定，
    # 否则两次调用之间配置变化会出现「值是角色的、来源写全局」的错配。
    role_hit = _role_default(roles, kind)
    default_limit = role_hit if role_hit is not None else _default_limit(kind)
    default_source = "role_default" if role_hit is not None else "global_default"
    if not row:
        return 0, default_limit, default_source
    used = row.get("used")
    if used is None:
        used = row.get("used_count")
    limit = row.get("limit")
    if limit is None:
        limit = row.get("limit_count")
    try:
        used_value = int(used or 0)
    except (TypeError, ValueError):
        used_value = 0
    try:
        limit_value = int(limit if limit is not None else default_limit)
    except (TypeError, ValueError):
        limit_value = default_limit
    source = "explicit" if limit is not None else default_source
    return used_value, limit_value, source


def _row_values(
    row: dict | None, kind: str, roles: list[str] | None = None
) -> tuple[int, int]:
    """仓储行的字段名容错：``used``/``used_count`` 二选一，缺列按默认值。"""
    used, limit, _source = _row_state(row, kind, roles)
    return used, limit


async def peek(
    user_oid: str,
    kind: str,
    amount: int = 1,
    *,
    roles: list[str] | None = None,
) -> tuple[bool, int, int]:
    """只读预检：先判断再花钱。

    ``chat`` 的一次调用成本在供应商侧，先把明显已超额的请求挡掉，避免上游费用花在
    注定被拒的用户身上；真正的扣减仍由 :func:`consume` 原子完成。

    ``roles`` 只在「行还不存在」时影响展示的上限；行存在时读库里的 ``limit_count``。
    """
    row = await backends.get_ai_quota_repo().get(user_oid, period_now(), kind)
    used, limit = _row_values(row, kind, roles)
    return used + int(amount) <= limit, used, limit


async def consume(
    user_oid: str,
    kind: str,
    amount: int,
    *,
    roles: list[str] | None = None,
    want_state: bool = True,
) -> tuple[bool, int, int]:
    """原子扣减一次额度，返回 ``(allowed, used, limit)``。

    ``want_state=False`` 给**不看 used/limit** 的调用方（执行器/文本生成的记账
    路径）：仓储跳过成功后的回读，省一次跨洋 ``SELECT``。此时 used/limit 恒为 0，
    调用方不得使用——需要展示剩余额度（如 OCR 的 429 回包）就保持默认 ``True``。
    """
    allowed, used, limit = await backends.get_ai_quota_repo().consume(
        user_oid,
        period_now(),
        kind,
        int(amount),
        default_limit_for(roles, kind),
        want_state=want_state,
    )
    return bool(allowed), int(used), int(limit)


async def snapshot(user_oid: str, *, roles: list[str] | None = None) -> dict:
    """用户侧额度的月度快照（V051 起只有一条 ``af``）。

    ``roles`` 决定「没有额度行时」展示的默认上限：自助视图传当前登录人的
    ``per``，管理端视图传**目标用户**的真实角色（``ai_router.user_quota`` 先查
    再传）。不传就按全局 ``AI_DEFAULT_*`` 算——数值与真实生效值可能不同（admin
    的 af 是 1_000_000 而不是 200_000），所以每条都带 ``source`` 标明来路：
    ``explicit``（库里有行）/ ``role_default``（角色表算出）/ ``global_default``。

    形状保持 ``{kind: {period, used, limit, source}}``：前端与管理页按 kind 取
    字段，收敛后只是 kind 从两个变成一个。
    """
    result: dict = {}
    period = period_now()
    for kind in KINDS:
        row = await backends.get_ai_quota_repo().get(user_oid, period, kind)
        used, limit, source = _row_state(row, kind, roles)
        result[kind] = {
            "period": period,
            "used": used,
            "limit": limit,
            "source": source,
        }
    return result


def _entry(period: str, kind: str, used: int, limit: int) -> dict:
    """单能力视图：管理端每次只动一个 kind，回这一个就够，不必带另一种能力。"""
    return {"period": period, "kind": kind, "used": used, "limit": limit}


async def admin_snapshot(user_oid: str, *, roles: list[str] | None = None) -> dict:
    """admin 看别人：与自助视图同形（``af`` 一条），多出的 ``source`` 说明
    该条上限是库里显式设置的值还是按角色/全局默认算出来的。

    ``roles`` 必须是**目标用户**的角色（不是管理员的）；调用方查不到用户时传
    ``None``，此时按全局默认展示并标 ``global_default``——不编造角色。
    """
    return await snapshot(user_oid, roles=roles)


def _quota_owner(user_oid: str, kind: str) -> str:
    """额度行的归属：站点级 kind 记在哨兵行上，用户级 kind 记在用户自己身上。

    ``site_consume`` 就是这么记账的（``SHARED_OWNER_OID``）。管理端设额若仍写
    目标用户的行，管理员以为调了站点额度，实际只造出一条**永远不会被查询**的
    孤儿记录——``site_consume`` 依然读哨兵行，额度一点没变。
    """
    return SHARED_OWNER_OID if kind in SITE_KINDS else user_oid


async def set_user_limit(user_oid: str, kind: object, limit_count: object) -> dict:
    """设置某能力的月上限；已用额度不受影响（调上限 ≠ 重置用量）。

    ``ocr_<engine>`` 这类站点 kind 写到站点行（见 :func:`_quota_owner`），响应里
    的 ``kind`` 仍是站点 kind：调用方传什么就回什么，不暴露内部归属。
    """
    target_kind = check_kind(kind)
    target_limit = check_limit(limit_count)
    period = period_now()
    repo = backends.get_ai_quota_repo()
    owner = _quota_owner(user_oid, target_kind)
    await repo.set_limit(owner, period, target_kind, target_limit)
    row = await repo.get(owner, period, target_kind)
    used, limit = _row_values(row, target_kind)
    return _entry(period, target_kind, used, limit)


async def reset_used(user_oid: str, kind: object) -> dict:
    """把某能力当月已用量清零，保留上限。

    行不存在时仓储返回 0（幂等）：用户本月还没用过，重置本来就已是目标状态，
    回默认上限下的空快照即可，不必为此建行。
    """
    target_kind = check_kind(kind)
    period = period_now()
    repo = backends.get_ai_quota_repo()
    owner = _quota_owner(user_oid, target_kind)
    await repo.reset_used(owner, period, target_kind)
    row = await repo.get(owner, period, target_kind)
    used, limit = _row_values(row, target_kind)
    return _entry(period, target_kind, used, limit)



# ---------------------------------------------------------------------------
# 站点级（平台出资）OCR 额度
# ---------------------------------------------------------------------------

# ``ocr_`` 是 V026 放宽后的 kind 前缀：``ck_ai_quota_kind`` 现在是
# ``af`` 或 ``ocr_*``（V051 起用户侧只剩 ``af``，裸 ``ocr`` 已归并）。站点级额度
# 按**引擎**分开计，走的是 ``ocr_<engine_kind>`` 这一族，与用户自己的 ``af``
# 额度互不挤占。
SITE_KIND_PREFIX = "ocr_"

# 白名单：只有注册表里的引擎能成为站点级 kind。收成常量而不是现算，是为了让
# 「有人加了个新引擎」与「额度口径跟着变」这两件事在 review 时看得见。
SITE_KINDS: tuple[str, ...] = tuple(f"{SITE_KIND_PREFIX}{kind}" for kind in ENGINE_KINDS)


def site_kind(engine_kind: object) -> str:
    """引擎 kind → 站点级额度 kind（``tencent`` → ``ocr_tencent``）。

    非白名单一律拒：拼错的 kind 会让额度记到一个永远不会被查询的行上，等于
    「没扣」，而且不会有任何报错。
    """
    if not isinstance(engine_kind, str) or engine_kind not in ENGINE_KINDS:
        raise QuotaError(
            "AI_QUOTA_BAD_KIND",
            f"engine_kind must be one of: {', '.join(ENGINE_KINDS)}",
        )
    return f"{SITE_KIND_PREFIX}{engine_kind}"


async def site_consume(
    engine_kind: str, amount: int = 1
) -> tuple[bool, int, int]:
    """扣一次站点级 OCR 额度，返回 ``(allowed, used, limit)``。

    归属是 :data:`SHARED_OWNER_OID`（24 个 0 的哨兵）：站点额度不属于任何用户，
    但也不能用 NULL（唯一索引对 NULL 不生效，会退化成多行）。真正的原子性仍在
    仓储的单语句条件 UPDATE 里，这里只是把「谁的额度」和「哪种 kind」定下来。
    """
    return await consume(SHARED_OWNER_OID, site_kind(engine_kind), int(amount))


async def site_refund(engine_kind: str, units: int = 1) -> int:
    """退还一次站点级 OCR 额度，返回受影响行数。

    只用于**补偿**「站点额度已扣、用户额度竞态失败」这一条路径：入队先占站点
    额度再扣用户额度，后者失败时如果不退，这一次就白扣了平台的钱。识别失败
    （上游可能已经计费）**不**退——那笔成本确实发生了。

    ``used`` 不足时归零而不是报错：表上有 ``used >= 0`` 的 CHECK，宁可少退也
    不能让补偿本身变成一个 500。
    """
    if int(units) <= 0:
        return 0
    return await backends.get_ai_quota_repo().refund(
        SHARED_OWNER_OID, period_now(), site_kind(engine_kind), int(units)
    )


__all__ = [
    "KINDS",
    "SITE_KIND_PREFIX",
    "SITE_KINDS",
    "QuotaError",
    "check_kind",
    "check_limit",
    "default_limit_for",
    "period_now",
    "peek",
    "consume",
    "snapshot",
    "admin_snapshot",
    "set_user_limit",
    "reset_used",
    "site_kind",
    "site_consume",
    "site_refund",
]

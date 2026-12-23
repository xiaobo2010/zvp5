"""agent 工具的数据层（共享查询实现）。

这一层是**纯数据**：不判权限、不判计费、不拼 OpenAI 消息。权限在
``services.agent.tools`` 的注册表里（能力限制在工具定义层，而不是靠 prompt），
循环与计费在 ``services.agent.executor``，写操作的提案在
``services.agent.proposal``。唯一的例外是活动域两个写操作成功后追加的审计辅助路径
（:func:`_audit_member_write`）：它是「已落库」的补记，失败不影响业务结论。

为什么把查询逻辑单独放这里而不是直接让工具调用路由函数：REST 端点与 agent
工具必须回答**同一份数据**。两边各写一遍「怎么查活动、怎么投影字段」，第一周
看起来等价，第一次改投影就会漂移——而「agent 说的和页面显示的不一样」是最难
排查的一类问题。所以路由层只保留权限判定与 HTTP 外壳，核心逻辑全部在这里。

``AgentError`` 定义在本模块（包内最底层，无环依赖）：它是整个
``services.agent`` 的可预期错误类型，路由层把它翻译成 HTTP 状态码。
"""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timezone
from decimal import Decimal

from db import backends, cache
from db.ids import InvalidOid, is_valid_oid, normalize_oid
from db.oracle.session import session_scope
from util.activity_statistics import describe_durations, to_mcp_statistics
from util.ban import ban_is_active
from util.calculate import calculate_user_time
from util.dual_auth import audit_system_op
from util.user import user_profile
from util.validation import (
    validate_activity_description,
    validate_activity_name,
    validate_activity_place,
)

_logger = logging.getLogger(__name__)

ACTIVITY_TYPES = ("on-campus", "off-campus", "social-practice", "hybrid")

# 共享投影：字段集与顺序沿用历史对外契约（原 MCP 客户端按这套键读），
# 抽到共享层时逐字保留；常量名保留 MCP_ 前缀只为少动调用点。
MCP_ACTIVITY_KEYS = (
    "_id",
    "name",
    "description",
    "type",
    "date",
    "location",
    "duration",
    "status",
    "creator",
    "createdAt",
    "updatedAt",
)

MCP_ACTIVITY_DETAIL_KEYS = (
    "name",
    "description",
    "type",
    "date",
    "location",
    "duration",
    "status",
    "creator",
    "createdAt",
    "updatedAt",
)

# 写工具的成员状态封闭集合（与 ``activities_router.PutMemberStatus`` 同值）。
MEMBER_STATUSES = ("effective", "pending", "refused")

#: 审核动作只允许「通过 / 驳回」——``pending`` 不是一次审核的结果。
REVIEW_STATUSES = ("effective", "refused")

#: 账号角色白名单（与 ``users_router.AllowedRole`` 同值），只用于只读检索的
#: 角色过滤；本模块**不提供**角色写入/建号能力（见 tools_domain 的说明）。
ROLE_WHITELIST = ("student", "secretary", "department", "admin")

_STATUS_LABELS = {"effective": "生效", "pending": "待审核", "refused": "已驳回"}


class AgentError(Exception):
    """``services.agent`` 的可预期错误；路由层按 ``status_code`` 回协议体。

    ``retry_after`` 非空时进 ``Retry-After`` 头（频控），``headers`` 用于额度类
    错误把「已用 / 上限」带回去，与 ``/v1/chat/completions`` 的 429 同款。
    """

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        *,
        retry_after: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retry_after = retry_after
        self.headers = dict(headers or {})


def to_json_text(value: object) -> str:
    """工具结果 → 给模型看的 JSON 文本（datetime / Decimal 转字符串）。

    上游拿到的必须是可解析的 JSON：``json.dumps`` 遇到 ``datetime`` 会直接抛，
    而这种失败发生在「工具已经查成功了」之后，看起来像工具坏了。
    """

    def _default(item: object) -> str:
        if isinstance(item, (datetime, date)):
            return item.isoformat()
        if isinstance(item, Decimal):
            return str(item)
        return str(item)

    return json.dumps(value, ensure_ascii=False, default=_default)


def _project(row: dict, keys: tuple[str, ...]) -> dict:
    return {key: row[key] for key in keys if key in row}


# ---------------------------------------------------------------------------
# 活动（原 MCP 端点与 agent 工具的核心逻辑）
# ---------------------------------------------------------------------------


def normalize_activity_types(activity_type: object) -> list[str]:
    """``all`` / 空 / 非法 → 全类型；逗号分隔的合法子集原样保留。

    与原 MCP 端点的实现逐字一致：过滤值写错时**回退到全量**而不是
    返回空页——「筛出来是空的」与「条件写错了」长得一模一样，回退更容易发现。
    """
    if not isinstance(activity_type, str) or activity_type in ("", "all"):
        return list(ACTIVITY_TYPES)
    target = [item for item in activity_type.split(",") if item in ACTIVITY_TYPES]
    return target or list(ACTIVITY_TYPES)


ACTIVITY_STATUSES = ("pending", "effective", "refused")


async def list_activities(
    *,
    page: int = 1,
    perpage: int = 10,
    search: str = "",
    activity_type: str = "all",
    status: str | None = None,
    sort: str = "_id",
    asc: bool = False,
) -> dict:
    """一页活动（MCP 投影）+ 分页信息。"""
    safe_page = max(1, int(page))
    safe_perpage = max(1, int(perpage))
    wanted_status = str(status or "").strip().lower() or None
    if wanted_status is not None and wanted_status not in ACTIVITY_STATUSES:
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT",
            f"status must be one of: {', '.join(ACTIVITY_STATUSES)}",
            400,
        )
    rows, count = await backends.get_activities_repo().list_raw(
        search=search,
        atypes=normalize_activity_types(activity_type),
        status=wanted_status,
        sort=sort,
        asc=asc,
        page=safe_page,
        size=safe_perpage,
    )
    return {
        "activities": [_project(row, MCP_ACTIVITY_KEYS) for row in rows],
        "filters": {
            "search": str(search or "").strip() or None,
            "activity_type": activity_type,
            "status": wanted_status,
            "sort": sort,
            "asc": bool(asc),
        },
        "pagination": {
            "total": count,
            "page": safe_page,
            "perpage": safe_perpage,
            "totalPages": (count + safe_perpage - 1) // safe_perpage,
        },
    }


async def search_activities(*, query: str, limit: int = 10) -> dict:
    """按关键词找活动（agent 的入口工具）：复用列表查询，投影与 MCP 同形。"""
    return await list_activities(
        page=1, perpage=limit, search=query, activity_type="all", sort="_id", asc=False
    )


async def get_activity_detail(
    activity_id: str, *, include_statistics: bool = False
) -> dict:
    """单个活动详情 + 成员数。

    活动不存在时抛 :class:`AgentError`（404）：MCP 端点需要的是 HTTP 语义，
    共享层给错误码，路由层决定怎么回。
    """
    oid = _oid_arg(activity_id, "activity_id")
    activity = await backends.get_activities_repo().get(oid)
    if not activity:
        raise AgentError("AI_AGENT_NOT_FOUND", "activity not found", 404)
    data = _project(
        activity,
        MCP_ACTIVITY_DETAIL_KEYS
        + ("place", "appointee", "approver", "origin", "creator_name"),
    )
    data["id"] = oid
    data["members_count"] = await backends.get_members_repo().count_for_activity(oid)
    if include_statistics:
        data["statistics"] = await activity_statistics(oid)
    return data


async def activity_statistics(
    activity_id: str, *, include_mode_breakdown: bool = False
) -> dict:
    """活动的时长统计（MCP 契约：``total_members`` / 均值 / 中位数 / …）。"""
    oid = _oid_arg(activity_id, "activity_id")
    if not await backends.get_activities_repo().get(oid):
        raise AgentError("AI_AGENT_NOT_FOUND", "activity not found", 404)

    # 与时长重建口径一致：只有 effective 的成员计数（pending/refused 不算）。
    members = await backends.get_members_repo().list_by_activity(
        oid, status="effective"
    )
    if not members:
        return {"total_members": 0, "statistics": None, "by_mode": {}}

    distribution = describe_durations([float(member["duration"]) for member in members])
    if distribution is None:
        return {"total_members": 0, "statistics": None, "by_mode": {}}
    payload = to_mcp_statistics(distribution)
    if include_mode_breakdown:
        modes: dict[str, list[float]] = {}
        for member in members:
            mode = str(member.get("mode") or "(none)")
            modes.setdefault(mode, []).append(float(member["duration"]))
        payload["by_mode"] = {
            mode: to_mcp_statistics(describe_durations(values))
            for mode, values in sorted(modes.items())
            if describe_durations(values) is not None
        }
    return payload


async def activity_types_summary() -> dict:
    """按活动类型聚合的条数与状态分布。"""
    summary: dict[str, dict] = {}
    total = 0
    for result in await backends.get_activities_repo().types_summary():
        count = result["count"]
        total += count
        summary[result["type"]] = {
            "count": count,
            "status_breakdown": result.get("status_breakdown", {}),
        }
    return {"total_activities": total, "by_type": summary}


async def list_activity_members(
    *,
    activity_id: str,
    page: int = 1,
    perpage: int = 10,
    search: str = "",
    sort: str = "_id",
    asc: bool = True,
) -> dict:
    """活动的成员名单（与 ``GET /api/v1/activities/{id}/members`` 同形）。

    ``search`` 先按姓名/学号把用户缩成 oid 集合，再按 oid 过滤成员——与路由层
    完全相同的两步查询；不这么做就得在成员表上 join 用户表，而仓储没有那条语句。
    """
    oid = _oid_arg(activity_id, "activity_id")
    if not await backends.get_activities_repo().get(oid):
        raise AgentError("AI_AGENT_NOT_FOUND", "activity not found", 404)

    keyword = (search or "").strip()
    if keyword:
        searched_users = await backends.get_users_repo().list_by_name_or_id(keyword)
        member_ids: list[str] | None = [str(item["_id"]) for item in searched_users]
    else:
        member_ids = None

    members, count = await backends.get_members_repo().list_raw(
        oid,
        member_oids=member_ids,
        sort=sort,
        asc=asc,
        page=page,
        size=perpage,
    )
    return {
        "members": members,
        "total": count,
        "page": page,
        "perpage": perpage,
    }


# ---------------------------------------------------------------------------
# 用户 / 分组
# ---------------------------------------------------------------------------


async def user_volunteer_time(
    user_id: str,
    *,
    date_start: str | None = None,
    date_end: str | None = None,
    attach_description: bool = False,
) -> dict:
    """某用户的义工时长（缓存口径，与 ``GET /api/v1/users/{id}/time`` 一致）。"""
    start = _parse_moment(date_start, "date_start") if date_start else None
    end = _parse_moment(date_end, "date_end") if date_end else None
    if start is not None and end is not None and start > end:
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT", "date_start must be earlier than date_end", 400
        )
    return await calculate_user_time(
        _oid_arg(user_id, "user_id"),
        date_start=start,
        date_end=end,
        allow_cache=True,
        attach_description=bool(attach_description),
    )


async def user_activities(
    *,
    user_id: str,
    page: int = 1,
    perpage: int = 10,
    search: str = "",
    sort: str = "_id",
    asc: bool = False,
) -> dict:
    """某用户参与的活动 + 他自己的那行成员记录（``mine``）。"""
    oid = _oid_arg(user_id, "user_id")
    rows, total = await backends.get_members_repo().list_for_user_activities(
        oid, str(search or "").strip(), str(sort or "_id"), bool(asc), int(page), int(perpage)
    )
    activities: list[dict] = []
    for row in rows:
        activity = row["activity"]
        if activity is None:
            # 活动被删了但成员行还在：跳过而不是创建一个空活动（与路由层一致）。
            continue
        mine = row["member"]
        mine.pop("activity", None)
        mine["_id"] = str(mine["_id"])
        activity["mine"] = mine
        activity["_id"] = str(activity["_id"])
        activities.append(activity)
    return {
        "page": page,
        "perpage": perpage,
        "total": total,
        "filters": {"search": str(search or "").strip() or None, "sort": sort, "asc": bool(asc)},
        "activities": activities,
    }


async def list_groups(
    *,
    page: int = 1,
    size: int = 10,
    include_permission: bool = True,
    search: str = "",
    group_type: str = "all",
) -> dict:
    """班级（+ 权限组）列表。

    ``include_permission=False`` 时只回班级：与 ``GET /api/v1/groups`` 对无特权
    调用方的降级行为一致——不报 403，只是不给权限组清单。由调用方按角色决定。
    """
    wanted_type = str(group_type or "all").strip().lower()
    if wanted_type not in ("all", "class", "permission"):
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT",
            "group_type must be one of: all, class, permission",
            400,
        )
    keyword = str(search or "").strip().lower()
    repo = backends.get_groups_repo()
    permission_groups = await repo.list_permission_groups("")
    permission_ids = {str(group["_id"]) for group in permission_groups}

    rows: list[dict] = []
    class_groups, _total = await repo.list_classes("", 1, _CLASS_LIST_CAP)
    for group in class_groups:
        if str(group["_id"]) in permission_ids:
            continue
        rows.append({"_id": str(group["_id"]), "name": group["name"], "type": "class"})

    if include_permission:
        for group in permission_groups:
            rows.append(
                {
                    "_id": str(group["_id"]),
                    "name": group["name"],
                    "type": "permission",
                    "permissions": group.get("permissions", []),
                }
            )

    if wanted_type != "all":
        rows = [group for group in rows if group["type"] == wanted_type]
    if keyword:
        rows = [group for group in rows if keyword in str(group["name"]).lower()]
    rows.sort(key=lambda group: group["name"])
    total = len(rows)
    start = (int(page) - 1) * int(size)
    return {
        "kind": "groups",
        "page": int(page),
        "size": int(size),
        "total": total,
        "filters": {"search": keyword or None, "group_type": wanted_type},
        "groups": rows[start : start + int(size)],
    }


# 与 ``routers/groups_router._CLASS_LIST_CAP`` / ``db.repos.oracle.groups._CLASS_LIST_CAP``
# 同值：路由层先按上限取一页班级再在内存里合并权限组，共享层沿用这个上限。
_CLASS_LIST_CAP = 1000


# ---------------------------------------------------------------------------
# 写操作（只在用户确认提案后执行）
# ---------------------------------------------------------------------------


async def _load_membership(activity_id: str, member_id: str) -> tuple[dict, dict]:
    """取 (活动, 成员行)，并确认成员行真的属于路径上的活动。

    归属校验与 ``activities_router`` 的成员状态/时长端点同口径：不确认归属，
    任意活动 id 就能改到别人活动的成员。``member_id`` 是成员行 oid（session id），
    不是用户 oid —— 与 REST 路径参数同义。
    """
    act_oid = _oid_arg(activity_id, "activity_id")
    mem_oid = _oid_arg(member_id, "member_id")
    activity = await backends.get_activities_repo().get(act_oid)
    if not activity:
        raise AgentError("AI_AGENT_NOT_FOUND", "activity not found", 404)

    member = await backends.get_members_repo().get_by_oid(mem_oid)
    if not member:
        raise AgentError("AI_AGENT_NOT_FOUND", "activity member not found", 404)
    if str(member["activity"]) != act_oid:
        # 不泄露真实归属：与 REST 同款「查不到」。
        raise AgentError("AI_AGENT_NOT_FOUND", "activity member not found", 404)
    return activity, member


async def _refresh_member_time(member_oid: str) -> None:
    """时长缓存重算（``allow_cache=False`` 会把结果写回库里）。

    重算失败不改结论：成员行已经更新了，缓存旧值最多让「我的时长」晚几分钟
    才反映这次改动 —— 与两个 REST 端点同样「只记 warning」。
    """
    try:
        await calculate_user_time(member_oid, allow_cache=False)
    except Exception:  # noqa: BLE001 - 缓存重算失败不影响已完成的写
        _logger.warning(
            "成员 %s 审核/改时长后重算时长失败，保留缓存旧值", member_oid, exc_info=True
        )


# 活动域写操作的审计 ltype 沿用 REST 端点（``activities_router``）的既有取值，
# 这样日志页按 ltype 过滤时，agent 改的时长/状态与人工操作落在同一栏。
AUDIT_TYPE_MEMBER_DURATION = "activity_member_update"
AUDIT_TYPE_MEMBER_REVIEW = "activity_member_review"


# 本层两个写函数的 ``user`` 参数是**可选**的：``tools.py`` 现有实现只把
# (activity, member) 传下来，没有转传 user。审计需要「是谁」，所以由调用 impl 的
# 那一层（``executor`` / ``proposal``）用 ContextVar 把操作者传进来，缺参时使用后备值；
# 两者都没有（脚本直调）时 operator 为空，日志里不会冒出别人的 oid。
# 与 ``util.object_id.log_level_floor`` 同款做法。
_OPERATOR: ContextVar[dict | None] = ContextVar("zvms_agent_operator", default=None)


@contextmanager
def operator_context(user: dict | None):
    """在 ``with`` 范围内把当前操作者暴露给数据层（嵌套安全，退出即还原）。"""
    token = _OPERATOR.set(user)
    try:
        yield
    finally:
        _OPERATOR.reset(token)


async def _audit_member_write(
    user: dict | None, action: str, detail: str, log_type: str
) -> None:
    """写操作落库后补一条系统审计（独立辅助路径：失败只记 warning，不改结论）。"""
    operator = user or _OPERATOR.get() or {}
    try:
        await audit_system_op(
            str(operator.get("id") or ""),
            action=action,
            detail=detail[:500],
            log_type=log_type,
        )
    except Exception:  # noqa: BLE001 - 审计是独立辅助路径，写失败不改变业务结论
        _logger.warning("agent %s audit write failed", action, exc_info=True)


async def apply_member_duration(
    *, activity_id: str, member_id: str, duration: float, user: dict | None = None
) -> dict:
    """设定成员的时长（小时，非负）。

    计数模式（``mode``）沿用成员行上已有的值：工具只暴露「改时长」一件事，
    改模式是另一条语义（会改变时长归入哪一类），不在这里一并处理。活动类型与
    mode 的一致性校验保留（``hybrid`` 之外必须相等），与 REST 端点同口径。
    """
    try:
        value = float(duration)
    except (TypeError, ValueError):
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT", "duration must be a number", 400
        ) from None
    if value < 0:
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT", "duration must not be negative", 400
        )

    activity, member = await _load_membership(activity_id, member_id)
    activity_type = activity.get("type")
    mode = member.get("mode")
    if activity_type and activity_type != "hybrid" and activity_type != mode:
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT",
            "activity type and member mode do not match",
            400,
        )

    await backends.get_members_repo().update_fields(
        member_id, {"duration": value, "mode": mode}
    )
    await _refresh_member_time(str(member["member"]))
    await _audit_member_write(
        user,
        "agent_member_duration",
        f"activity={activity_id} member={member_id} duration={value}",
        AUDIT_TYPE_MEMBER_DURATION,
    )
    return {
        "id": member_id,
        "activity_id": activity_id,
        "duration": value,
        "mode": mode,
    }


async def apply_member_status(
    *, activity_id: str, member_id: str, status: str, user: dict | None = None
) -> dict:
    """审核成员的参与状态（effective / pending / refused）。"""
    if status not in MEMBER_STATUSES:
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT",
            f"status must be one of: {', '.join(MEMBER_STATUSES)}",
            400,
        )

    _activity, member = await _load_membership(activity_id, member_id)
    if status == member.get("status"):
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT", "activity member status is not changed", 400
        )

    await backends.get_members_repo().update_fields(member_id, {"status": status})
    await _refresh_member_time(str(member["member"]))
    await _audit_member_write(
        user,
        "agent_member_status",
        f"activity={activity_id} member={member_id} status={status}",
        AUDIT_TYPE_MEMBER_REVIEW,
    )
    return {
        "id": member_id,
        "activity_id": activity_id,
        "status": status,
        "label": _STATUS_LABELS.get(status, status),
    }


# ---------------------------------------------------------------------------
# 义工管理专用写工具的数据层
#
# 与通用 ``db_update`` 的根本差别：**身份字段只能由服务端派生**。活动创建人、
# 负责人、审核人都取当前操作者（``user["id"]``），工具没有接受这些字段的参数，
# 模型即使想伪造也无处可传。写入复用活动域既有仓储与校验函数（``validate_*``、
# ``repo.create`` / ``repo.cas_status``），不重写活动生命周期规则。
# ---------------------------------------------------------------------------

_AUDIT_ACTIVITY_CREATE = "activity_create"
_AUDIT_ACTIVITY_UPDATE = "activity_update"


def _oid_arg(value: object, name: str) -> str:
    """24 位 hex oid → 小写；非法报 400（工具层不抛 ``HTTPException``）。"""
    text = str(value or "").strip()
    try:
        return normalize_oid(text)
    except InvalidOid:
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT", f"{name} must be a 24-char hex oid", 400
        ) from None


def _parse_moment(value: object, name: str) -> datetime:
    """ISO-8601 字符串/``datetime`` → 朴素本地时间；非法报 400。"""
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value or "").strip()
        if not text:
            raise AgentError(
                "AI_AGENT_BAD_ARGUMENT", f"{name} is required (ISO-8601)", 400
            )
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            raise AgentError(
                "AI_AGENT_BAD_ARGUMENT",
                f"{name} must be an ISO-8601 timestamp (e.g. 2026-01-31T12:00:00)",
                400,
            ) from None
    # 项目约定朴素时间（与 db_content._coerce_value 同口径）：带偏移的输入按
    # UTC 归一成 naive，避免驱动按会话时区二次换算。
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


async def _invalidate_activity_cache(activity_id: str) -> None:
    """提交后失效活动详情缓存与活动 epoch。

    为什么这里要手动做：``review_activity`` 在**调用方事务**里使用仓储
    （``get_for_update`` 要求 caller-owned session），此时 ``CachedActivitiesRepo``
    的 ``_use_cache`` 为 False，它新增的 ``cas_status`` 失效分支**刻意不执行**
    ——事务提交前删 key 会让读路径把旧值重新灌回缓存。所以失效必须等到
    ``session_scope`` 提交之后再补，key 形态与
    ``db.cached_repos._k("activity", oid)``（``zvms:activity:<oid>``）一致。

    缓存不可用时这些调用是 no-op；失败只记 warning，不改已完成的业务结论。
    """
    try:
        await cache.forget(f"{cache.NS}:activity:{normalize_oid(activity_id)}")
        await cache.bump_epoch("activities")
    except Exception:  # noqa: BLE001 - 缓存失效是独立辅助操作
        _logger.warning(
            "活动 %s 审核后失效缓存失败，保留旧值至 TTL", activity_id, exc_info=True
        )


async def create_activity(
    user: dict,
    *,
    name: str,
    description: str,
    activity_type: str,
    date_value: object,
    place: str = "",
) -> dict:
    """建活动（``status=pending``）。创建人/负责人由服务端派生为当前操作者。"""
    if activity_type not in ACTIVITY_TYPES:
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT",
            f"type must be one of: {', '.join(ACTIVITY_TYPES)}",
            400,
        )
    clean_place = str(place or "")
    for validator, value in (
        (validate_activity_name, name),
        (validate_activity_description, description),
        (validate_activity_place, clean_place),
    ):
        valid, reason = validator(value)
        if not valid:
            raise AgentError("AI_AGENT_BAD_ARGUMENT", reason, 400)

    when = _parse_moment(date_value, "date_value")
    creator = str(user.get("id") or "")
    if not creator:
        raise AgentError("AI_AGENT_FORBIDDEN", "actor is required", 403)

    async with session_scope() as session:
        async with session.begin():
            repo = backends.get_activities_repo(session)
            oid = await repo.create(
                name,
                description,
                activity_type,
                creator,
                creator,
                "activities",
                when,
            )
            if clean_place:
                await repo.update(oid, {"place": clean_place})

    await _audit_member_write(
        user,
        "agent_activity_create",
        f"activity={oid} name={name} type={activity_type} creator={creator}",
        _AUDIT_ACTIVITY_CREATE,
    )
    return {
        "id": str(oid),
        "name": name,
        "type": activity_type,
        "date": when.isoformat(),
        "status": "pending",
        "creator": creator,
        "appointee": creator,
        "place": clean_place,
    }


async def update_activity_info(
    user: dict, *, activity_id: str, name: str, description: str
) -> dict:
    """改活动名称/描述（与 ``PUT /activities/{id}/info`` 同字段集）。

    只接受 name/description：创建人、审核人、状态都不在参数里，避免把“改信息”
    变成改写归属的入口。
    """
    oid = _oid_arg(activity_id, "activity_id")
    for validator, value in (
        (validate_activity_name, name),
        (validate_activity_description, description),
    ):
        valid, reason = validator(value)
        if not valid:
            raise AgentError("AI_AGENT_BAD_ARGUMENT", reason, 400)

    repo = backends.get_activities_repo()
    if await repo.get(oid) is None:
        raise AgentError("AI_AGENT_NOT_FOUND", "activity not found", 404)
    await repo.update(
        oid, {"name": name, "description": description, "updatedAt": datetime.now()}
    )
    await _audit_member_write(
        user,
        "agent_activity_update",
        f"activity={oid} name={name}",
        _AUDIT_ACTIVITY_UPDATE,
    )
    return {"id": oid, "name": name, "description": description}


def _schedule_activity_time_refresh(activity_id: str) -> None:
    """审核成功后重算受影响成员的时长（与 REST 审核端点同一实现）。

    局部导入 ``routers.activities_router``：它是这条业务逻辑的唯一实现，但 router
    层会 import 整个应用依赖链，放在模块顶层会把工具注册拖进 Web 层（且形成环）。
    失败只记 warning——审核已提交，缓存旧值最多等到每日全量。
    """
    try:
        from routers.activities_router import _schedule_user_time_refresh

        _schedule_user_time_refresh(activity_id)
    except Exception:  # noqa: BLE001 - 重算是独立辅助操作
        _logger.warning(
            "活动 %s 审核后调度时长重算失败，保留缓存旧值", activity_id, exc_info=True
        )


async def review_activity(
    user: dict, *, activity_id: str, status: str
) -> dict:
    """审核活动：``pending → effective/refused``，审核人由服务端写为当前操作者。

    与 REST 审核端点（``routers/activities_router.modify_activity_status_v2``）
    共用同一套业务规则，只是把边界收得更紧：

    * 权限已全量放开：只确认当前用户行存在且未封禁，不按角色否决；
    * Agent **只审核 ``pending``**：提案生成后状态若被他人推进，确认时直接 409，
      不会用旧提案把已生效的活动改成别的状态（不静默覆盖）；
    * 读在 ``get_for_update`` 行锁内完成，写用期望状态 CAS，提交后再失效缓存并
      调度时长重算。
    """
    oid = _oid_arg(activity_id, "activity_id")
    if status not in REVIEW_STATUSES:
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT",
            f"status must be one of: {', '.join(REVIEW_STATUSES)}",
            400,
        )
    actor = str(user.get("id") or "")
    if not actor:
        raise AgentError("AI_AGENT_FORBIDDEN", "actor is required", 403)

    async with session_scope() as session:
        async with session.begin():
            repo = backends.get_activities_repo(session)
            current = await repo.get_for_update(oid)
            if current is None:
                raise AgentError("AI_AGENT_NOT_FOUND", "activity not found", 404)

            # 工具权限已全量放开：只确认操作者账号仍存在且未封禁，不再按角色否决。
            actor_row = await backends.get_users_repo(session).get_by_oid(actor)
            if actor_row is None:
                raise AgentError("AI_AGENT_FORBIDDEN", "权限不足", 403)
            if ban_is_active(actor_row):
                raise AgentError("USER_BANNED", "当前账号处于封禁状态", 403)

            expected = str(current.get("status") or "")
            if expected != "pending":
                # Agent 不做“推翻已生效审核”的动作：那需要人工在工作台确认。
                raise AgentError(
                    "AI_AGENT_CONFLICT",
                    "only pending activities can be reviewed by the agent; "
                    "refresh and handle it manually",
                    409,
                )
            fields: dict[str, object] = {
                "status": status,
                "updatedAt": datetime.now(),
                # 审核人 = 当前操作者。模型没有 approver 参数，伪造不了。
                "approver": actor,
            }
            changed = await repo.cas_status(oid, expected, fields)
            if not changed:
                raise AgentError(
                    "AI_AGENT_CONFLICT",
                    "activity status was modified by someone else; refresh and retry",
                    409,
                )

    # 事务里用的是 use_cache=False 的仓储实例：失效与重算都必须落在提交之后。
    await _invalidate_activity_cache(oid)
    _schedule_activity_time_refresh(oid)
    await _audit_member_write(
        user,
        "agent_activity_review",
        f"activity={oid} {expected}->{status}",
        _AUDIT_ACTIVITY_UPDATE,
    )
    return {"id": oid, "status": status, "label": _STATUS_LABELS.get(status, status)}


async def resolve_user(value: object) -> dict:
    """用户 oid 或学号 → 用户行；空 400、查不到 404（不编造空用户）。"""
    text = str(value or "").strip()
    if not text:
        raise AgentError("AI_AGENT_BAD_ARGUMENT", "user must not be empty", 400)
    repo = backends.get_users_repo()
    row = await repo.get_by_oid(text) if is_valid_oid(text) else None
    if row is None:
        row = await repo.find_by_business_id(text)
    if row is None:
        raise AgentError("AI_AGENT_NOT_FOUND", "user not found", 404)
    return row


async def set_user_class(
    user: dict, *, target: object, class_id: str = ""
) -> dict:
    """把用户移入班级；``class_id`` 为空 = 移出当前班级。

    这是**唯一新增的账号写能力**：不碰角色、密码、学号，也不改任何权限位；与
    ``POST/DELETE /groups/{id}/users/{uid}`` 同一仓储调用与同一管理者口径
    （admin/department）。班级变更影响的是“同班可见”的读范围，不是提权。
    """
    row = await resolve_user(target)
    target_oid = str(row.get("_id") or "")
    previous = str(row.get("class_id") or "") or None

    new_class: str | None = None
    class_name: str | None = None
    if str(class_id or "").strip():
        new_class = _oid_arg(class_id, "class_id")
        groups = backends.get_groups_repo()
        if await groups.get_permission_group(new_class) is not None:
            raise AgentError("AI_AGENT_NOT_FOUND", "class not found", 404)
        group = await groups.get(new_class)
        if group is None:
            raise AgentError("AI_AGENT_NOT_FOUND", "class not found", 404)
        class_name = group.get("name")

    await backends.get_users_repo().set_class(target_oid, new_class)
    await _audit_member_write(
        user,
        "agent_user_set_class",
        f"user={target_oid} {previous or '-'}->{new_class or '-'}",
        "group_member_add" if new_class else "group_member_remove",
    )
    return {
        "oid": target_oid,
        "name": row.get("name"),
        "business_id": row.get("id"),
        "from_class": previous,
        "to_class": new_class,
        "class_name": class_name,
    }


async def search_users(
    user: dict,
    *,
    query: str = "",
    role: str = "",
    page: int = 1,
    size: int = 10,
) -> dict:
    """分页查用户（白名单投影）。

    权限镜像 ``GET /api/v1/users``：admin/department 可查；**按角色过滤只有 admin**。
    ``user_profile`` 只输出展示字段，``password`` / ``session_id`` 永不出现。
    """
    wanted_role = str(role or "").strip().lower()
    if wanted_role and wanted_role not in ROLE_WHITELIST:
        raise AgentError(
            "AI_AGENT_BAD_ARGUMENT",
            f"role must be one of: {', '.join(ROLE_WHITELIST)}",
            400,
        )
    page = max(1, int(page))
    size = max(1, min(int(size), 500))
    rows, total = await backends.get_users_repo().list_page(
        str(query or "").strip(), wanted_role, page, size
    )
    return {
        "users": [user_profile(row) for row in rows],
        "pagination": {"page": page, "size": size, "total": int(total or 0)},
    }


__all__ = [
    "ACTIVITY_STATUSES",
    "ACTIVITY_TYPES",
    "AgentError",
    "MEMBER_STATUSES",
    "REVIEW_STATUSES",
    "ROLE_WHITELIST",
    "activity_statistics",
    "activity_types_summary",
    "apply_member_duration",
    "apply_member_status",
    "create_activity",
    "get_activity_detail",
    "list_activities",
    "list_activity_members",
    "list_groups",
    "normalize_activity_types",
    "operator_context",
    "resolve_user",
    "review_activity",
    "search_activities",
    "search_users",
    "set_user_class",
    "to_json_text",
    "update_activity_info",
    "user_activities",
    "user_volunteer_time",
]

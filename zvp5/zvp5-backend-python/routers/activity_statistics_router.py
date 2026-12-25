from fastapi import APIRouter, Depends, HTTPException, Query
from db import backends
from db.oracle.session import session_scope
import asyncio

from util.activity_statistics import (
    MODE_ORDER,
    build_analysis_payload,
    empty_analysis_payload,
)
from util.object_id import get_current_user
from util.oid import validate_object_id
from util.permission.features import ensure_feature

router = APIRouter()


def _mode_members(members: list[dict], users: dict[str, dict]) -> dict[str, list[dict]]:
    """Roster per participation mode, assembled from rows already in memory.

    ``users`` is the narrow ``get_profiles_by_oids`` map the handler just read,
    so this adds no query. A membership whose profile is unknown is skipped
    rather than invented. Modes that carry no entry are omitted; the handler
    adds the field to every non-empty payload regardless, so the response shape
    never depends on the data it carries.
    """
    by_mode: dict[str, list[dict]] = {}
    for member in members:
        profile = users.get(str(member["member"]))
        if profile is None:
            continue
        name = profile.get("name")
        business_id = profile.get("id")
        # Explicit projection: even though the repository now uses a narrow
        # query, only these four fields may leave this boundary.
        by_mode.setdefault(member["mode"], []).append(
            {
                "_id": str(profile["_id"]),
                "id": str(business_id) if business_id else "",
                "name": name or "",
                "duration": float(member["duration"]),
            }
        )
    order = {mode: index for index, mode in enumerate(MODE_ORDER)}
    return {
        mode: by_mode[mode]
        for mode in sorted(by_mode, key=lambda mode: (order.get(mode, len(order)), mode))
    }


def _require_statistics_reader(user: dict) -> None:
    """Statistics are readable by 团支书及以上的角色 only."""
    if not ({"admin", "department", "secretary"} & set(user.get("per") or [])):
        raise HTTPException(status_code=403, detail="权限不足")
    # 角色策略校验：`activity.stats` 关闭时连团支书也读不到（默认值等价改造前）。
    ensure_feature(user, "activity.stats")


@router.get("/{activity_id}/analysis")
async def activity_issuance_analysis(
    activity_id: str,
    include_rosters: bool = Query(True),
    user=Depends(get_current_user),
):
    """
    Get the histogram, grouped and descriptive statistics of an activity by its ID.
    Only memberships with status ``effective`` are counted: the same population
    as the time rebuild uses, so the numbers agree with the rest of the system.
    The payload is a superset of the retired description/layers endpoints.

    Members are mapped to their class with a single narrow users read restricted
    to the oids the memberships actually reference (plus the groups repo's
    ``list_all`` class listing). An activity with no effective member answers
    the empty payload without those reads at all. The assembly itself lives in
    :func:`util.activity_statistics.build_analysis_payload`.

    ``include_rosters=false`` skips the per-mode roster field (``mode_members``)
    for callers that only need the aggregate statistics.

    :param activity_id: The ID of the activity
    :param include_rosters: Whether to include the per-mode member rosters
    :param user: Current user, used for authentication
    """
    _require_statistics_reader(user)
    activity_id = validate_object_id(activity_id)
    # The activity lookup gates everything below: a missing activity must 404
    # instead of returning the empty payload; an existing activity with no
    # effective member still answers the empty payload without touching
    # users/groups. Once the population is known, the two remaining reads are
    # independent of each other and run concurrently — the class listing on its
    # own session (a session cannot run two statements at once), the member
    # profiles on the session that already read the memberships.
    async with session_scope() as session:
        activity = await backends.get_activities_repo(session).get(activity_id)
        if not activity:
            raise HTTPException(status_code=404, detail="Activity not found")
        members = await backends.get_members_repo(session).list_by_activity(
            activity_id, status="effective"
        )
        if not members:
            return empty_analysis_payload()
        users, classes = await asyncio.gather(
            backends.get_users_repo(session).get_profiles_by_oids(
                [member["member"] for member in members]
            ),
            _all_classes(),
        )
    payload = build_analysis_payload(members, list(users.values()), classes)
    # Additive field, assembled from the memberships and profiles read above: no
    # extra query, and the six historical keys are untouched. Emitted on every
    # non-empty payload when requested so the shape never depends on the data —
    # the empty activity keeps `empty_analysis_payload()` exactly as before.
    if include_rosters:
        payload["mode_members"] = _mode_members(members, users)
    return payload


async def _all_classes() -> list[dict]:
    """``groups.list_all`` on its own session, for the concurrent read above."""
    async with session_scope() as session:
        return await backends.get_groups_repo(session).list_all()


def _grade_series(result: dict, key: str, grade: str):
    series = result.get(key)
    if not isinstance(series, dict) or grade not in series:
        raise HTTPException(status_code=404, detail="该年级暂无统计数据")
    return series[grade]


@router.get("/grades/{grade}/percentiles")
async def get_time_percentiles(grade: str, user=Depends(get_current_user)):
    """
    Get the percentiles of time for a specific grade.
    :param grade: The grade to get percentiles for
    :param user: Current user, used for authentication
    """
    _require_statistics_reader(user)
    result = await backends.get_stats_repo().get_indicators()
    if result is None:
        # If there are no indicators, return an empty dictionary
        return {}
    return _grade_series(result, "percentiles", grade)


@router.get("/grades/{grade}/indicators")
async def get_time_indicators(grade: str, user=Depends(get_current_user)):
    """
    Get the statistical indicators of time for a specific grade.
    :param grade: The grade to get indicators for
    :param user: Current user, used for authentication
    """
    _require_statistics_reader(user)
    result = await backends.get_stats_repo().get_indicators()
    if result is None:
        # If there are no indicators, return an empty dictionary
        return {}
    return _grade_series(result, "indicators", grade)

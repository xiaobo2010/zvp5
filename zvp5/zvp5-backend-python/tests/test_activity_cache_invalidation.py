"""Activities router cache invalidation timing (offline).

The cache proxy skips invalidation when a caller-owned session is passed
(``use_cache=False``), so the router must invalidate **after** ``session.begin()``
commits and must not invalidate on rollback. Covers create / update / delete /
add-member and verifies the next cached read sees the committed value.

    cd <repo root> && .venv/bin/python -m pytest tests/test_activity_cache_invalidation.py -q
"""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from copy import deepcopy
from types import SimpleNamespace

import pytest

from db import backends, cache
from db.cached_repos import CachedActivitiesRepo
from routers import activities_router as activities

ACTIVITY = "000000000000000000000010"
USER = "000000000000000000000001"
MANAGER = {"id": USER, "per": ["admin"]}


class FakeClient:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.calls = {"get": 0, "set": 0, "delete": 0, "incr": 0}

    async def get(self, key: str):
        self.calls["get"] += 1
        return self.data.get(key)

    async def set(self, key: str, value: str, px: int | None = None):
        self.calls["set"] += 1
        self.data[key] = value
        return True

    async def delete(self, *keys: str) -> int:
        self.calls["delete"] += 1
        removed = 0
        for key in keys:
            removed += 1 if self.data.pop(key, None) is not None else 0
        return removed

    async def incr(self, key: str) -> int:
        self.calls["incr"] += 1
        value = int(self.data.get(key, "0")) + 1
        self.data[key] = str(value)
        return value

    async def expire(self, key: str, ttl: int) -> bool:
        return True

    async def aclose(self) -> None:
        return None


class Store:
    def __init__(self) -> None:
        self.data = {
            "activities": {
                ACTIVITY: {
                    "_id": ACTIVITY,
                    "type": "on-campus",
                    "name": "旧活动",
                    "description": "说明",
                    "date": "2026-01-01T00:00:00",
                    "createdAt": "2026-01-01T00:00:00",
                    "updatedAt": "2026-01-01T00:00:00",
                    "appointee": USER,
                    "approver": "authority",
                    "creator": USER,
                    "status": "effective",
                    "place": "学校",
                    "origin": "labor",
                }
            },
            "members": [],
        }
        self.commits = 0
        self.fail_update = False
        self.fail_delete = False
        self.fail_add = False


class Session:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.pending: dict | None = None

    @property
    def data(self):
        if self.pending is None:
            self.pending = deepcopy(self.store.data)
        return self.pending

    @asynccontextmanager
    async def begin(self):
        try:
            yield
        except BaseException:
            self.pending = None
            raise
        else:
            if self.pending is not None:
                self.store.data = self.pending
                self.store.commits += 1
            self.pending = None


class ActivitiesInner:
    def __init__(self, store: Store, session: Session | None = None) -> None:
        self.store = store
        self.session = session

    def _data(self):
        return self.session.data if self.session is not None else self.store.data

    async def get(self, oid: str):
        doc = self._data()["activities"].get(oid)
        return deepcopy(doc) if doc else None

    async def get_for_update(self, oid: str):
        return await self.get(oid)

    async def create(self, name, description, atype, creator, appointee, origin, date):
        oid = "000000000000000000000099"
        self._data()["activities"][oid] = {
            "_id": oid,
            "type": atype,
            "name": name,
            "description": description,
            "date": "2026-01-01T00:00:00",
            "createdAt": "2026-01-01T00:00:00",
            "updatedAt": "2026-01-01T00:00:00",
            "appointee": appointee,
            "approver": "",
            "creator": creator,
            "status": "pending",
            "place": "",
            "origin": origin,
        }
        return oid

    async def update(self, oid: str, fields: dict) -> None:
        if self.store.fail_update:
            raise RuntimeError("update failed")
        self._data()["activities"][oid].update(fields)

    async def delete(self, oid: str) -> None:
        if self.store.fail_delete:
            raise RuntimeError("delete failed")
        self._data()["activities"].pop(oid, None)


class MembersInner:
    def __init__(self, store: Store, session: Session | None = None) -> None:
        self.store = store
        self.session = session

    def _rows(self):
        data = self.session.data if self.session is not None else self.store.data
        return data["members"]

    async def list_by_activity(self, activity_oid: str, status: str | None = None):
        return [dict(row) for row in self._rows() if row["activity"] == activity_oid]

    async def list_by_activity_and_members(self, activity_oid, member_oids):
        wanted = set(member_oids)
        return [
            dict(row)
            for row in self._rows()
            if row["activity"] == activity_oid and row["member"] in wanted
        ]

    async def update_durations_many(self, entries, *, delta=True):
        return None

    async def add_many(self, activity_oid, entries, status):
        if self.store.fail_add:
            raise RuntimeError("add failed")
        for oid, mode, duration in entries:
            self._rows().append(
                {
                    "_id": f"{oid}:{mode}",
                    "activity": activity_oid,
                    "member": oid,
                    "mode": mode,
                    "status": status,
                    "duration": duration,
                }
            )

    async def remove_for_activity(self, activity_oid: str):
        rows = self._rows()
        rows[:] = [row for row in rows if row["activity"] != activity_oid]

    async def count_for_activity(self, activity_oid: str, status=None) -> int:
        return len(
            [
                row
                for row in self._rows()
                if row["activity"] == activity_oid
                and (status is None or row["status"] == status)
            ]
        )


class UsersInner:
    async def get_names(self, oids):
        return {oid: f"用户{oid[-2:]}" for oid in oids}

    async def get_many_by_oids(self, oids):
        return {oid: {"_id": oid, "name": f"用户{oid[-2:]}"} for oid in oids}


class Log:
    def __init__(self) -> None:
        self.inserts = 0

    def with_text(self, text, *args, **kwargs):
        return self

    async def insert_log(self, session=None):
        self.inserts += 1


@pytest.fixture
def harness(monkeypatch):
    client = FakeClient()
    cache._install_client_for_tests(client)
    store = Store()
    state = SimpleNamespace(
        store=store,
        client=client,
        log=Log(),
        scheduled=[],
        refreshed=[],
    )

    @asynccontextmanager
    async def scope():
        yield Session(store)

    monkeypatch.setattr(activities, "session_scope", scope)
    monkeypatch.setattr(
        backends,
        "get_activities_repo",
        lambda session=None: CachedActivitiesRepo(
            ActivitiesInner(store, session), use_cache=session is None
        ),
    )
    monkeypatch.setattr(
        backends,
        "get_members_repo",
        lambda session=None: MembersInner(store, session),
    )
    monkeypatch.setattr(backends, "get_users_repo", lambda session=None: UsersInner())
    monkeypatch.setattr(activities, "_schedule_user_time_refresh", state.scheduled.append)

    async def refresh_members(member_ids, activity_id=None):
        state.refreshed.append((list(member_ids), activity_id))

    monkeypatch.setattr(activities, "_refresh_user_time_for_members", refresh_members)
    yield state
    cache._reset_for_tests()


async def _read(activity_id: str = ACTIVITY):
    result = await activities.get_activity_v2(activity_id, user=MANAGER)
    await asyncio.sleep(0)  # 让异步回填写完，避免测试里的竞态
    return result


@pytest.mark.asyncio
async def test_create_commit_invalidates_once_and_next_read_is_fresh(harness) -> None:
    payload = activities.Activity.model_validate(
        {
            "_id": "000000000000000000000099",
            "type": "on-campus",
            "name": "新活动",
            "description": "说明",
            "date": "2026-01-01T00:00:00",
            "createdAt": "2026-01-01T00:00:00",
            "updatedAt": "2026-01-01T00:00:00",
            "appointee": USER,
            "approver": "member",
            "creator": USER,
            "status": "pending",
            "place": "学校",
            "origin": "labor",
        }
    )

    response = await activities.create_activity_v2(payload, MANAGER, harness.log)

    assert response.status_code == 201
    assert harness.client.calls["incr"] == 1
    assert harness.client.data["zvms:epoch:activities"] == "1"
    new_oid = str(json.loads(response.body)["id"])
    body = await _read(new_oid)
    assert body["activity"]["name"] == "新活动"
    assert body["activity"]["place"] == "学校"


@pytest.mark.asyncio
async def test_create_rollback_does_not_invalidate(harness) -> None:
    harness.store.fail_update = True
    payload = activities.Activity.model_validate(
        {
            "_id": "000000000000000000000099",
            "type": "on-campus",
            "name": "新活动",
            "description": "说明",
            "date": "2026-01-01T00:00:00",
            "createdAt": "2026-01-01T00:00:00",
            "updatedAt": "2026-01-01T00:00:00",
            "appointee": USER,
            "approver": "member",
            "creator": USER,
            "status": "pending",
            "place": "学校",
            "origin": "labor",
        }
    )

    with pytest.raises(RuntimeError):
        await activities.create_activity_v2(payload, MANAGER, harness.log)

    assert harness.store.commits == 0
    assert harness.client.calls["incr"] == 0
    assert harness.client.calls["delete"] == 0


@pytest.mark.asyncio
async def test_update_commit_invalidates_cached_detail(harness) -> None:
    before = await _read()
    assert before["activity"]["name"] == "旧活动"

    await activities.update_activity_info(
        activities.UpdateActivityInfo(name="新名字", description="新说明"),
        ACTIVITY,
        MANAGER,
        harness.log,
    )

    after = await _read()
    assert after["activity"]["name"] == "新名字"
    assert after["activity"]["description"] == "新说明"


@pytest.mark.asyncio
async def test_delete_commit_invalidates_once_and_next_read_is_404(harness) -> None:
    before = await _read()
    assert before["activity"]["name"] == "旧活动"

    result = await activities.delete_activity_v2(ACTIVITY, MANAGER, harness.log)

    assert result == {"detail": "Activity deleted successfully"}
    assert harness.client.calls["incr"] == 1
    with pytest.raises(Exception) as failure:
        await _read()
    assert getattr(failure.value, "status_code", None) == 404


@pytest.mark.asyncio
async def test_delete_rollback_does_not_invalidate_and_keeps_cached_detail(harness) -> None:
    before = await _read()
    harness.store.fail_delete = True

    with pytest.raises(RuntimeError):
        await activities.delete_activity_v2(ACTIVITY, MANAGER, harness.log)

    assert harness.store.commits == 0
    assert harness.client.calls["incr"] == 0
    assert harness.client.calls["delete"] == 0
    still = await _read()
    assert still["activity"]["name"] == before["activity"]["name"]


@pytest.mark.asyncio
async def test_add_member_commit_invalidates_once_and_next_read_sees_pending(harness) -> None:
    before = await _read()
    assert before["activity"]["status"] == "effective"

    await activities.add_activity_member_v3(
        ACTIVITY,
        [activities.NewActivityMember(member=USER, mode="on-campus", duration=1.0)],
        MANAGER,
        harness.log,
    )

    assert harness.store.commits == 1
    assert harness.client.calls["incr"] == 1
    after = await _read()
    assert after["activity"]["status"] == "pending"
    assert after["members_count"] == 1


@pytest.mark.asyncio
async def test_add_member_rollback_does_not_invalidate(harness) -> None:
    before = await _read()
    harness.store.fail_add = True

    with pytest.raises(RuntimeError):
        await activities.add_activity_member_v3(
            ACTIVITY,
            [activities.NewActivityMember(member=USER, mode="on-campus", duration=1.0)],
            MANAGER,
            harness.log,
        )

    assert harness.store.commits == 0
    assert harness.client.calls["incr"] == 0
    assert harness.client.calls["delete"] == 0
    assert harness.scheduled == []
    still = await _read()
    assert still["activity"]["status"] == before["activity"]["status"]

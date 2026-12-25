"""prompt 审阅端点（``GET /api/ai/prompts`` 与 ``/{oid}``）的冻结契约。

三条不可退让的边界：

* **列表不回正文**：分页只是「看有哪些」，正文只在单条审阅里出现。
* **读正文必须留痕**：``GET /prompts/{oid}`` 每次调用写一条
  ``APP_LOGS``（``type=ai_prompt_access`` / ``level=info``），且审计里**不含正文**。
* **只有 admin**：权限校验必须在访问仓储之前，否则未授权用户可以拿端点当探针。

全部离线：仓储与日志都是内存桩。
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import settings  # noqa: F401  (services.ai.config 读它，先导入保证顺序一致)
from db import backends
from routers import ai_router
from typings.log import inject_log
from util.object_id import get_current_user

ADMIN = "000000000000000000000001"
USER = "000000000000000000000003"
OID = "a" * 24

# 夹具时间必须落在审阅列表的滚动 7 天窗内：固定字面量会随墙钟过期
# （2026-10-31 09:30 后三个列表用例开始空集失败），用相对时间保持原意。
CREATED = datetime.now().replace(microsecond=0) - timedelta(days=1)


class FakePromptAuditRepo:
    """``AIPromptAuditRepo`` 的内存替身：只实现审阅路径用到的三个方法。"""

    def __init__(self, rows: list[dict] | None = None) -> None:
        self.rows = list(rows or [])
        self.page_calls: list[dict] = []
        self.count_calls: list[dict] = []
        self.stats_calls: list[dict] = []
        self.detail_calls: list[str] = []

    async def list_page(
        self,
        *,
        user_oid=None,
        purpose=None,
        session_id=None,
        keyword=None,
        since=None,
        until=None,
        page=1,
        page_size=20,
    ):
        filters = {
            "user_oid": user_oid,
            "purpose": purpose,
            "session_id": session_id,
            "keyword": keyword,
            "since": since,
            "until": until,
        }
        self.page_calls.append({**filters, "page": page, "page_size": page_size})
        matched = [
            row
            for row in self.rows
            if _matches(row, user_oid, since, until, purpose, keyword, session_id)
        ]
        matched.sort(key=lambda row: (row["created_at"], row["_id"]), reverse=True)
        start = (page - 1) * page_size
        return [_meta(row) for row in matched[start : start + page_size]]

    async def count(
        self,
        *,
        user_oid=None,
        purpose=None,
        session_id=None,
        keyword=None,
        since=None,
        until=None,
    ):
        filters = {
            "user_oid": user_oid,
            "purpose": purpose,
            "session_id": session_id,
            "keyword": keyword,
            "since": since,
            "until": until,
        }
        self.count_calls.append(filters)
        return len(
            [
                row
                for row in self.rows
                if _matches(row, user_oid, since, until, purpose, keyword, session_id)
            ]
        )

    async def session_stats(
        self,
        *,
        user_oid=None,
        purpose=None,
        session_id=None,
        since=None,
        until=None,
        time_start=None,
        time_end=None,
    ):
        self.stats_calls.append(
            {
                "user_oid": user_oid,
                "purpose": purpose,
                "session_id": session_id,
                "since": since,
                "until": until,
                "time_start": time_start,
                "time_end": time_end,
            }
        )
        buckets: dict[str | None, dict] = {}
        for row in self.rows:
            if not _matches(row, user_oid, since, until, purpose, None, session_id):
                continue
            key = row.get("session_id")
            item = buckets.setdefault(
                key,
                {
                    "session_id": key,
                    "prompts": 0,
                    "users": set(),
                    "first_at": row["created_at"],
                    "last_at": row["created_at"],
                },
            )
            item["prompts"] += 1
            item["users"].add(row["user_oid"])
            item["first_at"] = min(item["first_at"], row["created_at"])
            item["last_at"] = max(item["last_at"], row["created_at"])
        result = [
            {
                "session_id": item["session_id"],
                "prompts": item["prompts"],
                "users": len(item["users"]),
                "first_at": item["first_at"],
                "last_at": item["last_at"],
            }
            for item in buckets.values()
        ]
        result.sort(
            key=lambda item: (
                -item["prompts"],
                item["session_id"] is None,
                item["session_id"] or "",
            )
        )
        return result

    async def get_by_oid(self, oid: str):
        self.detail_calls.append(oid)
        for row in self.rows:
            if row["_id"] == oid:
                return dict(row)
        return None


def _matches(
    row: dict, user_oid, since, until, purpose=None, keyword=None, session_id=None
) -> bool:
    if user_oid is not None and row["user_oid"] != user_oid:
        return False
    if purpose is not None and row["purpose"] != purpose:
        return False
    if session_id is not None and row.get("session_id") != session_id:
        return False
    if keyword is not None and keyword not in row["prompt_text"]:
        return False
    if since is not None and row["created_at"] < since:
        return False
    if until is not None and row["created_at"] > until:
        return False
    return True


def _meta(row: dict) -> dict:
    """仓储 ``_meta_row`` 的形状：**没有** prompt_text。"""
    return {
        "_id": row["_id"],
        "user_oid": row["user_oid"],
        "purpose": row["purpose"],
        "session_id": row.get("session_id"),
        "roles_snapshot": row["roles_snapshot"],
        "created_at": row["created_at"],
        "prompt_chars": len(row["prompt_text"]),
    }


def _row(
    oid: str = OID,
    *,
    user_oid: str = USER,
    created_at: datetime = CREATED,
    session_id: str | None = None,
    refused: int = 0,
    warned: int = 0,
) -> dict:
    return {
        "_id": oid,
        "request_id": "req-1",
        "user_oid": user_oid,
        "purpose": "chat",
        "session_id": session_id,
        "roles_snapshot": "department",
        "prompt_text": "帮我写一份活动通知",
        "refused": refused,
        "warned": warned,
        "created_at": created_at,
    }


class FakeUsersRepo:
    def __init__(self, names: dict[str, str] | None = None) -> None:
        self.names = dict(names or {})

    async def get_names(self, oids: list[str]) -> dict[str, str]:
        return {oid: self.names[oid] for oid in oids if oid in self.names}


class RecordingLog:
    """``ZVMSLog`` 的最小替身：``with_text`` 语义与真类一致（空串不覆盖）。"""

    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.text = ""
        self.type = ""
        self.level = "info"

    def with_text(self, text: str, type: str = "", level: str = ""):
        self.text = text
        if type:
            self.type = type
        if level:
            self.level = level
        return self

    async def insert_log(self):
        self.rows.append(
            {"data": self.text, "type": self.type, "level": self.level}
        )


def _client(user: dict | None = None) -> TestClient:
    app = FastAPI()
    app.include_router(ai_router.router, prefix="/api/ai")
    app.dependency_overrides[get_current_user] = lambda: user or {
        "id": ADMIN,
        "per": ["admin"],
    }
    app.dependency_overrides[inject_log] = lambda: RecordingLog()
    return TestClient(app)


@pytest.fixture()
def repo(monkeypatch) -> FakePromptAuditRepo:
    fake = FakePromptAuditRepo([_row()])
    monkeypatch.setattr(
        backends, "get_ai_prompt_audit_repo", lambda session=None: fake
    )
    return fake


@pytest.fixture()
def users(monkeypatch) -> FakeUsersRepo:
    fake = FakeUsersRepo({USER: "张三"})
    monkeypatch.setattr(backends, "get_users_repo", lambda session=None: fake)
    return fake


# ---------------------------------------------------------------------------
# 列表：元数据，不含正文
# ---------------------------------------------------------------------------


def test_list_returns_metadata_without_the_body(repo, users):
    response = _client().get("/api/ai/prompts")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok" and body["code"] == 200
    (row,) = body["data"]
    assert "prompt_text" not in row, "列表绝不能回正文"
    assert row["oid"] == OID and row["_id"] == OID
    assert row["user_name"] == "张三"
    assert row["prompt_chars"] == len("帮我写一份活动通知")
    assert row["purpose"] == "chat"
    assert row["roles_snapshot"] == "department"
    assert isinstance(row["created_at"], str)
    assert body["metadata"] == {"size": 1}


def test_list_defaults_to_seven_days_and_page_one(repo, users):
    _client().get("/api/ai/prompts")

    sent = repo.page_calls[0]
    assert (sent["page"], sent["page_size"]) == (1, 20)
    # 滚动窗口：since ≈ 现在 - 7 天（容忍执行耗时）。
    expected = datetime.now() - timedelta(days=7)
    assert abs((sent["since"] - expected).total_seconds()) < 60
    # 总数与列表用同一组过滤条件（否则「页内条数」与「总数」永远对不上）。
    assert repo.count_calls[0]["since"] == sent["since"]
    assert repo.count_calls[0]["user_oid"] == sent["user_oid"]
    assert sent["user_oid"] is None


@pytest.mark.parametrize("params", [{"days": 0}, {"days": 91}, {"page": 0}, {"perpage": 101}])
def test_out_of_range_parameters_are_422(repo, users, params):
    assert _client().get("/api/ai/prompts", params=params).status_code == 422


def test_days_boundaries_are_accepted(repo, users):
    assert _client().get("/api/ai/prompts", params={"days": 1}).status_code == 200
    assert _client().get("/api/ai/prompts", params={"days": 90}).status_code == 200


def test_user_oid_filter_is_normalised(repo, users):
    _client().get("/api/ai/prompts", params={"user_oid": USER.upper()})

    assert repo.page_calls[0]["user_oid"] == USER


def test_invalid_user_oid_is_400(repo, users):
    response = _client().get("/api/ai/prompts", params={"user_oid": "not-an-oid"})

    assert response.status_code == 400
    assert response.json() == {"detail": "Invalid Object ID"}
    assert repo.page_calls == []


def test_list_is_admin_only(repo, users):
    response = _client({"id": USER, "per": ["department"]}).get("/api/ai/prompts")

    assert response.status_code == 403
    assert repo.page_calls == [] and repo.count_calls == []


# ---------------------------------------------------------------------------
# 列表：场景 / 时间范围 / 正文关键字（对齐 /logs 的查询口径）
# ---------------------------------------------------------------------------


def test_purpose_filter_is_exact_and_reaches_both_statements(repo, users):
    repo.rows = [
        _row(),
        {**_row("b" * 24), "purpose": "agent"},
    ]

    body = _client().get("/api/ai/prompts", params={"purpose": "agent"}).json()

    assert [row["purpose"] for row in body["data"]] == ["agent"]
    assert repo.page_calls[0]["purpose"] == "agent"
    # 总数与列表必须是同一组条件，否则分页数字对不上页内条数。
    assert repo.count_calls[0]["purpose"] == "agent"
    assert body["metadata"]["size"] == 1


def test_explicit_time_range_beats_days(repo, users):
    """显式范围优先：``days`` 不再叠加（否则「查某天之前」会被默认窗口截断）。"""
    start = int((CREATED - timedelta(hours=1)).timestamp())
    end = int((CREATED + timedelta(hours=1)).timestamp())

    _client().get(
        "/api/ai/prompts",
        params={"days": 30, "time_start": start, "time_end": end},
    )

    sent = repo.page_calls[0]
    assert sent["since"] == datetime.fromtimestamp(start)
    assert sent["until"] == datetime.fromtimestamp(end)
    assert repo.count_calls[0]["until"] == sent["until"]


def test_only_one_bound_does_not_reintroduce_the_days_window(repo, users):
    """只给 time_start 时上界留空；不因为 days 默认 7 天就补一个 since/until。"""
    start = int((CREATED - timedelta(days=40)).timestamp())

    _client().get("/api/ai/prompts", params={"time_start": start})

    sent = repo.page_calls[0]
    assert sent["since"] == datetime.fromtimestamp(start)
    assert sent["until"] is None


def test_keyword_filters_the_body_without_returning_it(repo, users):
    repo.rows = [_row(), {**_row("c" * 24), "prompt_text": "运动会报名表"}]

    body = _client().get("/api/ai/prompts", params={"keyword": " 运动会 "}).json()

    assert len(body["data"]) == 1
    assert "prompt_text" not in body["data"][0]
    # 前后空白去掉：管理页输入框里带空格不该改变匹配结果。
    assert repo.page_calls[0]["keyword"] == "运动会"
    assert repo.count_calls[0]["keyword"] == "运动会"


def test_blank_keyword_is_not_a_filter(repo, users):
    _client().get("/api/ai/prompts", params={"keyword": "   "})

    assert repo.page_calls[0]["keyword"] is None


def test_bad_time_bound_is_400_without_touching_the_repo(repo, users):
    response = _client().get("/api/ai/prompts", params={"time_start": 10**18})

    assert response.status_code == 400
    assert response.json() == {"detail": "AI_LOGS_BAD_FILTER"}
    assert repo.page_calls == []


def test_list_filters_by_session_id(repo, users):
    repo.rows = [
        _row("1" * 24, session_id="sess-a"),
        _row("2" * 24, session_id="sess-b"),
    ]

    body = _client().get("/api/ai/prompts", params={"session_id": "sess-a"}).json()

    assert [row["session_id"] for row in body["data"]] == ["sess-a"]
    assert repo.page_calls[0]["session_id"] == "sess-a"
    assert repo.count_calls[0]["session_id"] == "sess-a"
    assert body["metadata"]["size"] == 1


@pytest.mark.parametrize("path", ["/api/ai/prompts", "/api/ai/prompts/stats"])
def test_session_id_over_128_chars_is_422(repo, users, path):
    response = _client().get(path, params={"session_id": "x" * 129})

    assert response.status_code == 422
    assert repo.page_calls == [] and repo.count_calls == [] and repo.stats_calls == []


@pytest.mark.parametrize("path", ["/api/ai/prompts", "/api/ai/prompts/stats"])
def test_session_id_with_control_char_is_400(repo, users, path):
    response = _client().get(path, params={"session_id": "bad\nid"})

    assert response.status_code == 400
    assert response.json() == {"detail": "AI_LOGS_BAD_FILTER"}
    assert repo.page_calls == [] and repo.count_calls == [] and repo.stats_calls == []


@pytest.mark.parametrize("path", ["/api/ai/prompts", "/api/ai/prompts/stats"])
def test_blank_session_id_is_treated_as_no_filter(repo, users, path):
    response = _client().get(path, params={"session_id": "   "})

    assert response.status_code == 200
    if path.endswith("/stats"):
        assert repo.stats_calls[0]["session_id"] is None
    else:
        assert repo.page_calls[0]["session_id"] is None
        assert repo.count_calls[0]["session_id"] is None


def test_session_filter_helper_rejects_overlong_bypassing_query_validation():
    from fastapi import HTTPException

    from routers.ai import logs as logs_routes

    with pytest.raises(HTTPException) as caught:
        logs_routes._prompt_session_filter("x" * 129)
    assert caught.value.status_code == 400
    assert caught.value.detail == "AI_LOGS_BAD_FILTER"

    with pytest.raises(HTTPException) as caught:
        logs_routes._prompt_session_filter("bad\x00id")
    assert caught.value.status_code == 400
    assert caught.value.detail == "AI_LOGS_BAD_FILTER"
    assert logs_routes._prompt_session_filter("   ") is None


# ---------------------------------------------------------------------------
# 会话聚合统计：GET /prompts/stats
# ---------------------------------------------------------------------------


def test_prompt_stats_aggregates_by_session_and_truncates(repo, users):
    other = "000000000000000000000004"
    repo.rows = [
        _row("1" * 24, session_id="sess-a"),
        _row("2" * 24, user_oid=other, session_id="sess-a"),
        _row("3" * 24, session_id="sess-b"),
        _row("4" * 24, session_id=None),
    ]

    body = _client().get(
        "/api/ai/prompts/stats", params={"days": 7, "limit": 1}
    ).json()
    data = body["data"]

    assert data["total"] == 4
    assert data["session_count"] == 3
    assert len(data["sessions"]) == 1
    top = data["sessions"][0]
    assert top["session_id"] == "sess-a"
    assert top["prompts"] == 2
    assert top["users"] == 2
    assert top["first_at"] <= top["last_at"]
    assert data["window"]["days"] == 7
    assert isinstance(data["window"]["since"], str)
    assert repo.stats_calls[0]["since"] == repo.count_calls[0]["since"]


def test_prompt_stats_explicit_time_range_beats_days(repo, users):
    start = int((CREATED - timedelta(hours=1)).timestamp())
    end = int((CREATED + timedelta(hours=1)).timestamp())

    body = _client().get(
        "/api/ai/prompts/stats",
        params={"days": 30, "time_start": start, "time_end": end},
    ).json()

    assert "window" not in body["data"]
    sent = repo.stats_calls[0]
    assert sent["since"] == datetime.fromtimestamp(start)
    assert sent["until"] == datetime.fromtimestamp(end)
    assert repo.count_calls[0]["since"] == sent["since"]


def test_prompt_stats_filters_reach_count_and_aggregate(repo, users):
    repo.rows = [
        _row("1" * 24, session_id="sess-a"),
        _row("2" * 24, session_id="sess-b"),
    ]

    body = _client().get(
        "/api/ai/prompts/stats", params={"session_id": " sess-b ", "purpose": "chat"}
    ).json()

    assert body["data"]["total"] == 1
    assert [row["session_id"] for row in body["data"]["sessions"]] == ["sess-b"]
    for sent in (repo.stats_calls[0], repo.count_calls[0]):
        assert sent["session_id"] == "sess-b"
        assert sent["purpose"] == "chat"


@pytest.mark.parametrize("params", [{"days": 0}, {"days": 91}, {"limit": 0}, {"limit": 101}])
def test_prompt_stats_out_of_range_is_422(repo, users, params):
    assert (
        _client().get("/api/ai/prompts/stats", params=params).status_code == 422
    )


def test_prompt_stats_is_admin_only(repo, users):
    response = _client({"id": USER, "per": ["department"]}).get(
        "/api/ai/prompts/stats"
    )

    assert response.status_code == 403
    assert repo.stats_calls == [] and repo.count_calls == []


def test_prompt_stats_invalid_filters_are_400(repo, users):
    bad_user = _client().get(
        "/api/ai/prompts/stats", params={"user_oid": "not-an-oid"}
    )
    assert bad_user.status_code == 400
    assert bad_user.json() == {"detail": "Invalid Object ID"}
    bad_time = _client().get("/api/ai/prompts/stats", params={"time_start": 10**18})
    assert bad_time.status_code == 400
    assert repo.stats_calls == []


# ---------------------------------------------------------------------------
# 详情：正文 + 访问审计
# ---------------------------------------------------------------------------


def test_detail_returns_the_body_and_writes_an_access_log(repo, users):
    app = FastAPI()
    app.include_router(ai_router.router, prefix="/api/ai")
    app.dependency_overrides[get_current_user] = lambda: {
        "id": ADMIN,
        "per": ["admin"],
    }
    log = RecordingLog()
    app.dependency_overrides[inject_log] = lambda: log

    response = TestClient(app).get(f"/api/ai/prompts/{OID}")

    assert response.status_code == 200
    row = response.json()["data"]
    assert row["prompt_text"] == "帮我写一份活动通知"
    assert row["oid"] == OID
    assert row["user_name"] == "张三"

    (audit_row,) = log.rows
    assert audit_row["type"] == "ai_prompt_access"
    # info 是承重取值：它随 APP_LOGS 保留期清理（login_fail 先例）。
    assert audit_row["level"] == "info"
    assert OID in audit_row["data"]
    assert USER in audit_row["data"]
    # 审计里不抄正文：正文已经在被审计的那张表里。
    assert "活动通知" not in audit_row["data"]


def test_detail_flags_are_integer_0_or_1(repo, users):
    repo.rows = [{**_row(), "refused": 1, "warned": 0}]

    response = _client().get(f"/api/ai/prompts/{OID}")

    assert response.status_code == 200
    row = response.json()["data"]
    assert type(row["refused"]) is int and row["refused"] == 1
    assert type(row["warned"]) is int and row["warned"] == 0


def test_detail_404_for_a_malformed_oid_without_touching_the_repo(repo, users):
    response = _client().get("/api/ai/prompts/not-an-oid")

    assert response.status_code == 404
    assert response.json() == {"detail": "AI_PROMPT_NOT_FOUND"}
    assert repo.detail_calls == []


def test_detail_404_for_an_unknown_oid(repo, users):
    missing = "f" * 24

    response = _client().get(f"/api/ai/prompts/{missing}")

    assert response.status_code == 404
    assert response.json() == {"detail": "AI_PROMPT_NOT_FOUND"}
    assert repo.detail_calls == [missing]


def test_detail_is_admin_only(repo, users):
    response = _client({"id": USER, "per": ["department"]}).get(
        f"/api/ai/prompts/{OID}"
    )

    assert response.status_code == 403
    assert repo.detail_calls == []

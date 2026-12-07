"""日志高级筛选：真实 SQL 执行、分页总数、参数校验与权限（离线）。"""

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects import oracle

from db.models import app_logs
from db.repos.oracle.app_logs import _filter, _list_stmt, _count_stmt
from test_logs_router_default_hidden import _client, _StubRepo


@pytest.fixture
def database():
    # 用实际 SQL 执行验证组合语义和通配符转义，不连接生产数据库。
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE users (oid TEXT PRIMARY KEY, name TEXT, business_id TEXT)")
        connection.exec_driver_sql("""CREATE TABLE app_logs (
            oid TEXT PRIMARY KEY, app_user TEXT, url TEXT, data TEXT,
            ts_raw REAL, ltype TEXT, log_level TEXT, xuehai_id TEXT,
            client_ip TEXT, user_agent TEXT)""")
        connection.exec_driver_sql("INSERT INTO users VALUES (?, ?, ?)", ("u1", "测试甲", "TEST001"))
        connection.exec_driver_sql("INSERT INTO users VALUES (?, ?, ?)", ("u2", "测试乙", "TEST002"))
        rows = [
            ("a" * 24, "u1", "/api/Test_One", "literal 100% done", 100.0, "system_op", "warning", "d1", "203.0.113.7", "Mozilla Firefox"),
            ("b" * 24, "u2", "/api/TestXOne", "literal 1000 done", 200.8, "user_login", "info", "d2", "203.0.113.8", "Mozilla Chrome"),
            ("c" * 24, None, "/api/login", "failed", 201.0, "login_fail", "error", "d1", "203.0.113.7", "curl"),
            ("d" * 24, "", "/api/test", "anonymous", 100.5, None, None, None, None, None),
        ]
        for row in rows:
            connection.exec_driver_sql("INSERT INTO app_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", row)
        yield connection
    engine.dispose()


def matching_ids(database, **options):
    args = dict(query="", performer="", types=None, levels=None, time_start=None, time_end=None)
    args.update(options)
    return database.execute(select(app_logs.c.oid).where(*_filter(**args))).scalars().all()


@pytest.mark.parametrize("filters,expected", [
    ({"log_id": "a" * 24}, ["a" * 24]),
    ({"user_query": "测试甲"}, ["a" * 24]),
    ({"user_query": "test002"}, ["b" * 24]),
    ({"client_ip": "203.0.113.7"}, ["a" * 24, "c" * 24]),
    ({"url": "TEST_ONE"}, ["a" * 24]),
    ({"detail": "100%"}, ["a" * 24]),
    ({"user_agent": "fireFOX"}, ["a" * 24]),
    ({"identity": "anonymous"}, ["c" * 24, "d" * 24]),
    ({"identity": "identified"}, ["a" * 24, "b" * 24]),
])
def test_each_advanced_filter(database, filters, expected):
    assert matching_ids(database, filters=filters) == expected


def test_combines_every_filter_and_includes_full_boundary_seconds(database):
    assert matching_ids(
        database, query="literal", performer="u1", types=["system_op", "user_login"],
        levels=["warning"], time_start=100, time_end=100, xuehai_id="d1",
        filters={"log_id": "a" * 24, "user_query": "TEST001", "client_ip": "203.0.113.7",
                 "url": "test_one", "detail": "100%", "user_agent": "Firefox", "identity": "identified"},
    ) == ["a" * 24]
    assert matching_ids(database, time_start=200, time_end=200) == ["b" * 24]
    assert matching_ids(database, performer="u1", filters={"identity": "anonymous"}) == []


def test_count_and_list_share_advanced_predicates(database):
    filters = {"user_query": "TEST", "url": "api", "order": "asc"}
    count = _count_stmt("", "", None, None, None, None, filters=filters)
    assert database.execute(count).scalar_one() == 2
    compiled = str(_list_stmt("", "", None, None, None, None, 1, 10, filters=filters).compile(dialect=oracle.dialect()))
    assert "ORDER BY app_logs.ts_raw ASC, app_logs.oid ASC" in compiled
    assert "users.business_id" in compiled
    assert "count(*) OVER ()" in compiled


def test_router_forwards_all_filters_and_unhides_login_failures(monkeypatch):
    repo = _StubRepo()
    response = _client(monkeypatch, repo).get("/api/logs", params={
        "log_id": "A" * 24, "user_query": " TEST001 ", "client_ip": "203.0.113.7",
        "url": "/api/", "detail": "100%", "user_agent": "Firefox",
        "identity": "identified", "order": "asc", "include_hidden": True,
        "performer": "u1", "xuehai_id": "d1", "type": "system_op,user_login",
        "level": "warning,error", "time_start": 100, "time_end": 200,
    })
    assert response.status_code == 200
    args = repo.calls[0]
    assert args["filters"] == {"log_id": "a" * 24, "user_query": "TEST001", "client_ip": "203.0.113.7",
                               "url": "/api/", "detail": "100%", "user_agent": "Firefox",
                               "identity": "identified", "order": "asc"}
    assert args["types"] == ["system_op", "user_login"]
    assert args["levels"] == ["warning", "error"]
    assert args["exclude_types"] is None
    assert args["time_start"] == 100 and args["time_end"] == 200


def test_include_hidden_without_a_type_removes_default_exclusion(monkeypatch):
    repo = _StubRepo()
    response = _client(monkeypatch, repo).get("/api/logs", params={"include_hidden": True})
    assert response.status_code == 200
    assert repo.calls[0]["exclude_types"] is None


@pytest.mark.parametrize("allowed,status", [(False, 403), (True, 200)])
def test_advanced_filters_preserve_log_read_permission(monkeypatch, allowed, status):
    from routers import logs_router
    from util.object_id import get_current_user

    repo = _StubRepo()
    client = _client(monkeypatch, repo)
    client.app.dependency_overrides[get_current_user] = lambda: {"id": "u1", "per": []}
    monkeypatch.setattr(logs_router, "has_feature", lambda user, feature: allowed and feature == "logs.read")
    response = client.get("/api/logs", params={"include_hidden": True, "detail": "audit"})
    assert response.status_code == status
    assert len(repo.calls) == int(allowed)


@pytest.mark.parametrize("params", [
    {"log_id": "not-an-id"}, {"identity": "other"}, {"order": "random"},
    {"time_start": 200, "time_end": 100}, {"time_start": -1}, {"detail": "x" * 257},
])
def test_invalid_filters_never_reach_repository(monkeypatch, params):
    repo = _StubRepo()
    assert _client(monkeypatch, repo).get("/api/logs", params=params).status_code == 422
    assert repo.calls == []

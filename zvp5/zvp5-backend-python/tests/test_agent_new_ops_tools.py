"""新增运维工具的离线测试：批量/检查 IP 封禁、历史、端口、进程与磁盘。

工具层全部不依赖真实 helper 或主机 /proc：外部服务与 ``/proc`` 一律用替身。
"""

from __future__ import annotations

from collections import namedtuple
from pathlib import Path

import pytest

from db import backends
from services import log_events
from services.agent import nginx_ip_ban, ops_auth, tools, tools_nginx, tools_ops_observe
from services.agent.tool_impl import AgentError

ADMIN = {"id": "000000000000000000000001", "per": ["admin"]}
DEPARTMENT = {"id": "000000000000000000000002", "per": ["department"]}


def test_new_ops_tools_are_visible_and_direct() -> None:
    names = {
        "nginx_ip_ban_add_many",
        "nginx_ip_ban_remove_many",
        "nginx_ip_ban_check",
        "nginx_ip_ban_history",
        "port_list",
        "process_list",
        "disk_usage",
    }
    assert names <= set(tools.TOOLS)
    for name in ("nginx_ip_ban_add_many", "nginx_ip_ban_remove_many"):
        tool = tools.TOOLS[name]
        assert tool.kind == tools.WRITE
        assert tool.direct is True
        assert tool.dual_auth_action is None
        assert tool.guard is ops_auth.ensure_active_operator
    for name in names - {"nginx_ip_ban_add_many", "nginx_ip_ban_remove_many"}:
        tool = tools.TOOLS[name]
        assert tool.kind == tools.READ
        assert tool.direct is False
    for user in (ADMIN, DEPARTMENT):
        specs = {spec["function"]["name"] for spec in tools.tool_specs(user)}
        assert names <= specs


@pytest.mark.asyncio
async def test_nginx_ip_ban_batch_add_dedupes_and_reports_partial_failure(monkeypatch) -> None:
    calls: list[tuple] = []

    async def fake_add(user, *, ip, target, reason):
        calls.append((ip, target, reason))
        if ip == "9.9.9.9":
            raise AgentError("AI_AGENT_TOOL_FAILED", "helper timeout", 504)
        return {"changed": True, "already_banned": False, "count": 1}

    monkeypatch.setattr(nginx_ip_ban, "add_ban", fake_add)
    result = await tools_nginx._impl_nginx_ip_ban_add_many(
        ADMIN,
        ips=["8.8.8.8", "8.8.8.8", "1.1.1.1", "9.9.9.9"],
        target="normal",
        reason="scan",
    )
    assert [c[0] for c in calls] == ["8.8.8.8", "1.1.1.1", "9.9.9.9"]
    assert result["requested"] == 3
    assert result["applied"] == 2
    assert result["failed"] == 1
    assert result["results"][0]["ok"] is True
    assert result["results"][2]["ok"] is False
    assert result["results"][2]["error"]["code"] == "AI_AGENT_TOOL_FAILED"


@pytest.mark.asyncio
async def test_nginx_ip_ban_batch_rejects_invalid_before_any_call(monkeypatch) -> None:
    calls: list = []

    async def fake_add(*_args, **_kwargs):  # pragma: no cover - 不应被调用
        calls.append(1)

    async def fake_audit(*_args, **_kwargs):
        return None

    monkeypatch.setattr(nginx_ip_ban, "add_ban", fake_add)
    monkeypatch.setattr(nginx_ip_ban, "audit_rejected_arguments", fake_audit)
    with pytest.raises(AgentError) as caught:
        await tools_nginx._impl_nginx_ip_ban_add_many(
            ADMIN, ips=["8.8.8.8", "10.0.0.1"], target="normal"
        )
    assert caught.value.status_code == 400
    assert calls == []


@pytest.mark.asyncio
async def test_nginx_ip_ban_remove_many_uses_syntax_normalization(monkeypatch) -> None:
    calls: list[str] = []

    async def fake_remove(user, *, ip, target, reason):
        calls.append(ip)
        return {"changed": True, "not_found": False, "count": 0}

    monkeypatch.setattr(nginx_ip_ban, "remove_ban", fake_remove)
    result = await tools_nginx._impl_nginx_ip_ban_remove_many(
        DEPARTMENT,
        ips=["127.0.0.1", "2001:4860:4860:0:0:0:0:8888", "127.0.0.1"],
        target="normal",
    )
    assert calls == ["127.0.0.1", "2001:4860:4860::8888"]
    assert result["applied"] == 2
    assert result["failed"] == 0


@pytest.mark.asyncio
async def test_nginx_ip_ban_check_reports_match(monkeypatch) -> None:
    async def fake_list(user, *, target=None, **kwargs):
        return {
            "target": "normal",
            "available_targets": ["normal"],
            "entries": [{"ip": "8.8.8.8", "reason": "scan", "added_at": "x"}],
            "count": 1,
            "include_configured": True,
        }

    monkeypatch.setattr(nginx_ip_ban, "list_bans", fake_list)
    banned = await tools_nginx._impl_nginx_ip_ban_check(
        ADMIN, ip="8.8.8.8", target="normal"
    )
    assert banned["banned"] is True
    assert banned["entry"]["reason"] == "scan"

    clean = await tools_nginx._impl_nginx_ip_ban_check(
        ADMIN, ip="1.1.1.1", target="normal"
    )
    assert clean["banned"] is False
    assert clean["entry"] is None


@pytest.mark.asyncio
async def test_nginx_ip_ban_history_queries_protected_log_type(monkeypatch) -> None:
    captured: dict = {}

    class _Repo:
        async def list_page(self, **kwargs):
            captured.update(kwargs)
            return (
                [
                    {
                        "_id": "log1",
                        "timestamp": 1700000000,
                        "type": log_events.NGINX_IP_BAN,
                        "level": "warning",
                        "url": "system:agent_nginx_ip_ban_add",
                        "user": ADMIN["id"],
                        "data": "action=add ip=8.8.8.8 outcome=ok",
                    }
                ],
                1,
            )

    monkeypatch.setattr(backends, "get_applogs_repo", lambda session=None: _Repo())
    data = await tools_nginx._impl_nginx_ip_ban_history(
        ADMIN, ip="8.8.8.8", limit=10
    )
    assert captured["types"] == [log_events.NGINX_IP_BAN]
    assert captured["query"] == "8.8.8.8"
    assert captured["size"] == 10
    assert data["total"] == 1
    assert data["items"][0]["id"] == "log1"


def _write_proc_fixture(tmp_path: Path) -> Path:
    root = tmp_path / "proc"
    (root / "net").mkdir(parents=True)
    (root / "net" / "tcp").write_text(
        "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
        "   0: 0100007F:1F90 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 12345 1 0\n"
        "   1: 0100007F:01BB 01010101:1234 01 00000000:00000000 00:00000000 00000000    33        0 12346 1 0\n",
        encoding="utf-8",
    )
    (root / "net" / "tcp6").write_text(
        "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
        "   0: 00000000000000000000000000000000:0050 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000 0 0 22222 1 0\n",
        encoding="utf-8",
    )
    p1 = root / "123"
    p1.mkdir()
    (p1 / "status").write_text("Name:\tpython\nVmRSS:\t20480 kB\n", encoding="utf-8")
    (p1 / "cmdline").write_bytes(b"python\\x00-u\\x00main.py\\x00")
    p2 = root / "456"
    p2.mkdir()
    (p2 / "status").write_text("Name:\tnginx\nVmRSS:\t1024 kB\n", encoding="utf-8")
    (p2 / "cmdline").write_bytes(b"nginx\\x00-g\\x00daemon off;\\x00")
    return root


@pytest.mark.asyncio
async def test_port_list_reads_listening_sockets_only(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(tools_ops_observe, "PROC_ROOT", str(_write_proc_fixture(tmp_path)))
    data = await tools_ops_observe._impl_port_list(ADMIN)
    assert data["total"] == 2
    ports = {(row["protocol"], row["address"], row["port"]) for row in data["ports"]}
    assert ("tcp", "127.0.0.1", 8080) in ports
    assert ("tcp6", "::", 80) in ports
    # 状态 01（ESTABLISHED）不得出现在监听列表里
    assert ("tcp", "127.0.0.1", 443) not in ports

    filtered = await tools_ops_observe._impl_port_list(ADMIN, port=80)
    assert [row["protocol"] for row in filtered["ports"]] == ["tcp6"]


@pytest.mark.asyncio
async def test_port_and_process_filters_and_fields(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(
        tools_ops_observe,
        "_listening_ports_sync",
        lambda: [
            {"protocol": "tcp", "address": "127.0.0.1", "port": 80, "uid": 0, "inode": "1"},
            {"protocol": "tcp6", "address": "::", "port": 443, "uid": 0, "inode": "2"},
        ],
    )
    ports = await tools_ops_observe._impl_port_list(
        ADMIN, protocol="tcp", fields="port,address"
    )
    assert ports["total"] == 1
    assert ports["ports"] == [{"port": 80, "address": "127.0.0.1"}]

    rows = [
        {"pid": 10, "name": "b", "rss_kb": 300, "rss_mb": 0.29, "cmdline": "b --x"},
        {"pid": 2, "name": "a", "rss_kb": 100, "rss_mb": 0.1, "cmdline": "a --y"},
    ]
    monkeypatch.setattr(tools_ops_observe, "_process_list_sync", lambda: rows)
    procs = await tools_ops_observe._impl_process_list(
        ADMIN, sort="name", fields="pid,name"
    )
    assert procs["processes"] == [
        {"pid": 2, "name": "a"},
        {"pid": 10, "name": "b"},
    ]


@pytest.mark.asyncio
async def test_process_list_sorts_by_rss_and_filters(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(tools_ops_observe, "PROC_ROOT", str(_write_proc_fixture(tmp_path)))
    data = await tools_ops_observe._impl_process_list(ADMIN)
    assert data["total"] == 2
    assert [row["name"] for row in data["processes"]] == ["python", "nginx"]
    assert data["processes"][0]["rss_kb"] == 20480
    assert "main.py" in data["processes"][0]["cmdline"]

    filtered = await tools_ops_observe._impl_process_list(ADMIN, name="nginx")
    assert [row["pid"] for row in filtered["processes"]] == [456]


@pytest.mark.asyncio
async def test_disk_usage_validates_absolute_path_and_formats_usage(monkeypatch) -> None:
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(
        tools_ops_observe.shutil,
        "disk_usage",
        lambda path: usage(100 * 1024**3, 40 * 1024**3, 60 * 1024**3),
    )
    data = await tools_ops_observe._impl_disk_usage(ADMIN, path="/")
    assert data["used_percent"] == 40.0
    assert data["total_mb"] == 102400.0
    assert data["free_mb"] == 61440.0

    with pytest.raises(AgentError) as caught:
        await tools_ops_observe._impl_disk_usage(ADMIN, path="relative/path")
    assert caught.value.status_code == 400

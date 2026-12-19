"""Agent Nginx IP 封禁工具（``tools_nginx`` + ``nginx_ip_ban``）隔离测试。

覆盖：
- 注册表形状：``nginx_ip_ban_list`` 只读，``nginx_ip_ban_add``/``remove`` 走提案 + 双人 TOTP
- 非 admin 拒绝（``permission`` + ``tool_specs`` + ``guard``）
- ``prepare`` / ``impl`` 双层校验 target / IP / reason
- 完整提案 → 双人动态码确认 → 写入 inbox → helper 处理 → result → 审计入库
- 超时（65s 预算）审计记 ``outcome=unknown`` 并带 ``request_id``，迟到执行仍幂等
- result 失败状态与 ``disk_rollback`` / ``runtime_state`` 摘要（不泄露 nginx 原始输出）
- result 文件必须 root 属主且非 group/world 可写
- 参数校验失败（prepare / impl）也写应用审计
- 解封不受 protected/内网判定阻断；模型可见 target 只有 normal
- ``nginx_ip_ban`` 日志类型受 ``PROTECTED_LTYPES`` 保护，不被保留期清理
"""

from __future__ import annotations

import asyncio
import importlib.machinery
import ipaddress
import importlib.util
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.sql import visitors
from sqlalchemy.sql.elements import BindParameter

from db import backends
from db.repos.oracle import app_logs as app_logs_module
from services import log_events
from services.agent import nginx_ip_ban, ops_auth, ops_tools, proposal, tools, tools_nginx
from services.agent.tool_impl import AgentError
from util import dual_auth

ADMIN_ID = "000000000000000000000001"
APPROVER_ID = "000000000000000000000002"
DEPARTMENT_ID = "000000000000000000000003"
STUDENT_ID = "000000000000000000000004"

ADMIN = {"id": ADMIN_ID, "per": ["admin"]}
DEPARTMENT = {"id": DEPARTMENT_ID, "per": ["department"]}
STUDENT = {"id": STUDENT_ID, "per": ["student"]}

REPO_ROOT = Path(__file__).resolve().parents[2]
HELPER_PATH = REPO_ROOT / "deployment" / "nginx-ip-ban" / "zvp5-nginx-ip-ban"


def _load_helper():
    loader = importlib.machinery.SourceFileLoader("zvp5_nginx_ip_ban_helper_e2e", str(HELPER_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    # 别在 deployment/ 下留 __pycache__：helper 是部署资产，测试只借它执行。
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


class _FakeAgentEventsRepo:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    async def insert(self, **fields) -> str:
        row = {
            "request_id": None,
            "round_no": None,
            "tool_name": None,
            "tool_kind": None,
            "args_hash": None,
            "args_summary": None,
            "args_payload": None,
            "preview": None,
            "result_summary": None,
            "status": "executed",
            "actor_oid": None,
            "approver_oid": None,
            "confirmed_at": None,
            "created_at": datetime.now(),
        }
        row.update(fields)
        row["_id"] = row["oid"]
        self.rows.append(row)
        return row["oid"]

    async def get(self, oid: str):
        for row in self.rows:
            if row["oid"] == oid:
                return dict(row)
        return None

    async def update_status(
        self,
        oid,
        status,
        *,
        from_status="proposed",
        result_summary=None,
        approver_oid=None,
        confirmed_at=None,
    ) -> bool:
        for row in self.rows:
            if row["oid"] == oid and row["status"] == from_status:
                row["status"] = status
                if result_summary is not None:
                    row["result_summary"] = result_summary
                if approver_oid is not None:
                    row["approver_oid"] = approver_oid
                if confirmed_at is not None:
                    row["confirmed_at"] = confirmed_at
                return True
        return False


class _FakeUsersRepo:
    def __init__(self, admins: list[str]) -> None:
        self._admins = list(admins)
        self._used: set[tuple[str, int]] = set()

    async def list_admin_oids(self) -> list[str]:
        return list(self._admins)

    async def get_names_by_oids(self, oids: list[str]) -> dict[str, str]:
        return {oid: f"admin-{oid[-2:]}" for oid in oids}

    async def insert_dual_auth_use(
        self, approver_oid: str, counter: int, action: str, operator_oid: str
    ) -> None:
        key = (approver_oid, counter)
        if key in self._used:
            raise ValueError("ORA-00001: unique constraint violated")
        self._used.add(key)


class _FakeAuditRepo:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    async def insert(
        self,
        url,
        user,
        data,
        timestamp,
        ltype,
        level,
        xuehai_id,
        client_ip="",
        user_agent="",
    ) -> None:
        self.rows.append(
            {
                "url": url,
                "user": user,
                "data": data,
                "timestamp": timestamp,
                "type": ltype,
                "level": level,
                "xuehai_id": xuehai_id,
            }
        )


def _setup_state_dir(tmp_path: Path, monkeypatch) -> Path:
    state_dir = tmp_path / "nginx-ip-ban"
    (state_dir / "inbox").mkdir(parents=True)
    (state_dir / "results").mkdir(parents=True)
    (state_dir / "locks").mkdir(parents=True)
    monkeypatch.setattr(nginx_ip_ban, "STATE_DIR", state_dir)
    # 生产默认只信任 root 写的 result；测试进程不是 root，故显式放宽到本进程 uid
    # （生产默认值由 test_result_file_must_be_root_owned_and_not_writable 覆盖）。
    monkeypatch.setattr(
        nginx_ip_ban, "RESULT_OWNER_UIDS", frozenset({0, os.getuid()})
    )
    return state_dir


def _write_helper_config(
    tmp_path: Path,
    state_dir: Path,
    *,
    protected_ips: list[str] | None = None,
) -> tuple[Path, Path, Path]:
    etc_nginx = tmp_path / "etc_nginx"
    (etc_nginx / "snippets").mkdir(parents=True, exist_ok=True)
    deny_file = etc_nginx / "snippets" / "zvp5-ip-ban.conf"
    nginx_conf = etc_nginx / "nginx.conf"
    nginx_conf.write_text(f"http {{\n    include {deny_file};\n}}\n", encoding="utf-8")

    fake_nginx = tmp_path / "fake-nginx"
    fake_nginx.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_nginx.chmod(0o755)

    protected = (
        protected_ips
        if protected_ips is not None
        else ["127.0.0.1", "::1", "8.8.4.4"]
    )
    cfg_path = tmp_path / "nginx-ip-ban.toml"
    cfg_path.write_text(
        f"""
[global]
state_dir = {json.dumps(str(state_dir))}
allowed_request_uids = [{os.getuid()}]
protected_ips = {json.dumps(protected)}

[targets.normal]
enabled = true
deny_file = {json.dumps(str(deny_file))}
test_cmd = [{json.dumps(str(fake_nginx))}, "-t"]
reload_cmd = [{json.dumps(str(fake_nginx))}, "-s", "reload"]
include_check_files = [{json.dumps(str(nginx_conf))}]
require_include = true
""",
        encoding="utf-8",
    )
    cfg_path.chmod(0o644)
    return cfg_path, deny_file, fake_nginx


@pytest.fixture(autouse=True)
def _clean_dual_auth_state():
    dual_auth._grants.clear()
    dual_auth._failures.clear()
    yield
    dual_auth._grants.clear()
    dual_auth._failures.clear()


# --------------------------------------------------------------------------- #
# 注册表与权限
# --------------------------------------------------------------------------- #


def test_nginx_tools_registered_with_strict_security_shape() -> None:
    list_tool = tools.TOOLS["nginx_ip_ban_list"]
    assert list_tool.kind == tools.READ
    assert list_tool.prepare is None
    assert list_tool.dual_auth_action is None
    assert list_tool.direct is False
    assert list_tool.guard is ops_auth.ensure_system_admin
    assert list_tool.permission is ops_tools._admin_only

    for write_name in ("nginx_ip_ban_add", "nginx_ip_ban_remove"):
        t = tools.TOOLS[write_name]
        assert t.kind == tools.WRITE, write_name
        assert t.prepare is not None, write_name
        assert t.impl is not None, write_name
        assert t.dual_auth_action == ops_tools.WRITE_AUTH_ACTION, write_name
        assert t.direct is False, write_name
        assert t.guard is ops_auth.ensure_system_admin, write_name
        assert t.permission is ops_tools._admin_only, write_name
        assert write_name not in tools.DIRECT_WRITE_TOOL_NAMES
        assert write_name not in tools.VOLUNTEER_TOOL_NAMES

    assert "nginx_ip_ban_list" not in tools.VOLUNTEER_TOOL_NAMES
    assert "nginx_ip_ban_list" not in tools.DEPARTMENT_TOOL_NAMES

    admin_names = [s["function"]["name"] for s in tools.tool_specs(ADMIN)]
    assert admin_names == sorted(admin_names)
    assert {"nginx_ip_ban_list", "nginx_ip_ban_add", "nginx_ip_ban_remove"} <= set(admin_names)

    dept_names = {s["function"]["name"] for s in tools.tool_specs(DEPARTMENT)}
    student_names = {s["function"]["name"] for s in tools.tool_specs(STUDENT)}
    assert not (dept_names & {"nginx_ip_ban_list", "nginx_ip_ban_add", "nginx_ip_ban_remove"})
    assert not (student_names & {"nginx_ip_ban_list", "nginx_ip_ban_add", "nginx_ip_ban_remove"})


@pytest.mark.parametrize("user", [DEPARTMENT, STUDENT, {"id": "x", "per": ["secretary"]}, {"id": "y", "per": []}])
def test_non_admin_denied_by_permission(user: dict) -> None:
    for name in ("nginx_ip_ban_list", "nginx_ip_ban_add", "nginx_ip_ban_remove"):
        assert tools.run_allowed(tools.TOOLS[name], user) is False


@pytest.mark.asyncio
async def test_guard_rejects_non_admin_live_check(monkeypatch) -> None:
    async def fake_require(user):
        raise HTTPException(status_code=403, detail="权限不足")

    monkeypatch.setattr(ops_auth.system_router, "_require_system_admin", fake_require)
    with pytest.raises(AgentError) as exc_info:
        await tools.TOOLS["nginx_ip_ban_add"].guard(DEPARTMENT)
    assert exc_info.value.status_code == 403


# --------------------------------------------------------------------------- #
# 参数校验（prepare 与 impl）
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_ip",
    [
        "1.2.3.0/24",
        "evil.com",
        "8.8.8.8:443",
        " 8.8.8.8",
        "8.8.8.8\ndeny all;",
        "127.0.0.1",
        "::1",
        "::ffff:127.0.0.1",
        "10.0.0.1",
        "192.168.1.1",
        "169.254.1.1",
        "fe80::1",
        "224.0.0.1",
        "ff02::1",
        "0.0.0.0",
        "100.64.0.1",
        "240.0.0.1",
    ],
)
async def test_prepare_and_impl_reject_invalid_or_reserved_ip(tmp_path: Path, monkeypatch, bad_ip: str) -> None:
    _setup_state_dir(tmp_path, monkeypatch)
    with pytest.raises(AgentError) as prep_exc:
        await tools_nginx._prepare_nginx_ip_ban_add(ADMIN, ip=bad_ip, target="normal", reason="test")
    assert prep_exc.value.status_code == 400

    with pytest.raises(AgentError) as impl_exc:
        await tools_nginx._impl_nginx_ip_ban_add(ADMIN, ip=bad_ip, target="normal", reason="test")
    assert impl_exc.value.status_code == 400


@pytest.mark.asyncio
async def test_prepare_and_impl_reject_invalid_target_and_reason(tmp_path: Path, monkeypatch) -> None:
    _setup_state_dir(tmp_path, monkeypatch)

    with pytest.raises(AgentError):
        await tools_nginx._prepare_nginx_ip_ban_add(ADMIN, ip="8.8.8.8", target="bt", reason="ok")
    with pytest.raises(AgentError):
        await tools_nginx._impl_nginx_ip_ban_remove(ADMIN, ip="8.8.8.8", target="../etc", reason="ok")
    with pytest.raises(AgentError):
        await tools_nginx._prepare_nginx_ip_ban_add(ADMIN, ip="8.8.8.8", target="normal", reason="line1\nline2")


# --------------------------------------------------------------------------- #
# 超时、失败态与审计
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_timeout_raises_504_and_writes_audit(tmp_path: Path, monkeypatch) -> None:
    state_dir = _setup_state_dir(tmp_path, monkeypatch)
    monkeypatch.setattr(nginx_ip_ban, "DEFAULT_TIMEOUT_SECONDS", 0.08)
    monkeypatch.setattr(nginx_ip_ban, "POLL_INTERVAL_SECONDS", 0.02)

    audits: list[dict] = []

    async def fake_audit(operator_oid, **kwargs):
        audits.append({"operator_oid": operator_oid, **kwargs})

    monkeypatch.setattr(nginx_ip_ban, "audit_system_op", fake_audit)

    with pytest.raises(AgentError) as exc_info:
        await tools_nginx._impl_nginx_ip_ban_list(ADMIN, target="normal")
    assert exc_info.value.code == "AI_AGENT_TOOL_TIMEOUT"
    assert exc_info.value.status_code == 504
    req_id = getattr(exc_info.value, "request_id", None)
    assert req_id and len(req_id) == 32
    assert req_id in exc_info.value.message
    assert "unknown" in exc_info.value.message
    inbox_files = list((state_dir / "inbox").glob("*.json"))
    assert [p.stem for p in inbox_files] == [req_id]
    assert len(audits) == 1
    assert audits[0]["log_type"] == log_events.NGINX_IP_BAN
    # 超时不能记为 failed 以误表示「未执行」
    assert "outcome=unknown" in audits[0]["detail"]
    assert f"request_id={req_id}" in audits[0]["detail"]


@pytest.mark.asyncio
async def test_helper_failed_result_maps_to_error_and_audits(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    state_dir = _setup_state_dir(tmp_path, monkeypatch)
    audits: list[dict] = []

    async def fake_audit(operator_oid, **kwargs):
        audits.append({"operator_oid": operator_oid, **kwargs})

    monkeypatch.setattr(nginx_ip_ban, "audit_system_op", fake_audit)

    async def responder() -> None:
        while True:
            files = list((state_dir / "inbox").glob("*.json"))
            if files:
                req = json.loads(files[0].read_text(encoding="utf-8"))
                req_id = req["request_id"]
                result_path = state_dir / "results" / f"{req_id}.json"
                result_path.write_text(
                    json.dumps(
                        {
                            "request_id": req_id,
                            "status": "failed",
                            "error_code": "NGINX_TEST_FAILED",
                            # helper 原始文案可能带宿主机路径/片段内容，不能透传给模型
                            "error": "open /etc/nginx/snippets/secret.conf failed; deny 8.8.8.8;",
                            "test_exit": 1,
                            "disk_rollback": "restored",
                            "runtime_state": "unchanged",
                        }
                    ),
                    encoding="utf-8",
                )
                # helper 以 0640 写 result；这里模拟同样的权限语义
                result_path.chmod(0o640)
                files[0].unlink()
                return
            await asyncio.sleep(0.01)

    task = asyncio.create_task(responder())
    try:
        with pytest.raises(AgentError) as exc_info:
            await tools_nginx._impl_nginx_ip_ban_add(ADMIN, ip="8.8.8.8", target="normal", reason="probe")
        assert exc_info.value.code == "AI_AGENT_TOOL_FAILED"
        assert exc_info.value.status_code == 502
        assert "host nginx config test failed" in exc_info.value.message
        assert "code=NGINX_TEST_FAILED" in exc_info.value.message
    finally:
        await task

    message = exc_info.value.message
    assert "test_output" not in message
    assert "emerg syntax error" not in message
    assert "/etc/nginx" not in message
    assert "8.8.8.8" not in message
    assert "disk_rollback=restored" in message
    assert "runtime_state=unchanged" in message
    assert getattr(exc_info.value, "request_id", None)
    # 原始 helper 文案只进后端 journal
    assert any(
        "nginx-ip-ban helper failed" in record.getMessage() for record in caplog.records
    )

    assert len(audits) == 1
    assert audits[0]["action"] == "nginx_ip_ban_add"
    assert audits[0]["log_type"] == log_events.NGINX_IP_BAN
    assert "outcome=failed" in audits[0]["detail"]


# --------------------------------------------------------------------------- #
# 端到端提案 + 双人 TOTP + 真实 helper 处理 + 审计入库
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_proposal_dual_auth_executes_helper_and_writes_protected_audit(tmp_path: Path, monkeypatch) -> None:
    state_dir = _setup_state_dir(tmp_path, monkeypatch)
    helper_mod = _load_helper()
    cfg_path, deny_file, _fake_nginx = _write_helper_config(tmp_path, state_dir)
    cfg = helper_mod.load_config(cfg_path)

    events_repo = _FakeAgentEventsRepo()
    users_repo = _FakeUsersRepo(admins=[ADMIN_ID, APPROVER_ID])
    audit_repo = _FakeAuditRepo()

    monkeypatch.setattr(backends, "get_ai_agent_events_repo", lambda: events_repo)
    monkeypatch.setattr(backends, "get_users_repo", lambda: users_repo)
    monkeypatch.setattr(backends, "get_applogs_repo", lambda: audit_repo)

    def fake_match_totp(user_id: str, code: str) -> int | None:
        if user_id == ADMIN_ID and code == "111111":
            return 100
        if user_id == APPROVER_ID and code == "654321":
            return 100
        return None

    monkeypatch.setattr(dual_auth, "match_totp_counter", fake_match_totp)

    async def allow_admin(user):
        if "admin" not in (user.get("per") or []):
            raise AgentError("AI_FORBIDDEN", "权限不足", 403)

    monkeypatch.setattr(ops_auth.system_router, "_require_system_admin", allow_admin)

    dual_auth._grants.clear()
    dual_auth._failures.clear()

    # 1. 生成提案（此时绝不写 inbox 也不写 deny_file）
    args = tools.prepare_arguments(
        tools.TOOLS["nginx_ip_ban_add"],
        {"ip": "2001:4860:4860:0:0:0:0:8888", "target": "normal", "reason": "malicious scan"},
    )
    prop = await proposal.propose(
        user=ADMIN,
        tool=tools.TOOLS["nginx_ip_ban_add"],
        arguments=args,
        request_id=uuid4().hex,
        round_no=1,
    )
    assert prop["requires_dual_auth"] is True
    assert prop["preview"]["kind"] == "args"
    assert prop["preview"]["args"]["ip"] == "2001:4860:4860::8888"
    assert list((state_dir / "inbox").iterdir()) == []
    assert not deny_file.exists()

    # 2. 缺动态码被拒
    with pytest.raises(AgentError) as no_totp:
        await proposal.confirm(oid=prop["oid"], user=ADMIN, totp_code=None)
    assert no_totp.value.code == "AI_AGENT_TOTP_REQUIRED"

    # 3. 自己的动态码被拒
    with pytest.raises(AgentError) as self_totp:
        await proposal.confirm(oid=prop["oid"], user=ADMIN, totp_code="111111")
    assert self_totp.value.status_code == 403

    # 4. 另一位管理员动态码确认 + 模拟 systemd path 拉起 helper 处理 inbox
    stop_poll = False

    async def helper_loop() -> None:
        while not stop_poll:
            if any((state_dir / "inbox").glob("*.json")):
                helper_mod.process_inbox(cfg)
            await asyncio.sleep(0.01)

    worker = asyncio.create_task(helper_loop())
    try:
        res = await proposal.confirm(
            oid=prop["oid"],
            user=ADMIN,
            totp_code="654321",
        )
    finally:
        stop_poll = True
        await worker

    assert res["status"] == "confirmed"
    assert res["approver_oid"] == APPROVER_ID
    assert "deny 2001:4860:4860::8888;" in deny_file.read_text(encoding="utf-8")

    # 5. 验证 nginx_ip_ban 审计日志已落库
    nginx_logs = [row for row in audit_repo.rows if row.get("type") == log_events.NGINX_IP_BAN]
    assert len(nginx_logs) == 1
    assert nginx_logs[0]["level"] == "warning"
    assert "2001:4860:4860::8888" in nginx_logs[0]["data"]
    assert "outcome=ok" in nginx_logs[0]["data"]

    # 6. 验证只读 nginx_ip_ban_list 也可走完闭环
    stop_poll = False
    worker = asyncio.create_task(helper_loop())
    try:
        listed = await tools_nginx._impl_nginx_ip_ban_list(ADMIN, target="normal")
    finally:
        stop_poll = True
        await worker

    assert listed["count"] == 1
    assert listed["entries"][0]["ip"] == "2001:4860:4860::8888"


def test_model_visible_scope_is_backend_normal_only() -> None:
    # 等待预算必须覆盖 flock + nginx -t + reload 余量
    assert nginx_ip_ban.DEFAULT_TIMEOUT_SECONDS >= 65.0
    assert nginx_ip_ban.ALLOWED_TARGETS == frozenset({"normal"})

    for name in ("nginx_ip_ban_list", "nginx_ip_ban_add", "nginx_ip_ban_remove"):
        spec = next(s for s in tools.tool_specs(ADMIN) if s["function"]["name"] == name)
        params = spec["function"]["parameters"]["properties"]
        assert params["target"]["enum"] == ["normal"], name
        assert "edge" not in spec["function"]["description"], name

    with pytest.raises(AgentError) as exc_info:
        nginx_ip_ban.normalize_target("edge")
    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_list_filters_available_targets_to_agent_scope(tmp_path: Path, monkeypatch) -> None:
    _setup_state_dir(tmp_path, monkeypatch)

    async def fake_submit(**kwargs):
        return {
            "request_id": "a" * 32,
            "status": "ok",
            "action": "list",
            "target": "normal",
            "available_targets": ["edge", "normal"],
            "entries": [],
            "count": 0,
            "include_configured": True,
        }

    async def fake_audit(operator_oid, **kwargs):
        return None

    monkeypatch.setattr(nginx_ip_ban, "submit_and_wait", fake_submit)
    monkeypatch.setattr(nginx_ip_ban, "audit_system_op", fake_audit)

    data = await nginx_ip_ban.list_bans(ADMIN, target="normal")
    assert data["available_targets"] == ["normal"]


@pytest.mark.asyncio
async def test_prepare_validation_failure_writes_app_audit(tmp_path: Path, monkeypatch) -> None:
    _setup_state_dir(tmp_path, monkeypatch)
    audits: list[dict] = []

    async def fake_audit(operator_oid, **kwargs):
        audits.append({"operator_oid": operator_oid, **kwargs})

    monkeypatch.setattr(nginx_ip_ban, "audit_system_op", fake_audit)

    with pytest.raises(AgentError):
        await tools_nginx._prepare_nginx_ip_ban_add(
            ADMIN, ip="8.8.8.8\nallow all;", target="normal", reason="probe"
        )
    assert len(audits) == 1
    assert audits[0]["action"] == "nginx_ip_ban_add"
    assert audits[0]["log_type"] == log_events.NGINX_IP_BAN
    assert "rejected=AI_AGENT_BAD_ARGUMENT" in audits[0]["detail"]
    assert "\n" not in audits[0]["detail"]


@pytest.mark.asyncio
async def test_remove_accepts_protected_and_private_ip_syntax(tmp_path: Path, monkeypatch) -> None:
    _setup_state_dir(tmp_path, monkeypatch)
    for ip in ("10.0.0.5", "127.0.0.1", "8.8.4.4", "2001:db8::1", "2001:4860:4860:0:0:0:0:8888"):
        draft = await tools_nginx._prepare_nginx_ip_ban_remove(
            ADMIN, ip=ip, target="normal", reason=""
        )
        expected = str(ipaddress.ip_address(ip))
        assert draft.preview["args"]["ip"] == expected

    # 封禁侧仍拒绝内网 / 保留地址
    with pytest.raises(AgentError):
        await tools_nginx._prepare_nginx_ip_ban_add(
            ADMIN, ip="10.0.0.5", target="normal", reason=""
        )


def test_result_file_must_be_root_owned_and_not_writable(tmp_path: Path, monkeypatch) -> None:
    assert nginx_ip_ban.RESULT_OWNER_UIDS == frozenset({0})

    result = tmp_path / "results" / "r.json"
    result.parent.mkdir()
    result.write_text(
        json.dumps({"request_id": "a" * 32, "status": "ok"}), encoding="utf-8"
    )
    os.chmod(result, 0o640)

    if os.getuid() != 0:
        with pytest.raises(AgentError) as exc_info:
            nginx_ip_ban._read_result_file(result, "a" * 32)
        assert exc_info.value.code == "AI_AGENT_RESULT_UNVERIFIED"
        assert "root" in exc_info.value.message

    monkeypatch.setattr(nginx_ip_ban, "RESULT_OWNER_UIDS", frozenset({os.getuid()}))
    os.chmod(result, 0o666)
    with pytest.raises(AgentError) as exc_info:
        nginx_ip_ban._read_result_file(result, "a" * 32)
    assert exc_info.value.code == "AI_AGENT_RESULT_UNVERIFIED"
    assert "writable" in exc_info.value.message

    os.chmod(result, 0o640)
    assert nginx_ip_ban._read_result_file(result, "a" * 32)["status"] == "ok"


def test_result_symlink_is_rejected(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(nginx_ip_ban, "RESULT_OWNER_UIDS", frozenset({os.getuid()}))
    real = tmp_path / "real.json"
    real.write_text(json.dumps({"request_id": "a" * 32, "status": "ok"}), encoding="utf-8")
    real.chmod(0o640)
    link = tmp_path / "link.json"
    link.symlink_to(real)

    with pytest.raises(AgentError) as exc_info:
        nginx_ip_ban._read_result_file(link, "a" * 32)
    assert exc_info.value.code == "AI_AGENT_RESULT_UNVERIFIED"
    assert "failed to open" in exc_info.value.message


@pytest.mark.asyncio
async def test_timeout_marks_unknown_and_late_execution_stays_idempotent(
    tmp_path: Path, monkeypatch
) -> None:
    state_dir = _setup_state_dir(tmp_path, monkeypatch)
    helper_mod = _load_helper()
    cfg_path, deny_file, _fake_nginx = _write_helper_config(tmp_path, state_dir)
    cfg = helper_mod.load_config(cfg_path)
    monkeypatch.setattr(nginx_ip_ban, "DEFAULT_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(nginx_ip_ban, "POLL_INTERVAL_SECONDS", 0.01)

    audits: list[dict] = []

    async def fake_audit(operator_oid, **kwargs):
        audits.append({"operator_oid": operator_oid, **kwargs})

    monkeypatch.setattr(nginx_ip_ban, "audit_system_op", fake_audit)

    with pytest.raises(AgentError) as exc_info:
        await tools_nginx._impl_nginx_ip_ban_add(
            ADMIN, ip="8.8.8.8", target="normal", reason="late"
        )
    req_id = getattr(exc_info.value, "request_id")
    assert req_id
    assert "outcome=unknown" in audits[0]["detail"]
    assert f"request_id={req_id}" in audits[0]["detail"]
    assert not deny_file.exists()

    # systemd path 稍后拉起 helper：请求仍正常执行并落 result
    assert helper_mod.process_inbox(cfg) == 1
    assert "deny 8.8.8.8;" in deny_file.read_text(encoding="utf-8")
    assert list((state_dir / "inbox").iterdir()) == []
    result = json.loads((state_dir / "results" / f"{req_id}.json").read_text(encoding="utf-8"))
    assert result["status"] == "ok" and result["changed"] is True

    # 管理员重试同名封禁：幂等路径不重复 reload
    stop_poll = False

    async def helper_loop() -> None:
        while not stop_poll:
            if any((state_dir / "inbox").glob("*.json")):
                helper_mod.process_inbox(cfg)
            await asyncio.sleep(0.01)

    worker = asyncio.create_task(helper_loop())
    try:
        second = await tools_nginx._impl_nginx_ip_ban_add(
            ADMIN, ip="8.8.8.8", target="normal", reason="retry"
        )
    finally:
        stop_poll = True
        await worker

    assert second["changed"] is False
    assert second["already_banned"] is True


def test_nginx_ip_ban_log_type_is_protected_from_retention_purge() -> None:
    assert log_events.NGINX_IP_BAN in app_logs_module.PROTECTED_LTYPES
    literals: set[str] = set()
    for condition in app_logs_module._expired_conds(datetime(2026, 12, 14, 0, 0, 0)):
        for element in visitors.iterate(condition):
            if not isinstance(element, BindParameter):
                continue
            val = element.value
            if isinstance(val, (tuple, list, set)):
                literals.update(x for x in val if isinstance(x, str))
            elif isinstance(val, str):
                literals.add(val)
    assert log_events.NGINX_IP_BAN in literals

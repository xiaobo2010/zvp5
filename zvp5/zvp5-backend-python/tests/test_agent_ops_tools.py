"""运维工具（文件 / SSH）的注册表、预览与权限校验。

离线：没有上游、没有数据库、没有 sshd。``file_ops`` / ``ssh_exec.run_once`` /
``ops_auth`` 的依赖全部换成替身，验的是**工具层自己负责的那部分**：

* 注册表形状（5 读 + 8 写，读工具不带 ``prepare``，写工具直接执行）；
* 参数上限取服务层常量（``fs_list`` 500 条、命令 1024/60s）；
* 敏感值不进摘要（``redact``）、服务层异常翻译成 ``AgentError``。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import json

from services import credential_guard, file_ops, log_events, ssh_danger
from services.agent import host_exec, ops_auth, ops_tools, ssh_exec, tools
from services.agent.tool_impl import AgentError

ADMIN = {"id": "000000000000000000000001", "per": ["admin"]}
DEPARTMENT = {"id": "000000000000000000000002", "per": ["department"]}

EXPECTED_READ = {
    "fs_list",
    "fs_stat",
    "fs_read",
    "fs_grep",
    "fs_glob",
}
EXPECTED_WRITE = {
    "fs_write",
    "fs_edit",
    "fs_mkdir",
    "fs_rename",
    "fs_delete",
    "fs_chmod",
    "ssh_exec",
    # 运维补充（``tools_ops_extra``）的写面：proposal + dual_auth + guard。
    "backup_run",
    "maintenance_mode",
    "scheduler_control",
}

# 平台运维（``services.agent.tools_platform``）：读工具只查不发 SQL，写工具是
# ``direct=True`` 的封禁/解封（过完 permission + guard + 参数收敛直接执行）。
PLATFORM_READ = {
    "platform_logs",
    "db_diagnostics",
    "backup_status",
    "scheduler_status",
    "device_ban_list",
    # 运维补充（``tools_ops_extra``）的只读面：注册期形状与上面 5 个完全一致。
    "settings_snapshot",
    "scheduler_jobs",
    "ai_call_logs",
    "agent_queue_status",
    # 封号前的只读侦察：目标确认 + 权威时间基准 + 历史档位。
    "user_lookup",
    "ban_history",
    "server_time",
}
PLATFORM_WRITE = {"user_ban", "user_unban", "device_unban"}
OPS_TOOLS = EXPECTED_READ | EXPECTED_WRITE | PLATFORM_READ | PLATFORM_WRITE


def _tool(name: str) -> tools.ToolDef:
    return tools.TOOLS[name]


async def _prepare(name: str, **kwargs):
    prepare = _tool(name).prepare
    assert prepare is not None, f"{name} 缺少 prepare"
    return await prepare(ADMIN, **kwargs)


async def _impl(name: str, **kwargs):
    return await _tool(name).impl(ADMIN, **kwargs)


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------


def test_ops_tools_are_registered_with_frozen_kinds() -> None:
    """名字集合固定：新增运维工具属于需要 review 的能力扩张。"""
    assert OPS_TOOLS <= set(tools.TOOLS)
    for name in EXPECTED_READ | PLATFORM_READ:
        assert _tool(name).kind == tools.READ, name
    for name in EXPECTED_WRITE | PLATFORM_WRITE:
        assert _tool(name).kind == tools.WRITE, name


def test_read_tools_are_guarded_but_never_proposed() -> None:
    """读工具每次现查账号有效（``guard``），但不得带 ``prepare``/双人码。"""
    for name in EXPECTED_READ | PLATFORM_READ:
        tool = _tool(name)
        assert tool.prepare is None, name
        assert tool.dual_auth_action is None, name
        assert tool.direct is False, name
        assert tool.guard is ops_auth.ensure_active_operator, name
        assert tools.run_allowed(tool, DEPARTMENT) is True, name


def test_write_tools_are_direct_without_dual_auth() -> None:
    """写工具全量开放：impl + 有效账号 guard，direct=True 且不再有双人码。"""
    for name in EXPECTED_WRITE:
        tool = _tool(name)
        assert tool.impl is not None, name
        assert tool.dual_auth_action is None, name
        assert tool.direct is True, name
        assert tool.guard is ops_auth.ensure_active_operator, name
        assert tool.requires_dual_auth({"table": "USERS"}) is False, name


def test_platform_write_tools_are_direct_but_guarded() -> None:
    """直接执行的写工具：有有效账号 guard、无提案预览、无 TOTP。"""
    for name in PLATFORM_WRITE:
        tool = _tool(name)
        assert tool.impl is not None, name
        assert tool.direct is True, name
        assert tool.prepare is None, name
        assert tool.dual_auth_action is None, name
        assert tool.guard is ops_auth.ensure_active_operator, name
        assert name in tools.DIRECT_WRITE_TOOL_NAMES, name


def test_params_are_well_formed_json_schema() -> None:
    for name in OPS_TOOLS:
        params = _tool(name).params
        assert params["type"] == "object", name
        assert params["additionalProperties"] is False, name
        properties = params["properties"]
        assert set(params["required"]) <= set(properties), name
        for key, spec in properties.items():
            assert spec.get("type"), f"{name}.{key} 缺少 type"
        assert _tool(name).description.strip(), name


@pytest.mark.parametrize("name", sorted(OPS_TOOLS))
def test_tool_permissions_are_open_to_all_roles(name: str) -> None:
    """工具权限全量放开：任何已登录 dict 都可调用（账号有效性由 guard 现查）。"""
    for user in (ADMIN, DEPARTMENT, {"id": "x", "per": []}):
        assert tools.run_allowed(_tool(name), user) is True, (name, user)


def test_prepare_arguments_enforces_bounds() -> None:
    with pytest.raises(AgentError):
        tools.prepare_arguments(_tool("fs_chmod"), {"path": "/x", "mode": 0o777 + 1})
    with pytest.raises(AgentError):
        tools.prepare_arguments(
            _tool("fs_list"), {"path": "/var/log", "limit": ops_tools.FS_LIST_MAX_ENTRIES + 1}
        )
    with pytest.raises(AgentError):
        tools.prepare_arguments(_tool("fs_write"), {"path": "/x", "content": "y", "extra": 1})


# ---------------------------------------------------------------------------
# 脱敏
# ---------------------------------------------------------------------------


def test_redact_masks_secrets_and_long_strings() -> None:
    raw = {
        "password": "hunter2",
        "API_KEY": "abc123",
        "nested": {"token": "t-1", "keep": "ok"},
        "rows": [{"secret": "s"}],
        "cmd": "mysql --password=hunter2 -u root",
        "short": "mysql -p s3cret",
        "env": "TOKEN=xyz systemctl restart caddy",
        "long": "x" * 201,
        "count": 3,
    }
    redacted = ops_tools.redact(raw)

    assert redacted["password"] == ops_tools.REDACT_PLACEHOLDER
    assert redacted["API_KEY"] == ops_tools.REDACT_PLACEHOLDER
    assert redacted["nested"] == {"token": ops_tools.REDACT_PLACEHOLDER, "keep": "ok"}
    assert redacted["rows"] == [{"secret": ops_tools.REDACT_PLACEHOLDER}]
    assert redacted["cmd"] == "mysql --password=<redacted> -u root"
    assert redacted["short"] == "mysql -p <redacted>"
    assert redacted["env"] == "TOKEN=<redacted> systemctl restart caddy"
    assert redacted["long"] == "<len 201>"
    assert redacted["count"] == 3
    # 返回副本：调用方（ARGS_PAYLOAD / PREVIEW）还要用原文
    assert raw["password"] == "hunter2"


# ---------------------------------------------------------------------------
# 权限校验
# ---------------------------------------------------------------------------


class _GuardUsersRepo:
    def __init__(self, row=None, *, error: Exception | None = None) -> None:
        self.row = row
        self.error = error
        self.oids: list[str] = []

    async def get_by_oid(self, oid):
        self.oids.append(oid)
        if self.error is not None:
            raise self.error
        return self.row


@pytest.mark.asyncio
async def test_ensure_system_admin_maps_ban_to_user_banned(monkeypatch) -> None:
    from db import backends

    repo = _GuardUsersRepo(
        {"_id": ADMIN["id"], "banned": 1, "ban_reason": "spam", "ban_until": None}
    )
    monkeypatch.setattr(backends, "get_users_repo", lambda session=None: repo)
    with pytest.raises(AgentError) as caught:
        await ops_auth.ensure_system_admin(ADMIN)

    assert caught.value.code == "USER_BANNED"
    assert caught.value.status_code == 403
    assert caught.value.headers.get("X-Ban-Reason") == "spam"


@pytest.mark.asyncio
async def test_ensure_system_admin_maps_missing_user_to_ai_forbidden(monkeypatch) -> None:
    from db import backends

    repo = _GuardUsersRepo(None)
    monkeypatch.setattr(backends, "get_users_repo", lambda session=None: repo)
    with pytest.raises(AgentError) as caught:
        await ops_auth.ensure_system_admin(DEPARTMENT)

    assert caught.value.code == "AI_FORBIDDEN"
    assert caught.value.status_code == 403
    assert repo.oids == [DEPARTMENT["id"]]


@pytest.mark.asyncio
async def test_ensure_system_admin_fails_closed(monkeypatch) -> None:
    """校验逻辑自身抛异常也视为拒绝：错误方向只能是「不放行」。"""
    from db import backends

    repo = _GuardUsersRepo(error=RuntimeError("repo down"))
    monkeypatch.setattr(backends, "get_users_repo", lambda session=None: repo)
    with pytest.raises(AgentError) as caught:
        await ops_auth.ensure_system_admin(ADMIN)

    assert caught.value.code == "AI_FORBIDDEN"
    assert caught.value.status_code == 403


@pytest.mark.asyncio
async def test_ensure_system_admin_passes_for_non_admin_active_user(monkeypatch) -> None:
    from db import backends

    repo = _GuardUsersRepo({"_id": DEPARTMENT["id"], "banned": 0})
    monkeypatch.setattr(backends, "get_users_repo", lambda session=None: repo)
    await ops_auth.ensure_system_admin(DEPARTMENT)
    assert repo.oids == [DEPARTMENT["id"]]


# ---------------------------------------------------------------------------
# fs_write 预览
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fs_write_prepare_diff_for_existing_file(monkeypatch) -> None:
    monkeypatch.setattr(
        file_ops,
        "preview_file",
        lambda path: {
            "kind": "text",
            "mime": "text/plain",
            "size": 4,
            "content": "a\nb\n",
            "encoding": "utf-8",
            "truncated": False,
        },
    )

    draft = await _prepare("fs_write", path="/etc/x.conf", content="a\nc\n")

    assert draft.preview["kind"] == "diff"
    assert draft.preview["path"] == "/etc/x.conf"
    assert draft.preview["truncated"] is False
    diff = draft.preview["diff"]
    assert "-b" in diff and "+c" in diff
    assert draft.summary.startswith("写入 /etc/x.conf")
    assert len(draft.summary) <= 200


@pytest.mark.asyncio
async def test_fs_write_prepare_new_file(monkeypatch) -> None:
    def _missing(path):
        raise file_ops.FileOpError(404, "路径不存在")

    monkeypatch.setattr(file_ops, "preview_file", _missing)

    draft = await _prepare("fs_write", path="/tmp/new.conf", content="x\ny\n")

    assert draft.preview["kind"] == "new_file"
    assert draft.preview["path"] == "/tmp/new.conf"
    assert draft.preview["lines"] == 2
    assert draft.preview["content"] == "x\ny\n"


@pytest.mark.asyncio
async def test_fs_write_prepare_truncates_huge_diff(monkeypatch) -> None:
    monkeypatch.setattr(
        file_ops,
        "preview_file",
        lambda path: {"kind": "text", "content": "", "truncated": False, "size": 0},
    )

    draft = await _prepare("fs_write", path="/tmp/big.log", content="x\n" * 30000)

    assert draft.preview["kind"] == "diff"
    assert draft.preview["truncated"] is True
    assert len(draft.preview["diff"]) == ops_tools.DIFF_MAX_CHARS


@pytest.mark.asyncio
async def test_fs_write_refuses_binary_target(monkeypatch) -> None:
    monkeypatch.setattr(
        file_ops,
        "preview_file",
        lambda path: {"kind": "binary", "content": None, "truncated": False},
    )

    with pytest.raises(AgentError) as caught:
        await _prepare("fs_write", path="/tmp/a.bin", content="text")

    assert caught.value.code == "AI_AGENT_UNSUPPORTED_FILE"


# ---------------------------------------------------------------------------
# 其余写工具预览
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fs_delete_prepare_counts_entries(monkeypatch) -> None:
    monkeypatch.setattr(
        ops_tools, "_count_delete_entries", lambda path, recursive: (3, False)
    )
    draft = await _prepare("fs_delete", path="/tmp/cache", recursive=True)

    assert draft.preview == {
        "kind": "delete",
        "path": "/tmp/cache",
        "entries": 3,
        "entries_truncated": False,
    }


@pytest.mark.asyncio
async def test_fs_delete_prepare_does_not_reject_huge_tree(monkeypatch) -> None:
    """条目 >10000 由服务层拒绝：预览只标记，不提前失败（契约 §4.2）。"""
    monkeypatch.setattr(
        ops_tools, "_count_delete_entries", lambda path, recursive: (10001, True)
    )
    draft = await _prepare("fs_delete", path="/tmp/huge", recursive=True)

    assert draft.preview["entries"] == 10001
    assert draft.preview["entries_truncated"] is True


def test_count_delete_entries_real_files(tmp_path) -> None:
    """真文件小样本：目录递归计数、单文件算 1、不存在算 0。"""
    root = tmp_path / "tree"
    (root / "nested").mkdir(parents=True)
    (root / "a.txt").write_text("a", encoding="utf-8")
    (root / "nested" / "b.txt").write_text("b", encoding="utf-8")

    assert ops_tools._count_delete_entries(str(root), True) == (3, False)
    assert ops_tools._count_delete_entries(str(root), False) == (1, False)
    assert ops_tools._count_delete_entries(str(tmp_path / "nope"), False) == (0, False)


@pytest.mark.asyncio
async def test_fs_chmod_prepare_reports_octal_transition(monkeypatch) -> None:
    monkeypatch.setattr(
        file_ops, "stat_entry", lambda path: {"path": "/etc/x", "mode": 0o644}
    )

    draft = await _prepare("fs_chmod", path="/etc/x", mode=0o755)

    assert draft.preview == {
        "kind": "chmod",
        "path": "/etc/x",
        "from": "0o644",
        "to": "0o755",
    }


@pytest.mark.asyncio
async def test_ssh_exec_prepare_names_configured_target() -> None:
    draft = await _prepare("ssh_exec", command="systemctl status caddy")

    assert draft.preview["kind"] == "command"
    assert draft.preview["command"] == "systemctl status caddy"
    assert draft.preview["target"].count(":") == 1  # user@host:port
    assert "systemctl" not in draft.summary  # summary 只说明「在哪执行」


# ---------------------------------------------------------------------------
# ssh_exec：参数上限与输出截断
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ssh_exec_rejects_overlong_command() -> None:
    with pytest.raises(AgentError) as caught:
        await ssh_exec.run_once("x" * (ssh_exec.MAX_COMMAND_CHARS + 1))

    assert caught.value.code == "AI_AGENT_BAD_ARGUMENT"
    assert caught.value.status_code == 400


@pytest.mark.asyncio
async def test_ssh_exec_rejects_overlong_timeout() -> None:
    with pytest.raises(AgentError) as caught:
        await ssh_exec.run_once("ls", timeout=ssh_exec.MAX_TIMEOUT_SECONDS + 1)

    assert caught.value.code == "AI_AGENT_BAD_ARGUMENT"


@pytest.mark.asyncio
async def test_ssh_exec_rejects_empty_command() -> None:
    with pytest.raises(AgentError):
        await ssh_exec.run_once("   ")


@pytest.mark.asyncio
async def test_ssh_exec_clips_streams_and_closes(monkeypatch) -> None:
    class _FakeConnection:
        def __init__(self) -> None:
            self.calls: list[tuple] = []
            self.closed = False

        async def run(self, command, *, check, timeout):
            self.calls.append((command, check, timeout))
            return SimpleNamespace(
                exit_status=2,
                stdout=b"a" * (ssh_exec.MAX_STREAM_CHARS + 500),
                stderr=b"boom",
            )

        def close(self) -> None:
            self.closed = True

    connection = _FakeConnection()

    async def _connect():
        return connection

    monkeypatch.setattr(ssh_exec.ssh_bridge, "connect", _connect)

    result = await ssh_exec.run_once("false", timeout=5)

    assert connection.calls == [("false", False, 5.0)]
    assert connection.closed is True
    assert result["exit_status"] == 2
    assert len(result["stdout"]) == ssh_exec.MAX_STREAM_CHARS
    assert result["stderr"] == "boom"
    assert result["truncated"] == {"stdout": True, "stderr": False}
    assert result["target"].startswith("root@")


@pytest.mark.asyncio
async def test_ssh_exec_translates_channel_failure(monkeypatch) -> None:
    class _Broken:
        async def run(self, *args, **kwargs):
            raise OSError("connection refused")

        def close(self) -> None:
            pass

    async def _connect():
        return _Broken()

    monkeypatch.setattr(ssh_exec.ssh_bridge, "connect", _connect)

    with pytest.raises(AgentError) as caught:
        await ssh_exec.run_once("ls")

    assert caught.value.code == "AI_AGENT_SSH_FAILED"
    assert caught.value.status_code == 502


# ---------------------------------------------------------------------------
# 读工具：正常路径 + 结构上限
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fs_list_caps_entries_per_contract(monkeypatch) -> None:
    calls: list[dict] = []

    def _list_dir(path, *, offset=0, limit=500):
        calls.append({"path": path, "offset": offset, "limit": limit})
        return {
            "path": path,
            "offset": offset,
            "limit": limit,
            "total": 1,
            "entries": [{"name": "a.log", "type": "file"}],
        }

    monkeypatch.setattr(file_ops, "list_dir", _list_dir)

    data = await _impl(
        "fs_list", path="/var/log", limit=ops_tools.FS_LIST_MAX_ENTRIES + 500
    )

    assert calls == [
        {"path": "/var/log", "offset": 0, "limit": ops_tools.FS_LIST_MAX_ENTRIES}
    ]
    assert data["kind"] == "list"
    assert data["entries"] == [{"name": "a.log", "type": "file"}]


@pytest.mark.asyncio
async def test_fs_read_clips_text_and_flags_truncation(monkeypatch) -> None:
    monkeypatch.setattr(
        file_ops,
        "preview_file",
        lambda path: {
            "kind": "text",
            "mime": "text/plain",
            "size": 20000,
            "encoding": "utf-8",
            "content": "z" * 20000,
            "truncated": True,
        },
    )

    data = await _impl("fs_read", path="/var/log/big.log", max_bytes=9000)

    assert data["kind"] == "text"
    assert data["truncated"] is True
    assert len(data["content"]) < ops_tools.MAX_TOOL_RESULT_CHARS


@pytest.mark.asyncio
async def test_fs_read_supports_offset_paging(monkeypatch) -> None:
    content = "0123456789" * 2000
    monkeypatch.setattr(
        file_ops,
        "preview_file",
        lambda path: {
            "kind": "text",
            "mime": "text/plain",
            "size": len(content),
            "encoding": "utf-8",
            "content": content,
            "truncated": False,
        },
    )

    first = await _impl("fs_read", path="/var/log/big.log", max_bytes=9000)
    second = await _impl(
        "fs_read",
        path="/var/log/big.log",
        max_bytes=9000,
        offset=first["next_offset"],
    )

    assert first["content"].startswith("0123456789")
    assert first["next_offset"] == 9000
    assert second["offset"] == 9000
    assert second["content"].startswith(content[9000:9010])


@pytest.mark.asyncio
async def test_fs_edit_replaces_unique_text(monkeypatch) -> None:
    written: list[tuple] = []

    monkeypatch.setattr(
        file_ops,
        "preview_file",
        lambda path: {
            "kind": "text",
            "encoding": "utf-8",
            "content": "alpha\nbeta\ngamma\n",
            "truncated": False,
        },
    )

    def _write(path, content, encoding, *, create=False):
        written.append((path, content, encoding, create))
        return {"path": path, "bytes": len(content)}

    monkeypatch.setattr(file_ops, "write_text", _write)

    data = await _impl(
        "fs_edit", path="/www/zvp5/x.py", old_string="beta", new_string="BETA"
    )

    assert data["kind"] == "edited"
    assert data["replacements"] == 1
    assert written == [("/www/zvp5/x.py", "alpha\nBETA\ngamma\n", "utf-8", False)]
    assert "-beta" in data["diff"] and "+BETA" in data["diff"]


@pytest.mark.asyncio
async def test_fs_edit_rejects_ambiguous_and_missing(monkeypatch) -> None:
    monkeypatch.setattr(
        file_ops,
        "preview_file",
        lambda path: {
            "kind": "text",
            "encoding": "utf-8",
            "content": "x x",
            "truncated": False,
        },
    )

    with pytest.raises(AgentError) as ambiguous:
        await _impl(
            "fs_edit", path="/www/zvp5/x.py", old_string="x", new_string="y"
        )
    assert ambiguous.value.code == "AI_AGENT_EDIT_AMBIGUOUS"

    with pytest.raises(AgentError) as missing:
        await _impl(
            "fs_edit", path="/www/zvp5/x.py", old_string="z", new_string="y"
        )
    assert missing.value.code == "AI_AGENT_EDIT_NOT_FOUND"


@pytest.mark.asyncio
async def test_fs_grep_and_glob_find_matches(tmp_path, monkeypatch) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "a.py").write_text("hello World\nsecond line\n", encoding="utf-8")
    (tmp_path / "sub" / "b.py").write_text("world again\n", encoding="utf-8")
    (tmp_path / "note.txt").write_text("world in txt\n", encoding="utf-8")
    monkeypatch.setattr(file_ops, "resolve_path", lambda path: str(path))

    grep = await _impl(
        "fs_grep", pattern="world", path=str(tmp_path), include="*.py"
    )
    globbed = await _impl("fs_glob", pattern="*.py", path=str(tmp_path))

    assert grep["count"] == 2
    assert {m["path"] for m in grep["matches"]} == {
        str(tmp_path / "a.py"),
        str(tmp_path / "sub" / "b.py"),
    }
    assert sorted(globbed["paths"]) == [
        str(tmp_path / "a.py"),
        str(tmp_path / "sub" / "b.py"),
    ]


@pytest.mark.asyncio
async def test_fs_stats_result_is_capped(monkeypatch) -> None:
    monkeypatch.setattr(
        file_ops,
        "stat_entry",
        lambda path: {"path": path, "blob": "a" * (ops_tools.MAX_TOOL_RESULT_CHARS + 500)},
    )

    data = await _impl("fs_stat", path="/var/log")

    assert data["truncated"] is True
    assert len(data["content"]) == ops_tools.MAX_TOOL_RESULT_CHARS


@pytest.mark.asyncio
async def test_service_errors_become_agent_errors(monkeypatch) -> None:
    def _exists(path):
        raise file_ops.FileOpError(409, "目标已存在")

    monkeypatch.setattr(file_ops, "make_dir", _exists)

    with pytest.raises(AgentError) as caught:
        await _impl("fs_mkdir", path="/etc")

    assert caught.value.code == "AI_AGENT_TOOL_FAILED"
    assert caught.value.status_code == 409
    assert caught.value.message == "目标已存在"


@pytest.mark.asyncio
async def test_ssh_exec_impl_audits_and_caps(monkeypatch) -> None:
    """SSH 执行必须留审计，且 detail 只含命令与退出码。"""
    audited: list[dict] = []

    async def _run_once(command, *, timeout=30.0):
        assert timeout == 20.0
        return {
            "exit_status": 0,
            "stdout": "ok",
            "stderr": "",
            "truncated": {"stdout": False, "stderr": False},
            "target": "root@127.0.0.1:22",
        }

    async def _audit(operator, *, action, detail, log_type):
        audited.append(
            {"operator": operator, "action": action, "detail": detail, "type": log_type}
        )

    monkeypatch.setattr(ops_tools.ssh_exec, "run_once", _run_once)
    monkeypatch.setattr(ops_tools, "audit_system_op", _audit)

    data = await _impl(
        "ssh_exec", command="systemctl restart caddy --password=hunter2", timeout=20
    )

    assert data["exit_status"] == 0
    assert audited == [
        {
            "operator": ADMIN["id"],
            "action": "agent_ssh_exec",
            "detail": "exit=0 cmd=systemctl restart caddy --password=<redacted>",
            "type": "system_ssh_command",
        }
    ]


# ---------------------------------------------------------------------------
# 凭证/受保护资源拦截（agent host_exec / ssh_exec）
# ---------------------------------------------------------------------------


@pytest.fixture
def credential_logs(monkeypatch):
    entries: list[dict] = []

    class StubLog:
        def __init__(self, **kwargs) -> None:
            self.kwargs = kwargs

        async def insert_log(self):
            entries.append(self.kwargs)

    async def zero_count(_oid, **_kwargs):
        return 0

    async def no_names(oids):
        return {}

    monkeypatch.setattr(credential_guard, "ZVMSLog", StubLog)
    monkeypatch.setattr(ssh_danger, "recent_refusal_count", zero_count)
    monkeypatch.setattr(ops_tools, "resolve_names", no_names)
    return entries


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool_name,source",
    [("ssh_exec", "agent_ssh_exec"), ("host_exec", "agent_host_exec")],
)
@pytest.mark.parametrize(
    "command",
    [
        "cat /www/zvp5/backend/ssh_key",
        "cat settings.py",
        "cat .env",
        "SELECT * FROM AI_MESSAGES",
    ],
)
async def test_exec_tools_refuse_protected_resources(
    tool_name: str, source: str, command: str, monkeypatch, credential_logs
) -> None:
    module = ops_tools.ssh_exec if tool_name == "ssh_exec" else ops_tools.host_exec
    called: list[str] = []

    async def _run_once(cmd, *, timeout=30.0):
        called.append(cmd)
        raise AssertionError("run_once must not be called")

    monkeypatch.setattr(module, "run_once", _run_once)

    with pytest.raises(AgentError) as caught:
        await _impl(tool_name, command=command)

    assert caught.value.code == "AI_AGENT_CREDENTIAL_BLOCKED"
    assert caught.value.status_code == 403
    assert called == []
    assert len(credential_logs) == 1
    entry = credential_logs[0]
    assert entry["type"] == log_events.SYSTEM_SSH_CREDENTIAL_REFUSED
    assert entry["level"] == "warning"
    payload = json.loads(entry["data"])
    assert payload["source"] == source
    assert payload["stage"] == "input"
    assert payload["reason"] == "credential_access"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool_name,source",
    [("ssh_exec", "agent_ssh_exec"), ("host_exec", "agent_host_exec")],
)
async def test_exec_tools_still_run_safe_commands(
    tool_name: str, source: str, monkeypatch, credential_logs
) -> None:
    module = ops_tools.ssh_exec if tool_name == "ssh_exec" else ops_tools.host_exec

    async def _run_once(cmd, *, timeout=30.0):
        return {
            "exit_status": 0,
            "stdout": "active\n",
            "stderr": "",
            "truncated": {"stdout": False, "stderr": False},
            "target": "root@127.0.0.1:22",
        }

    async def _audit(*args, **kwargs):
        return None

    monkeypatch.setattr(module, "run_once", _run_once)
    monkeypatch.setattr(ops_tools, "audit_system_op", _audit)

    data = await _impl(tool_name, command="systemctl is-active caddy")

    assert data["stdout"] == "active\n"
    assert credential_logs == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool_name,source",
    [("ssh_exec", "agent_ssh_exec"), ("host_exec", "agent_host_exec")],
)
async def test_exec_tools_block_protected_output(
    tool_name: str, source: str, monkeypatch, credential_logs
) -> None:
    module = ops_tools.ssh_exec if tool_name == "ssh_exec" else ops_tools.host_exec

    async def _run_once(cmd, *, timeout=30.0):
        return {
            "exit_status": 0,
            "stdout": "-----BEGIN RSA " "PRIVATE KEY-----\nMIIEsecret\n",
            "stderr": "",
            "truncated": {"stdout": False, "stderr": False},
            "target": "root@127.0.0.1:22",
        }

    async def _audit(*args, **kwargs):
        return None

    monkeypatch.setattr(module, "run_once", _run_once)
    monkeypatch.setattr(ops_tools, "audit_system_op", _audit)

    data = await _impl(tool_name, command="echo something")

    placeholder = ops_tools.AGENT_OUTPUT_BLOCKED_PLACEHOLDER
    assert data["stdout"] == placeholder
    assert data["stderr"] == placeholder
    assert "BEGIN RSA PRIVATE KEY" not in json.dumps(data)
    assert len(credential_logs) == 1
    payload = json.loads(credential_logs[0]["data"])
    assert credential_logs[0]["type"] == log_events.SYSTEM_SSH_CREDENTIAL_REFUSED
    assert payload["source"] == source
    assert payload["stage"] == "output"
    assert payload["pattern"] == "private_key_pem"


def test_host_exec_env_is_sanitized(monkeypatch) -> None:
    monkeypatch.setenv("ZVP5_ORACLE_PASSWORD", "secret-value")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("TNS_ADMIN", "/opt/oracle")
    monkeypatch.setenv("ORACLE_HOME", "/opt/oracle")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")

    env = host_exec.sanitized_env()

    assert "ZVP5_ORACLE_PASSWORD" not in env
    assert "OPENAI_API_KEY" not in env
    assert "TNS_ADMIN" not in env
    assert "ORACLE_HOME" not in env
    assert env["PATH"] == "/usr/bin:/bin"


def test_redact_masks_tight_short_option_and_auth_headers() -> None:
    assert "s3cret" not in ops_tools.redact("mysql -ps3cret -u root")
    assert "abcdef" not in ops_tools.redact(
        "curl -H 'Authorization: Bearer abcdef' https://x"
    )
    assert "YWJj" not in ops_tools.redact(
        "curl -H 'Authorization: Basic YWJj' https://x"
    )
    assert "tok123" not in ops_tools.redact("curl --token=tok123 x")


def test_host_exec_env_sanitizes_extended_secret_roots(monkeypatch) -> None:
    monkeypatch.setenv("MYSQL_PWD", "mysql-secret")
    monkeypatch.setenv("JWT_SECRET", "jwt-secret")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/tmp/cred.json")
    monkeypatch.setenv("ORACLE_WALLET_DIR", "/tmp/wallet")
    monkeypatch.setenv("HOME", "/home/test")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")

    env = host_exec.sanitized_env()

    for blocked in (
        "MYSQL_PWD",
        "JWT_SECRET",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "ORACLE_WALLET_DIR",
    ):
        assert blocked not in env
    assert env["HOME"] == "/home/test"
    assert env["LANG"] == "C.UTF-8"
    assert env["PATH"] == "/usr/bin:/bin"


@pytest.mark.asyncio
async def test_host_exec_run_once_refuses_protected_command(monkeypatch) -> None:
    async def _spawn(*args, **kwargs):
        raise AssertionError("subprocess must not be started")

    monkeypatch.setattr(host_exec.asyncio, "create_subprocess_shell", _spawn)

    with pytest.raises(AgentError) as caught:
        await host_exec.run_once("cat /etc/shadow")

    assert caught.value.code == "AI_AGENT_CREDENTIAL_BLOCKED"
    assert caught.value.status_code == 403

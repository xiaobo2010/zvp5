"""Stage 2 Web SSH 终端的离线用例。

不连真 sshd、不连真库：SSH 连接经 ``ssh_bridge._connect_factory`` 换成替身，
双人授权校验与审计在路由命名空间使用桩。覆盖契约 §2.2-§2.4：ticket 生命周期、
WS 协议帧、并发/尺寸硬约束、审计不含终端内容。

运行方式：``.venv/bin/python -m pytest tests/test_v4242_ssh.py -q``
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from db import backends
from routers import system_ssh_router
from services import credential_guard, log_events, ssh_bridge
from util.dual_auth import DualAuthError
from util.object_id import get_current_user

OPERATOR = "000000000000000000000001"
APPROVER = "000000000000000000000002"
WS_PATH = "/api/system/ssh/ws"


class FakeReader:
    """``process.stdout`` 替身：先输出预置分片，之后阻塞到 close/push 才返回。"""

    def __init__(self, chunks=(), eof: bool = False) -> None:
        self._chunks = list(chunks)
        self._pushed: list[bytes] = []
        self._eof = eof
        self._wake = asyncio.Event()
        self.read_sizes: list[int] = []

    def push(self, chunk: bytes) -> None:
        self._pushed.append(chunk)
        self._wake.set()

    async def read(self, n: int) -> bytes:
        self.read_sizes.append(n)
        while True:
            if self._chunks:
                return self._chunks.pop(0)
            if self._pushed:
                return self._pushed.pop(0)
            if self._eof:
                return b""
            await self._wake.wait()
            self._wake.clear()

    def open_eof(self) -> None:
        self._eof = True
        self._wake.set()


class FakeWriter:
    def __init__(self) -> None:
        self.written: list[bytes] = []
        self.drains = 0
        self.on_write = None

    def write(self, data: bytes) -> None:
        self.written.append(data)
        if self.on_write is not None:
            self.on_write(data)

    async def drain(self) -> None:
        self.drains += 1


class FakeProcess:
    def __init__(self, chunks=(), eof: bool = False) -> None:
        self.stdout = FakeReader(chunks, eof=eof)
        self.stdin = FakeWriter()
        self.sizes: list[tuple[int, int]] = [(ssh_bridge.DEFAULT_COLS, ssh_bridge.DEFAULT_ROWS)]
        self.closed = False

    def change_terminal_size(self, cols: int, rows: int) -> None:
        self.sizes.append((cols, rows))

    async def wait(self):
        return type("Completed", (), {"exit_status": 0})()

    def close(self) -> None:
        self.closed = True
        self.stdout.open_eof()


class FakeConnection:
    def __init__(self, chunks=(), eof: bool = False) -> None:
        self.process = FakeProcess(chunks, eof=eof)
        self.closed = False
        self.create_kwargs: dict = {}

    async def create_process(self, **kwargs):
        self.create_kwargs = kwargs
        return self.process

    def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def _fresh_process_state(monkeypatch):
    """ticket 与并发计数都是进程内状态，用例间必须清空。"""
    monkeypatch.setattr(ssh_bridge, "_tickets", {})
    monkeypatch.setattr(ssh_bridge, "_registry", ssh_bridge.SessionRegistry())
    credential_guard.clear_blocked_users()
    yield
    credential_guard.clear_blocked_users()


@pytest.fixture
def env(monkeypatch):
    audits: list[dict] = []
    commands: list[dict] = []

    class StubCommandLog:
        """``ZVMSLog`` 替身：命令审计在后台任务里写，落进列表供断言。"""

        def __init__(self, **kwargs) -> None:
            self.kwargs = kwargs

        async def insert_log(self):
            commands.append(self.kwargs)

    monkeypatch.setattr(system_ssh_router, "ZVMSLog", StubCommandLog)
    monkeypatch.setattr(credential_guard, "ZVMSLog", StubCommandLog)

    class StubAppLogsRepo:
        async def count_by_user_ltype(self, user_oid, ltype, since_ts, contains=None):
            return sum(
                1
                for item in commands
                if item.get("type") == ltype and item.get("user") == user_oid
            )

    monkeypatch.setattr(
        backends, "get_applogs_repo", lambda session=None: StubAppLogsRepo()
    )

    class StubUsersRepo:
        async def get_by_oid(self, oid):
            return {"_id": OPERATOR, "id": "20240101", "roles": ["admin"]}

        async def get_names(self, oids):
            return {oid: "运维管理员" for oid in oids if oid == OPERATOR}

    monkeypatch.setattr(backends, "get_users_repo", lambda session=None: StubUsersRepo())

    async def permissions(user):
        return list(user.get("roles") or [])

    monkeypatch.setattr(system_ssh_router, "get_user_permissions", permissions)

    async def not_blocked(user_oid, **kwargs):
        return False

    monkeypatch.setattr(system_ssh_router.ssh_danger, "is_blocked", not_blocked)

    async def approve(operator, code, *, action):
        approve.calls.append((operator, code, action))
        return APPROVER

    approve.calls = []
    monkeypatch.setattr(system_ssh_router, "require_dual_auth", approve)

    async def audit(operator_oid, *, action, detail="", log_type="system_op", level="warning"):
        audits.append(
            {
                "operator": operator_oid,
                "action": action,
                "detail": detail,
                "type": log_type,
                "level": level,
            }
        )

    monkeypatch.setattr(system_ssh_router, "audit_system_op", audit)

    def install_ssh(chunks=(), eof: bool = False):
        connection = FakeConnection(chunks, eof=eof)

        async def factory(target):
            connection.target = target
            return connection

        monkeypatch.setattr(ssh_bridge, "_connect_factory", factory)
        return connection

    app = FastAPI()
    app.include_router(system_ssh_router.router, prefix="/api/system/ssh")
    app.dependency_overrides[get_current_user] = lambda: {"id": OPERATOR, "per": ["admin"]}

    return SimpleNamespace(
        app=app,
        client=TestClient(app),
        audits=audits,
        commands=commands,
        approve=approve,
        install_ssh=install_ssh,
    )


def _ticket(ttl_seconds=None) -> str:
    return ssh_bridge.issue_ticket(OPERATOR, APPROVER, ttl_seconds=ttl_seconds)[0]


# ---------------------------------------------------------------------------
# 1. POST /session
# ---------------------------------------------------------------------------


def test_session_requires_login():
    """未带凭据：认证依赖直接 401（端点存在，不是 404）。"""
    app = FastAPI()
    app.include_router(system_ssh_router.router, prefix="/api/system/ssh")

    response = TestClient(app).post(
        "/api/system/ssh/session", json={"totp_code": "123456"}
    )

    assert response.status_code == 401


def test_session_rejects_non_admin(env):
    env.app.dependency_overrides[get_current_user] = lambda: {
        "id": OPERATOR,
        "per": ["student"],
    }

    response = env.client.post("/api/system/ssh/session", json={"totp_code": "123456"})

    assert response.status_code == 403
    assert response.json()["detail"] == "权限不足"
    assert env.approve.calls == []


def test_session_propagates_dual_auth_rejection(env, monkeypatch):
    async def reject(operator, code, *, action):
        raise DualAuthError(403, "动态码无效或已过期")

    monkeypatch.setattr(system_ssh_router, "require_dual_auth", reject)

    response = env.client.post("/api/system/ssh/session", json={"totp_code": "000000"})

    assert response.status_code == 403
    assert response.json()["detail"] == "动态码无效或已过期"


def test_session_issues_single_use_ticket(env):
    response = env.client.post("/api/system/ssh/session", json={"totp_code": "123456"})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok" and body["code"] == 200
    assert body["data"]["expires_in"] == 120
    ticket = body["data"]["ticket"]
    assert isinstance(ticket, str) and len(ticket) >= 32

    # 发放 ticket 用的动作标识固定为 web_ssh（审计可按此回溯）。
    assert [call[2] for call in env.approve.calls] == ["web_ssh"]

    entry = ssh_bridge.consume_ticket(ticket)
    assert entry is not None and entry.operator_oid == OPERATOR
    assert entry.approver_oid == APPROVER
    # 没传 target：ticket 绑定默认目标（WS 侧只认 ticket 里的落点）。
    assert entry.target_id == ssh_bridge.load_target().id
    # 单次消费：第二次必然拿不到。
    assert ssh_bridge.consume_ticket(ticket) is None


# ---------------------------------------------------------------------------
# 2. ticket 生命周期与 WS 关闭码
# ---------------------------------------------------------------------------


def test_expired_ticket_closes_ws_with_4401(env):
    env.install_ssh()
    expired = _ticket(ttl_seconds=-1)

    with pytest.raises(WebSocketDisconnect) as excinfo:
        with env.client.websocket_connect(f"{WS_PATH}?ticket={expired}") as ws:
            ws.receive_json()

    assert excinfo.value.code == ssh_bridge.WS_CLOSE_UNAUTHORIZED == 4401


def test_reused_ticket_closes_ws_with_4401(env):
    env.install_ssh()
    ticket = _ticket()

    with env.client.websocket_connect(f"{WS_PATH}?ticket={ticket}"):
        pass

    with pytest.raises(WebSocketDisconnect) as excinfo:
        with env.client.websocket_connect(f"{WS_PATH}?ticket={ticket}") as ws:
            ws.receive_json()

    assert excinfo.value.code == 4401


def test_missing_ticket_closes_ws_with_4401(env):
    with pytest.raises(WebSocketDisconnect) as excinfo:
        with env.client.websocket_connect(WS_PATH) as ws:
            ws.receive_json()

    assert excinfo.value.code == 4401


# ---------------------------------------------------------------------------
# 3. WS 协议
# ---------------------------------------------------------------------------


def test_input_is_forwarded_and_resize_applies_and_ping_gets_pong(env):
    connection = env.install_ssh()

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        ws.send_json({"type": "input", "data": "ls\n"})
        ws.send_json({"type": "resize", "cols": 120, "rows": 32})
        ws.send_json({"type": "ping"})
        # 帧按序处理 ⇒ 收到 pong 就说明前两帧已经生效。
        assert ws.receive_json() == {"type": "pong"}

        process = connection.process
        assert process.stdin.written == [b"ls\n"]
        assert process.stdin.drains == 1
        assert process.sizes[-1] == (120, 32)

    assert connection.closed is True
    assert connection.process.closed is True


def test_initial_process_uses_pty(env):
    connection = env.install_ssh()

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}

    kwargs = connection.create_kwargs
    assert kwargs["term_type"] == "xterm-256color"
    assert kwargs["term_size"] == (ssh_bridge.DEFAULT_COLS, ssh_bridge.DEFAULT_ROWS)
    # 目标只来自服务端配置：没传 target 时就是默认目标，客户端无法指定。
    assert connection.target == ssh_bridge.load_target()
    assert connection.target.id == ssh_bridge.load_target().id


def test_output_is_split_into_bounded_chunks(env):
    connection = env.install_ssh(chunks=[b"hello", b" world"])

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        assert ws.receive_json() == {"type": "output", "data": "hello"}
        assert ws.receive_json() == {"type": "output", "data": " world"}

    assert connection.process.stdout.read_sizes
    assert all(size == ssh_bridge.MAX_OUTPUT_CHUNK_BYTES for size in connection.process.stdout.read_sizes)


def test_oversized_input_is_rejected_not_forwarded(env):
    connection = env.install_ssh()

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        ws.send_json({"type": "input", "data": "a" * (ssh_bridge.MAX_INPUT_BYTES + 1)})
        ws.send_json({"type": "ping"})
        error = ws.receive_json()
        assert error["type"] == "error" and "8KB" in error["detail"]
        assert ws.receive_json() == {"type": "pong"}

    assert connection.process.stdin.written == []


def test_shell_exit_sends_exit_frame_and_closes(env):
    env.install_ssh(chunks=[b"bye\r\n"], eof=True)

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        assert ws.receive_json() == {"type": "output", "data": "bye\r\n"}
        assert ws.receive_json() == {"type": "exit", "code": 0}
        with pytest.raises(WebSocketDisconnect) as excinfo:
            ws.receive_json()

    assert excinfo.value.code == 1000


def test_unknown_message_type_returns_error_frame(env):
    env.install_ssh()

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        ws.send_json({"type": "shutdown"})
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "error"
        assert ws.receive_json() == {"type": "pong"}


def test_third_session_for_same_operator_is_denied(env):
    env.install_ssh()
    tickets = [_ticket() for _ in range(3)]

    with env.client.websocket_connect(f"{WS_PATH}?ticket={tickets[0]}"):
        with env.client.websocket_connect(f"{WS_PATH}?ticket={tickets[1]}"):
            with env.client.websocket_connect(
                f"{WS_PATH}?ticket={tickets[2]}"
            ) as ws:
                assert ws.receive_json() == {
                    "type": "error",
                    "detail": "并发会话已达上限",
                }
                with pytest.raises(WebSocketDisconnect) as excinfo:
                    ws.receive_json()

    assert excinfo.value.code == ssh_bridge.WS_CLOSE_LIMIT == 4429
    # 被拒的会话不占配额：前两条退出后计数归零。
    assert ssh_bridge.registry().snapshot() == (0, ssh_bridge.MAX_SESSIONS_TOTAL)


# ---------------------------------------------------------------------------
# 4. 审计
# ---------------------------------------------------------------------------


def test_connect_and_close_are_audited_without_terminal_content(env):
    """open/close 审计只写会话事件；命令原文走单独的 ``system_ssh_command``。"""
    env.install_ssh(chunks=[b"TOPSECRET-OUTPUT\n"])

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        assert ws.receive_json() == {"type": "output", "data": "TOPSECRET-OUTPUT\n"}
        ws.send_json({"type": "input", "data": "secret-input\n"})
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}

    details = [entry["detail"] for entry in env.audits]
    assert any(detail.startswith("open") for detail in details)
    assert any(detail.startswith("close") for detail in details)
    assert all(entry["type"] == "system_ssh" for entry in env.audits)
    assert all(entry["action"] == "web_ssh" for entry in env.audits)
    assert all(entry["operator"] == OPERATOR for entry in env.audits)

    joined = " ".join(details)
    assert "TOPSECRET" not in joined
    assert "secret-input" not in joined


def test_executed_commands_are_audited_as_their_own_log_type(env):
    """命令原文进 ``system_ssh_command``：这是审计要求，不是泄露。"""
    env.install_ssh()

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        ws.send_json({"type": "input", "data": "echo hi\r"})
        ws.send_json({"type": "input", "data": "cd /tmp\npwd\r"})
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}

    payloads = [json.loads(entry["data"]) for entry in env.commands]
    assert [payload["command"] for payload in payloads] == [
        "echo hi",
        "cd /tmp",
        "pwd",
    ]
    for entry in env.commands:
        assert entry["url"] == "system:web_ssh"
        assert entry["type"] == "system_ssh_command"
        assert entry["level"] == "info"
        # ``user`` 保持 oid：日志列表靠 users 连接出显示名。
        assert entry["user"] == OPERATOR
    assert payloads[0]["command"] == "echo hi"
    assert payloads[0]["operator"] == OPERATOR
    assert payloads[0]["operator_name"] == "运维管理员"
    assert payloads[0]["output"] == ""
    assert payloads[0]["output_truncated"] is False
    assert payloads[0]["session_id"]
    assert set(payloads[0]) == {
        "command",
        "operator",
        "operator_name",
        "output",
        "output_truncated",
        "session_id",
    }


def test_unfinished_line_is_not_audited_as_a_command(env):
    """没按回车的半行远端没有执行，不该留成命令。"""
    env.install_ssh()

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        ws.send_json({"type": "input", "data": "echo half"})
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}

    assert env.commands == []


def test_command_output_is_kept_in_the_command_audit(env):
    """每条命令的回显与该命令同条留档，且不会被拆成多条碎片。"""
    connection = env.install_ssh()
    connection.process.stdin.on_write = lambda _data: connection.process.stdout.push(
        b"hello from remote\r\n"
    )

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        ws.send_json({"type": "input", "data": "echo hi\r"})
        ws.send_json({"type": "ping"})
        while True:
            frame = ws.receive_json()
            if frame == {"type": "pong"}:
                break

    payload = json.loads(env.commands[0]["data"])
    assert payload["command"] == "echo hi"
    assert payload["output"] == "hello from remote\n"
    assert payload["output_truncated"] is False


def test_long_command_output_is_chunked_into_valid_json_rows(env):
    """超长回显拆成多条自身合法的 JSON 日志，不触碰单行 2000 字节列宽。"""
    long_output = "x" * 5000
    payloads = system_ssh_router._command_log_payloads(
        "cat big.log", OPERATOR, "运维管理员", long_output, False, "sess1"
    )
    assert len(payloads) > 1
    assert "".join(item["output"] for item in payloads) == long_output
    for index, item in enumerate(payloads, start=1):
        raw = json.dumps(item, ensure_ascii=False).encode("utf-8")
        assert len(raw) <= system_ssh_router.LOG_DATA_MAX_BYTES
        assert item["output_chunk"] == index
        assert item["output_chunks"] == len(payloads)


def test_command_audit_failure_never_breaks_the_terminal(env, monkeypatch):
    """审计是附加记录：写库失败时终端仍能使用。"""
    env.install_ssh()

    class BrokenLog:
        def __init__(self, **kwargs) -> None:
            pass

        async def insert_log(self):
            raise RuntimeError("db down")

    monkeypatch.setattr(system_ssh_router, "ZVMSLog", BrokenLog)

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        ws.send_json({"type": "input", "data": "ls\r"})
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}


def test_blocked_admin_cannot_open_ssh_terminal(env, monkeypatch):
    """24 小时内三次危险请求的禁令对管理员同样生效（会话与 WS 两道入口都挡）。"""
    async def blocked(_user_oid, **kwargs):
        return True

    monkeypatch.setattr(system_ssh_router.ssh_danger, "is_blocked", blocked)

    response = env.client.post(
        "/api/system/ssh/session", json={"totp_code": "123456"}
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "SSH_BLOCKED_DANGER_LIMIT"
    assert env.approve.calls == []

    ticket = _ticket()
    with pytest.raises(WebSocketDisconnect) as excinfo:
        with env.client.websocket_connect(f"{WS_PATH}?ticket={ticket}") as ws:
            assert ws.receive_json()["type"] == "error"
            ws.receive_json()

    assert excinfo.value.code == ssh_bridge.WS_CLOSE_BLOCKED == 4403
    blocked_logs = [item for item in env.commands if item["type"] == "system_ssh_blocked"]
    assert len(blocked_logs) == 2
    assert all(item["level"] == "warning" for item in blocked_logs)



# ---------------------------------------------------------------------------
# 5. 凭证/受保护资源拦截（输入侧 + 输出侧）
# ---------------------------------------------------------------------------


def _frames_until_pong(ws) -> list[dict]:
    frames: list[dict] = []
    while True:
        frame = ws.receive_json()
        if frame == {"type": "pong"}:
            return frames
        frames.append(frame)


def _credential_logs(env) -> list[dict]:
    return [
        item
        for item in env.commands
        if item.get("type") == log_events.SYSTEM_SSH_CREDENTIAL_REFUSED
    ]


def test_dangerous_command_input_is_refused_before_reaching_shell(env):
    connection = env.install_ssh()

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        ws.send_json({"type": "input", "data": "cat /www/zvp5/backend/ssh_key\r"})
        ws.send_json({"type": "ping"})
        frames = _frames_until_pong(ws)

    assert connection.process.stdin.written == []
    errors = [
        frame
        for frame in frames
        if frame.get("type") == "error"
        and frame.get("code") == "SSH_CREDENTIAL_BLOCKED"
    ]
    assert len(errors) == 1
    assert "受保护资源或凭证" in errors[0]["detail"]
    warnings = [
        frame
        for frame in frames
        if frame.get("type") == "output" and "已拦截" in frame.get("data", "")
    ]
    assert len(warnings) == 1
    assert not [c for c in env.commands if c.get("type") == "system_ssh_command"]
    logs = _credential_logs(env)
    assert len(logs) == 1
    assert logs[0]["level"] == "warning"
    payload = json.loads(logs[0]["data"])
    assert payload["source"] == "web_ssh_input"
    assert payload["stage"] == "input"
    assert payload["pattern"] == "credential_path_reference"
    assert payload["session_id"]
    assert payload["strikes"] == 1 and payload["blocked"] is False


def test_split_dangerous_input_sends_ctrl_u_instead_of_enter(env):
    connection = env.install_ssh()

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        ws.send_json({"type": "input", "data": "cat /www/zvp5/backend/ssh_key"})
        ws.send_json({"type": "ping"})
        assert _frames_until_pong(ws) == []
        first = b"".join(connection.process.stdin.written)
        assert first == b"cat /www/zvp5/backend/ssh_key"

        before = len(connection.process.stdin.written)
        ws.send_json({"type": "input", "data": "\r"})
        ws.send_json({"type": "ping"})
        frames = _frames_until_pong(ws)

    sent_after = b"".join(connection.process.stdin.written[before:])
    assert sent_after == b"\x15"
    assert b"\r" not in sent_after and b"\n" not in sent_after
    assert any(
        frame.get("type") == "error"
        and frame.get("code") == "SSH_CREDENTIAL_BLOCKED"
        for frame in frames
    )
    assert not [c for c in env.commands if c.get("type") == "system_ssh_command"]
    assert len(_credential_logs(env)) == 1


def test_third_credential_refusal_blocks_and_closes_terminal(env):
    env.install_ssh()
    dangerous = {"type": "input", "data": "cat settings.py\r"}

    with pytest.raises(WebSocketDisconnect) as excinfo:
        with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
            for _ in range(2):
                ws.send_json(dangerous)
                ws.send_json({"type": "ping"})
                _frames_until_pong(ws)
            ws.send_json(dangerous)
            while True:
                ws.receive_json()

    assert excinfo.value.code == ssh_bridge.WS_CLOSE_BLOCKED == 4403
    assert len(_credential_logs(env)) == 3
    blocked_logs = [
        item for item in env.commands if item.get("type") == "system_ssh_blocked"
    ]
    assert len(blocked_logs) == 1
    payload = json.loads(blocked_logs[0]["data"])
    assert payload["reason"] == "threshold_reached"
    assert payload["strikes"] == 3
    assert payload["source"] == "web_ssh_input"


def test_private_key_output_is_suppressed_and_audited_without_secret(env):
    pem = b"-----BEGIN RSA " b"PRIVATE KEY-----\nMIIESECRETKEYMATERIAL\n"
    env.install_ssh(chunks=[pem])

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        ws.send_json({"type": "input", "data": "echo hi\r"})
        frames: list[dict] = []
        for _ in range(10):
            ws.send_json({"type": "ping"})
            frames.extend(_frames_until_pong(ws))
            if any(
                frame.get("type") == "error"
                and frame.get("code") == "SSH_CREDENTIAL_BLOCKED"
                for frame in frames
            ):
                # 再同步一轮，收掉紧随其后的警告帧。
                ws.send_json({"type": "ping"})
                frames.extend(_frames_until_pong(ws))
                break

    rendered = json.dumps(frames, ensure_ascii=False)
    assert "BEGIN RSA PRIVATE KEY" not in rendered
    assert "MIIESECRETKEYMATERIAL" not in rendered
    errors = [
        frame
        for frame in frames
        if frame.get("type") == "error"
        and frame.get("code") == "SSH_CREDENTIAL_BLOCKED"
    ]
    assert len(errors) == 1
    assert any(
        frame.get("type") == "output" and "已拦截" in frame.get("data", "")
        for frame in frames
    )
    assert all(
        "BEGIN RSA PRIVATE KEY" not in json.dumps(item, ensure_ascii=False)
        for item in env.commands
    )
    assert "MIIESECRETKEYMATERIAL" not in json.dumps(env.commands, ensure_ascii=False)
    logs = _credential_logs(env)
    assert len(logs) == 1
    payload = json.loads(logs[0]["data"])
    assert payload["source"] == "web_ssh_output"
    assert payload["stage"] == "output"
    assert payload["pattern"] == "private_key_pem"


def test_tab_completion_cannot_bypass_dangerous_command_check(env):
    connection = env.install_ssh()

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        ws.send_json({"type": "input", "data": "cat /www/zvp5/backend/sett"})
        ws.send_json({"type": "ping"})
        assert _frames_until_pong(ws) == []
        assert b"".join(connection.process.stdin.written).endswith(
            b"cat /www/zvp5/backend/sett"
        )

        ws.send_json({"type": "input", "data": "\t"})
        ws.send_json({"type": "ping"})
        frames = _frames_until_pong(ws)
        assert any(
            frame.get("type") == "output" and "不支持" in frame.get("data", "")
            for frame in frames
        )
        assert connection.process.stdin.written[-1] == b"\x15"
        assert b"\t" not in b"".join(connection.process.stdin.written)

        ws.send_json({"type": "input", "data": "\r"})
        ws.send_json({"type": "ping"})
        assert _frames_until_pong(ws) == []

    joined = b"".join(connection.process.stdin.written)
    assert b"settings.py" not in joined
    assert not [c for c in env.commands if c.get("type") == "system_ssh_command"]
    assert _credential_logs(env) == []


def test_history_up_arrow_is_refused_without_reaching_shell(env):
    connection = env.install_ssh()

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        ws.send_json({"type": "input", "data": "\x1b[A\r"})
        ws.send_json({"type": "ping"})
        frames = _frames_until_pong(ws)

    assert connection.process.stdin.written == []
    assert any(
        frame.get("type") == "output" and "不支持" in frame.get("data", "")
        for frame in frames
    )
    assert not [c for c in env.commands if c.get("type") == "system_ssh_command"]
    assert _credential_logs(env) == []


def test_cursor_and_delete_editing_cannot_hide_dangerous_command(env):
    connection = env.install_ssh()

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        ws.send_json(
            {
                "type": "input",
                "data": "cat /etc/shadoX\x1b[Dw\x1b[3~\r",
            }
        )
        ws.send_json({"type": "ping"})
        frames = _frames_until_pong(ws)

    assert connection.process.stdin.written == []
    assert any(
        frame.get("type") == "error"
        and frame.get("code") == "SSH_CREDENTIAL_BLOCKED"
        for frame in frames
    )
    assert not [c for c in env.commands if c.get("type") == "system_ssh_command"]
    assert len(_credential_logs(env)) == 1


def test_backslash_continuation_across_frames_is_blocked(env):
    connection = env.install_ssh()

    with env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}") as ws:
        ws.send_json({"type": "input", "data": "cat /etc/sha\\\n"})
        ws.send_json({"type": "ping"})
        assert _frames_until_pong(ws) == []
        assert connection.process.stdin.written == [b"cat /etc/sha\\\n"]

        before = len(connection.process.stdin.written)
        ws.send_json({"type": "input", "data": "dow\r"})
        ws.send_json({"type": "ping"})
        frames = _frames_until_pong(ws)

    sent_after = b"".join(connection.process.stdin.written[before:])
    assert sent_after == b"\x15"
    assert b"dow" not in b"".join(connection.process.stdin.written)
    assert any(
        frame.get("type") == "error"
        and frame.get("code") == "SSH_CREDENTIAL_BLOCKED"
        for frame in frames
    )
    assert not [c for c in env.commands if c.get("type") == "system_ssh_command"]
    assert len(_credential_logs(env)) == 1


def test_other_open_session_is_closed_after_user_reaches_block_threshold(env):
    env.install_ssh()
    first = env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}")
    second = env.client.websocket_connect(f"{WS_PATH}?ticket={_ticket()}")

    dangerous = {"type": "input", "data": "cat settings.py\r"}
    with first as ws1, second as ws2:
        ws2.send_json({"type": "ping"})
        assert ws2.receive_json() == {"type": "pong"}

        for _ in range(2):
            ws1.send_json(dangerous)
            ws1.send_json({"type": "ping"})
            _frames_until_pong(ws1)

        ws1.send_json(dangerous)
        with pytest.raises(WebSocketDisconnect) as first_close:
            while True:
                ws1.receive_json()
        assert first_close.value.code == ssh_bridge.WS_CLOSE_BLOCKED == 4403

        ws2.send_json({"type": "input", "data": "ls\r"})
        frames: list[dict] = []
        with pytest.raises(WebSocketDisconnect) as second_close:
            while True:
                frames.append(ws2.receive_json())
        assert second_close.value.code == 4403
        assert any(
            frame.get("type") == "error"
            and "SSH 终端已禁用" in frame.get("detail", "")
            for frame in frames
        )

"""凭证拦截日志与 24 小时计数：离线用例。"""

from __future__ import annotations

import asyncio
import json

import pytest

from db import backends
from services import credential_guard, log_events, ssh_danger


@pytest.fixture(autouse=True)
def _clear_blocked_users():
    credential_guard.clear_blocked_users()
    yield
    credential_guard.clear_blocked_users()


@pytest.fixture
def logs(monkeypatch):
    entries: list[dict] = []

    class StubLog:
        def __init__(self, **kwargs) -> None:
            self.kwargs = kwargs

        async def insert_log(self):
            entries.append(self.kwargs)

    monkeypatch.setattr(credential_guard, "ZVMSLog", StubLog)
    return entries


@pytest.mark.asyncio
async def test_record_credential_refusal_writes_warning_log(logs, monkeypatch):
    async def count(_oid, **_kwargs):
        return 0

    monkeypatch.setattr(credential_guard.ssh_danger, "recent_refusal_count", count)

    strikes, blocked = await credential_guard.record_credential_refusal(
        "u1",
        "运维管理员",
        source="web_ssh_input",
        stage="input",
        pattern="credential_path_reference",
        command_head="cat settings.py",
        session_id="sess1",
    )

    assert (strikes, blocked) == (1, False)
    assert len(logs) == 1
    entry = logs[0]
    assert entry["url"] == "system:web_ssh"
    assert entry["user"] == "u1"
    assert entry["type"] == log_events.SYSTEM_SSH_CREDENTIAL_REFUSED
    assert entry["level"] == "warning"
    payload = json.loads(entry["data"])
    assert payload["reason"] == "credential_access"
    assert payload["pattern"] == "credential_path_reference"
    assert payload["source"] == "web_ssh_input"
    assert payload["stage"] == "input"
    assert payload["command_head"] == "cat settings.py"
    assert payload["session_id"] == "sess1"
    assert payload["strikes"] == 1 and payload["blocked"] is False
    assert payload["operator"] == "u1" and payload["operator_name"] == "运维管理员"


@pytest.mark.asyncio
async def test_third_strike_writes_blocked_log(logs, monkeypatch):
    async def count(_oid, **_kwargs):
        return 2

    monkeypatch.setattr(credential_guard.ssh_danger, "recent_refusal_count", count)

    strikes, blocked = await credential_guard.record_credential_refusal(
        "u1", "运维", source="agent_ssh_exec", stage="input", pattern="x"
    )

    assert (strikes, blocked) == (3, True)
    assert [entry["type"] for entry in logs] == [
        log_events.SYSTEM_SSH_CREDENTIAL_REFUSED,
        log_events.SYSTEM_SSH_BLOCKED,
    ]
    assert all(entry["level"] == "warning" for entry in logs)
    blocked_payload = json.loads(logs[1]["data"])
    assert blocked_payload["reason"] == "threshold_reached"
    assert blocked_payload["strikes"] == 3
    assert blocked_payload["source"] == "agent_ssh_exec"


@pytest.mark.asyncio
async def test_log_failure_never_raises(monkeypatch):
    class BrokenLog:
        def __init__(self, **kwargs) -> None:
            pass

        async def insert_log(self):
            raise RuntimeError("db down")

    async def count(_oid, **_kwargs):
        return 2

    monkeypatch.setattr(credential_guard, "ZVMSLog", BrokenLog)
    monkeypatch.setattr(credential_guard.ssh_danger, "recent_refusal_count", count)

    strikes, blocked = await credential_guard.record_credential_refusal(
        "u1", "运维", source="web_ssh_output", stage="output", pattern="pem"
    )

    assert (strikes, blocked) == (3, True)


@pytest.mark.asyncio
async def test_recent_refusal_count_sums_both_log_types(monkeypatch):
    calls: list[str] = []

    class Repo:
        async def count_by_user_ltype(self, user_oid, ltype, since_ts):
            calls.append(ltype)
            return 2 if ltype == ssh_danger.REFUSAL_LOG_TYPE else 1

    monkeypatch.setattr(backends, "get_applogs_repo", lambda session=None: Repo())

    assert await ssh_danger.recent_refusal_count("u1") == 3
    assert calls == [
        ssh_danger.REFUSAL_LOG_TYPE,
        ssh_danger.CREDENTIAL_REFUSAL_LOG_TYPE,
    ]
    assert (
        ssh_danger.REFUSAL_LOG_TYPE == log_events.SYSTEM_SSH_SUGGEST_REFUSED
    )
    assert (
        ssh_danger.CREDENTIAL_REFUSAL_LOG_TYPE
        == log_events.SYSTEM_SSH_CREDENTIAL_REFUSED
    )


@pytest.mark.asyncio
async def test_recent_refusal_count_treats_errors_as_zero(monkeypatch):
    class BrokenRepo:
        async def count_by_user_ltype(self, user_oid, ltype, since_ts):
            raise RuntimeError("db down")

    monkeypatch.setattr(
        backends, "get_applogs_repo", lambda session=None: BrokenRepo()
    )

    assert await ssh_danger.recent_refusal_count("u1") == 0


def test_command_head_redacts_secrets_and_truncates():
    assert (
        credential_guard.command_head("mysql --password=secret -p s3cret TOKEN=abc")
        .count("secret")
        == 0
    )
    assert "s3cret" not in credential_guard.command_head("mysql -p s3cret")
    assert "TOKEN=abc" not in credential_guard.command_head("TOKEN=abc curl x")
    long_command = "echo " + "x" * 500
    assert len(credential_guard.command_head(long_command, limit=200)) <= 200


def test_command_head_masks_tight_options_and_auth_headers():
    assert "s3cret" not in credential_guard.command_head("mysql -ps3cret -u root")
    assert "s3cret" not in credential_guard.command_head("mysql -p s3cret")
    assert "abc" not in credential_guard.command_head(
        "curl -H 'Authorization: Bearer abcdef' https://x"
    )
    assert "YWJj" not in credential_guard.command_head(
        "curl -H 'Authorization: Basic YWJj' https://x"
    )
    assert "tok123" not in credential_guard.command_head("curl --token=tok123 x")


@pytest.mark.asyncio
async def test_concurrent_refusals_are_serialized(monkeypatch):
    entries: list[dict] = []

    class StubLog:
        def __init__(self, **kwargs) -> None:
            self.kwargs = kwargs

        async def insert_log(self):
            entries.append(self.kwargs)

    async def count(_oid, **_kwargs):
        await asyncio.sleep(0)
        return sum(
            1
            for item in entries
            if item["type"] == log_events.SYSTEM_SSH_CREDENTIAL_REFUSED
        )

    monkeypatch.setattr(credential_guard, "ZVMSLog", StubLog)
    monkeypatch.setattr(credential_guard.ssh_danger, "recent_refusal_count", count)

    results = await asyncio.gather(
        *(
            credential_guard.record_credential_refusal(
                "u-concurrent",
                "运维",
                source="web_ssh_input",
                stage="input",
                pattern="credential_path_reference",
            )
            for _ in range(5)
        )
    )

    assert sorted(strikes for strikes, _ in results) == [1, 2, 3, 4, 5]
    assert sum(1 for _, blocked in results if blocked) == 3
    assert credential_guard.is_user_blocked("u-concurrent") is True
    assert credential_guard.is_blocked_since("u-concurrent", 0.0) is True
